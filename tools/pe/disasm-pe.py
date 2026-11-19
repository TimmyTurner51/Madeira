#!/usr/bin/env python3
"""Disassemble a range of forzahorizon6.exe by RVA.

Static reading of our own compatibility target: the fault entry (0x537099c) has a
single static caller at 0x536d6f1, and the decision that skips decryption has to be
within reach of that call. `by-rva` prints an annotated window; `callers-of` walks
back.

Usage:
  tools/pe/disasm-pe.py by-rva 0x536d600 --len 0x300
  tools/pe/disasm-pe.py func 0x536d6f1        # walk back to a prologue, print it
"""
import argparse
import struct
import sys
from pathlib import Path

from capstone import Cs, CS_ARCH_X86, CS_MODE_64

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PE = ROOT / "Reference/forzahorizon6.exe"


def parse_pe(path):
    data = Path(path).read_bytes()
    e = struct.unpack_from("<I", data, 0x3C)[0]
    machine, nsec = struct.unpack_from("<HH", data, e + 4)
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


def rva_to_off(secs, rva):
    for s in secs:
        if s["va"] <= rva < s["va"] + max(s["vsize"], s["rsize"]):
            d = rva - s["va"]
            if d < s["rsize"]:
                return s["rptr"] + d
    return None


def section_of(secs, rva):
    for s in secs:
        if s["va"] <= rva < s["va"] + max(s["vsize"], s["rsize"]):
            return s["name"]
    return "?"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["by-rva", "func"])
    ap.add_argument("rva", type=lambda x: int(x, 0))
    ap.add_argument("--len", type=lambda x: int(x, 0), default=0x200)
    ap.add_argument("--pe", default=str(DEFAULT_PE))
    ap.add_argument("--mark", type=lambda x: int(x, 0), default=None,
                    help="annotate this rva specially (e.g. the protected entry)")
    args = ap.parse_args()

    data, image_base, secs = parse_pe(args.pe)
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = False

    start, length = args.rva, args.len
    if args.mode == "func":
        # Walk back for the classic prologue bytes and stop at padding, capped.
        back = 0x400
        cand = max(0, start - back)
        off0 = rva_to_off(secs, cand)
        blob = data[off0:rva_to_off(secs, start)]
        best = None
        for i in range(len(blob) - 4):
            # int3 / nop padding followed by a prologue
            if blob[i:i + 2] == b"\xcc\xcc" or blob[i:i + 3] == b"\xcc\xcc\xcc":
                if blob[i + 1] in (0xCC, 0x90) or True:
                    continue
        # simpler: scan for 48 89 5c 24 / 48 8b c4 / 55 48 8b ec / 48 83 ec
        pats = [b"\x48\x89\x5c\x24", b"\x48\x8b\xc4", b"\x55\x48\x8b\xec",
                b"\x48\x83\xec", b"\x40\x55", b"\x48\x89\x54\x24"]
        for i in range(len(blob) - 4, -1, -1):
            if any(blob[i:i + len(p)] == p for p in pats):
                nxt = blob[i - 1] if i else 0
                if nxt in (0xCC, 0x90, 0xC3, 0x00) or i == 0:
                    best = cand + i
                    break
        if best is None:
            best = cand
        # find the end: next function's padding, capped
        start = best
        length = min(0x800, start + 0x800)
        length = length - start if length > start else 0x400

    off = rva_to_off(secs, start)
    if off is None:
        sys.exit("rva 0x%x is not mapped to a file offset" % start)
    blob = data[off:off + length]
    va_base = image_base + start

    print("; disassembling rva 0x%x..0x%x (va 0x%x..) section .%s"
          % (start, start + length, va_base, section_of(secs, start)))
    for ins in md.disasm(blob, va_base):
        rva = ins.address - image_base
        mark = "   <-- PROTECTED ENTRY" if args.mark and rva == args.mark else ""
        if args.mark and rva == args.mark - 0x32AB:
            mark = "   <-- the call"
        print("0x%08x  %-9s %-40s %s%s" % (rva, ins.bytes.hex(), ins.mnemonic, ins.op_str, mark))


if __name__ == "__main__":
    main()
