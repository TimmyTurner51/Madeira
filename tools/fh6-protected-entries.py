#!/usr/bin/env python3
"""Find every protected entry point in the reference FH6 image.

Evidence that motivated this:

  image+0x5370990: 41 5f 41 5e 41 5d 41 5c 5d c3 cc cc | ea e9 6b e6 14
  image+0x537099c: ea e9 6b e6 14 48 89 7c 24 10 55 48 8b ec 48 83 ec 60 ...

The two `cc` bytes are inter-function padding, so 0x537099c is a function start.
Its first five bytes are `ea e9 6b e6 14`, and a textbook MSVC x64 prologue
(`mov [rsp+0x10],rdi; push rbp; mov rbp,rsp; sub rsp,0x60;` then a
__security_cookie load) begins at +5 and runs on cleanly. Five bytes is exactly
the width of a `jmp rel32`, so the natural reading is a 5-byte detour slot
written over the prologue, not "ciphertext": nothing about the body is
encrypted.

This walks the PE exception directory (.pdata RUNTIME_FUNCTION entries) -- which
is what the OS uses to know where functions begin -- and reports, for every
function entry, the first bytes. If a whole population of entries starts with
the same 5-byte shape and is followed by a valid prologue, the shape is a
systematic patch marker and its population defines the protected set.
"""
import collections
import struct
import sys
from pathlib import Path

import capstone

ROOT = Path(__file__).resolve().parents[1]
IMAGE = ROOT / "Reference/forzahorizon6.exe"

# From the dump above: the bytes that sit in the slot.
KNOWN = bytes.fromhex("eae96be614")


class PE:
    def __init__(self, path):
        self.data = path.read_bytes()
        self.lfanew = struct.unpack_from("<I", self.data, 0x3C)[0]
        self.coff = self.lfanew + 4
        self.nsec = struct.unpack_from("<H", self.data, self.coff + 2)[0]
        optsz = struct.unpack_from("<H", self.data, self.coff + 16)[0]
        self.opt = self.coff + 20
        self.image_base = struct.unpack_from("<Q", self.data, self.opt + 24)[0]
        self.size_of_image = struct.unpack_from("<I", self.data, self.opt + 56)[0]
        self.sections = []
        sec = self.opt + optsz
        for i in range(self.nsec):
            name = self.data[sec + 40 * i:sec + 40 * i + 8].rstrip(b"\0").decode("ascii", "replace")
            vsize, vaddr, rawsize, rawptr = struct.unpack_from("<IIII", self.data, sec + 40 * i + 8)
            self.sections.append((name, vaddr, vsize, rawptr, rawsize))
        # data directories: exception table is index 3
        self.dirs = [struct.unpack_from("<II", self.data, self.opt + 112 + 8 * i) for i in range(16)]

    def off(self, rva):
        for name, vaddr, vsize, rawptr, rawsize in self.sections:
            if vaddr <= rva < vaddr + max(vsize, rawsize):
                d = rva - vaddr
                return rawptr + d if d < rawsize else None
        return None

    def read_rva(self, rva, size):
        o = self.off(rva)
        return b"\0" * size if o is None else self.data[o:o + size]

    def functions(self):
        rva, size = self.dirs[3]
        for i in range(size // 12):
            begin, end, unwind = struct.unpack_from("<III", self.read_rva(rva + 12 * i, 12))
            yield begin, end, unwind


def main():
    pe = PE(IMAGE)
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
    base = pe.image_base

    total = 0
    ea_starts = []
    first5 = collections.Counter()
    for begin, end, unwind in pe.functions():
        if begin == 0:
            continue
        total += 1
        head = pe.read_rva(begin, 8)
        first5[head[:5]] += 1
        if head[0] == 0xEA:
            ea_starts.append((begin, end, head))

    print(f"RUNTIME_FUNCTION entries: {total}")
    print(f"entries whose first byte is 0xEA: {len(ea_starts)}")
    print(f"entries whose first 5 bytes == {KNOWN.hex()}: "
          f"{sum(1 for b, e, h in ea_starts if h[:5] == KNOWN)}")

    print("\nmost common 5-byte function heads:")
    for head, n in first5.most_common(8):
        print(f"  {head.hex(' ')}  x{n}")

    print("\nEA-started entries, first 16 (does the prologue resume at +5?):")
    good = 0
    for begin, end, head in ea_starts[:16]:
        after = pe.read_rva(begin + 5, 12)
        # A resuming prologue: something, then 55 48 8b ec (push rbp; mov rbp,rsp)
        # or a REX push. Just show it; the pattern is the point.
        print(f"  {begin:#010x} end={end:#010x} head={head[:5].hex(' ')} after={after.hex(' ')}")
    for begin, end, head in ea_starts:
        after = pe.read_rva(begin + 5, 8)
        if after[:3] in (bytes.fromhex("48897c"), bytes.fromhex("48895c"), bytes.fromhex("48894c")) \
           or after[:1] in (b"\x55", b"\x56", b"\x57", b"\x53"):
            good += 1
    print(f"\nof {len(ea_starts)} EA entries, {good} resume with a register save/push at +5")

    # Where are they concentrated?
    buckets = collections.Counter((b - 5) // 0x100000 for b, e, h in ea_starts)
    print("\nEA entries per 1 MB of image:")
    for k in sorted(buckets):
        print(f"  0x{k * 0x100000:08x}..: {buckets[k]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
