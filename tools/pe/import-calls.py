#!/usr/bin/env python3
"""Resolve the imported API calls inside a range of forzahorizon6.exe.

The FH6 #UD is a call into ciphertext from one lazy-init thunk
(0x536d6b4), whose last step before that call is the constructor at
0x53cadac. Reading which *Windows APIs* that constructor calls is the
cheap way to see whether it starts a thread, waits on something, or
merely builds its objects -- i.e. whether the missing "publish the
decrypted bodies" step is somewhere this function delegates to, or
somewhere it never reaches.

Calls reach imports through thunks in the low .text region (rva < 0x10000),
each a `jmp qword ptr [rip+disp]` into the IAT, so the name comes from the
IAT slot rather than from a symbol table.

Usage: tools/pe/import-calls.py --from 0x53cadac --len 0x2400
       tools/pe/import-calls.py --from 0x53cadac --len 0x2400 --internal
"""
import argparse
import struct
import sys
from pathlib import Path

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from capstone.x86 import X86_OP_IMM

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
    ndd_off = opt + (108 if magic == 0x20B else 92)
    ndd = struct.unpack_from("<I", data, ndd_off)[0]
    dd = opt + (112 if magic == 0x20B else 96)
    secs, off = [], opt + optsz
    for i in range(nsec):
        name = data[off + i * 40:off + i * 40 + 8].rstrip(b"\0").decode("latin-1")
        vsize, va, rsize, rptr = struct.unpack_from("<IIII", data, off + i * 40 + 8)
        secs.append(dict(name=name, va=va, vsize=vsize, rsize=rsize, rptr=rptr))
    return data, image_base, secs, dd, ndd


def rva_to_off(secs, rva):
    for s in secs:
        if s["va"] <= rva < s["va"] + s["rsize"]:
            return s["rptr"] + (rva - s["va"])
    return None


def build_iat(data, secs, dd):
    """iat slot rva -> 'DLL!Func' (or ordinal)."""
    imp_rva = struct.unpack_from("<I", data, dd + 8)[0]
    if not imp_rva:
        return {}
    base = rva_to_off(secs, imp_rva)
    if base is None:
        return {}
    out = {}
    i = 0
    while True:
        desc = data[base + i:base + i + 20]
        if len(desc) < 20:
            break
        oft, _ts, _fc, nrva, first_thunk = struct.unpack("<IIIII", desc)
        if not any((oft, nrva, first_thunk)):
            break
        dll_off = rva_to_off(secs, nrva)
        if dll_off is None:
            break
        dll = data[dll_off:data.index(b"\0", dll_off)].decode("latin-1")
        thunk_rva = oft or first_thunk
        slot = first_thunk
        j = 0
        while True:
            toff = rva_to_off(secs, thunk_rva + j * 8)
            if toff is None:
                break
            ent = struct.unpack_from("<Q", data, toff)[0]
            if ent == 0:
                break
            if ent & (1 << 63):
                name = "ordinal#%d" % (ent & 0xFFFF)
            else:
                hoff = rva_to_off(secs, (ent & 0x7FFFFFFF) + 2)
                name = "?" if hoff is None else data[hoff:data.index(b"\0", hoff)].decode("latin-1")
            out[slot + j * 8] = "%s!%s" % (dll, name)
            j += 1
        i += 20
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pe", default=str(DEFAULT_PE))
    ap.add_argument("--from", dest="start", type=lambda x: int(x, 0), required=True)
    ap.add_argument("--len", type=lambda x: int(x, 0), default=0x1000)
    ap.add_argument("--internal", action="store_true",
                    help="also list calls to in-image functions")
    args = ap.parse_args()

    data, image_base, secs, dd, ndd = parse_pe(args.pe)
    iat = build_iat(data, secs, dd)
    print("IAT slots resolved: %d" % len(iat))

    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    off = rva_to_off(secs, args.start)
    blob = data[off:off + args.len]

    imports, internals = [], []
    for ins in md.disasm(blob, image_base + args.start):
        if ins.mnemonic != "call" or not ins.operands:
            continue
        op = ins.operands[0]
        if op.type != X86_OP_IMM:
            continue
        tgt = op.imm
        rva = tgt - image_base
        rva_at = ins.address - image_base
        if 0 <= rva < 0x10000:
            to = rva_to_off(secs, rva)
            # thunk: ff 25 disp32  (jmp qword ptr [rip+disp])
            if to is not None and data[to] == 0xFF and data[to + 1] == 0x25:
                disp = struct.unpack_from("<i", data, to + 2)[0]
                slot = rva + 6 + disp
                name = iat.get(slot, "slot 0x%x (unresolved)" % slot)
                imports.append((rva_at, name))
            else:
                imports.append((rva_at, "thunk 0x%x (not a jmp stub)" % rva))
        else:
            internals.append((rva_at, rva))

    print("\n== imported calls (%d) ==" % len(imports))
    for rva_at, name in imports:
        print("  0x%08x  %s" % (rva_at, name))

    if args.internal:
        print("\n== in-image calls (%d) ==" % len(internals))
        for rva_at, rva in internals:
            print("  0x%08x -> 0x%08x" % (rva_at, rva))


if __name__ == "__main__":
    sys.exit(main())
