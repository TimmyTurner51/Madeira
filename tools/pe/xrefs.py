#!/usr/bin/env python3
"""Find every instruction that references a given rva, via byte patterns.

Linear disassembly is NOT usable for xref scans on this image: capstone starts at
.text+0 and desyncs on padding and data early, after which real instructions are
never decoded (this silently reported "0 references" for globals the initialiser
demonstrably writes at 0x53cb0b9). So the scan below matches the actual encodings
instead:

    REX.W [89|8b|8d|3b|39|03|2b] modrm=05/0d/15/.../3d   disp32
    REX.W b8                                              imm64 (movabs)

Both forms are what MSVC emits for a global, and both are matched on bytes, so the
result does not depend on decode alignment.

Usage: tools/pe/xrefs.py 0xab885c0 0xab885b8 --context 3
"""
import argparse
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PE = ROOT / "Reference/forzahorizon6.exe"

# Registers encodable in a rip-relative modrm (mod=00, rm=101).
RIP_MODRM = {0x05, 0x0D, 0x15, 0x1D, 0x25, 0x2D, 0x35, 0x3D}
# mov r/m64,r64 / mov r64,r/m64 / lea / cmp / add / sub
OPS = {0x89, 0x8B, 0x8D, 0x3B, 0x39, 0x03, 0x2B}


def parse_pe(path):
    data = Path(path).read_bytes()
    e = struct.unpack_from("<I", data, 0x3C)[0]
    nsec = struct.unpack_from("<H", data, e + 6)[0]
    optsz = struct.unpack_from("<H", data, e + 20)[0]
    opt = e + 24
    magic = struct.unpack_from("<H", data, opt)[0]
    image_base = struct.unpack_from("<Q", data, opt + 24)[0] if magic == 0x20B \
        else struct.unpack_from("<I", data, opt + 28)[0]
    secs, off = [], opt + optsz
    for i in range(nsec):
        name = data[off + i * 40:off + i * 40 + 8].rstrip(b"\0").decode("latin-1")
        vsize, va, rsize, rptr = struct.unpack_from("<IIII", data, off + i * 40 + 8)
        chars = struct.unpack_from("<I", data, off + i * 40 + 36)[0]
        secs.append(dict(name=name, va=va, vsize=vsize, rsize=rsize, rptr=rptr, chars=chars))
    return data, image_base, secs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("targets", nargs="+", type=lambda x: int(x, 0))
    ap.add_argument("--pe", default=str(DEFAULT_PE))
    args = ap.parse_args()

    data, image_base, secs = parse_pe(args.pe)
    wanted = set(args.targets)
    found = {t: [] for t in wanted}

    for s in [x for x in secs if x["chars"] & 0x20000000]:
        blob = data[s["rptr"]:s["rptr"] + s["rsize"]]
        base_rva = s["va"]
        n = len(blob)
        i = 0
        while i < n - 7:
            b0 = blob[i]
            if not (0x48 <= b0 <= 0x4F):
                i += 1
                continue
            b1, b2 = blob[i + 1], blob[i + 2]
            if b1 == 0xB8:  # movabs r64, imm64
                imm = struct.unpack_from("<q", blob, i + 2)[0]
                t = imm - image_base
                if t in wanted:
                    found[t].append((base_rva + i, "movabs r64, 0x%x" % imm))
                i += 1
                continue
            if b1 in OPS and b2 in RIP_MODRM:
                disp = struct.unpack_from("<i", blob, i + 3)[0]
                # instruction is 7 bytes: REX + opcode + modrm + disp32
                t = (base_rva + i + 7) + disp
                if t in wanted:
                    found[t].append((base_rva + i, "%02x %02x %02x disp=0x%x"
                                     % (b0, b1, b2, disp)))
            i += 1

    for t in args.targets:
        hits = found[t]
        print("== rva 0x%x (va 0x%x): %d reference(s)" % (t, image_base + t, len(hits)))
        for rva, text in hits:
            print("   0x%08x  %s" % (rva, text))
        if not hits:
            print("   (none)")
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
