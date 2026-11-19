#!/usr/bin/env python3
"""Classify every 0xEA-headed RUNTIME_FUNCTION as encrypted body or plaintext body.

Why this matters: the working theory across earlier sessions was "the faulting
bytes are ciphertext, so the decryptor never ran". That is true of most protected
entries, whose whole bodies are high-entropy. But 0x537099c is different: only its
first five bytes are opaque and a textbook MSVC prologue begins at +5:

    image+0x537099c: ea e9 6b e6 14 | 48 89 7c 24 10 55 48 8b ec 48 83 ec 60 ...

If that body decodes cleanly to the .pdata function end, then the fault is not
"the decryptor never ran over a ciphertext function" but "five entry bytes were
never restored" -- a much narrower problem, and a different one to chase.

Method: disassemble from BeginAddress+5 to EndAddress and record what fraction of
the span decodes as valid instructions. Real compiled code decodes ~100%. A
ciphertext body desynchronises within a few instructions.
"""
import collections
import struct
import sys
from pathlib import Path

import capstone

ROOT = Path(__file__).resolve().parents[1]
IMAGE = ROOT / "Reference/forzahorizon6.exe"


class PE:
    def __init__(self, path):
        self.data = path.read_bytes()
        self.lfanew = struct.unpack_from("<I", self.data, 0x3C)[0]
        self.coff = self.lfanew + 4
        self.nsec = struct.unpack_from("<H", self.data, self.coff + 2)[0]
        optsz = struct.unpack_from("<H", self.data, self.coff + 16)[0]
        self.opt = self.coff + 20
        self.image_base = struct.unpack_from("<Q", self.data, self.opt + 24)[0]
        self.sections = []
        sec = self.opt + optsz
        for i in range(self.nsec):
            vsize, vaddr, rawsize, rawptr = struct.unpack_from("<IIII", self.data, sec + 40 * i + 8)
            self.sections.append((vaddr, vsize, rawptr, rawsize))
        self.dirs = [struct.unpack_from("<II", self.data, self.opt + 112 + 8 * i) for i in range(16)]

    def off(self, rva):
        for vaddr, vsize, rawptr, rawsize in self.sections:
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
            yield begin, end


def decode_fraction(md, code, va):
    """Fraction of `code` covered by instructions that capstone accepts."""
    covered = 0
    for insn in md.disasm(code, va):
        covered += insn.size
        if covered > len(code):
            break
    return covered / len(code) if code else 0.0


def main():
    pe = PE(IMAGE)
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
    plain, cipher = [], []
    for begin, end in pe.functions():
        if begin == 0:
            continue
        head = pe.read_rva(begin, 5)
        if head[0] != 0xEA:
            continue
        body = pe.read_rva(begin + 5, max(1, end - begin - 5))
        frac = decode_fraction(md, body[:256], pe.image_base + begin + 5)
        (plain if frac > 0.95 else cipher).append((begin, end, frac, head))

    print(f"0xEA-headed functions: {len(plain) + len(cipher)}")
    print(f"  body decodes >95% (plaintext): {len(plain)}")
    print(f"  body does not decode (ciphertext): {len(cipher)}")
    print("\nplaintext-bodied entries:")
    for begin, end, frac, head in plain[:40]:
        print(f"  image+{begin:#010x} .. +{end:#010x} head={head.hex(' ')} decode={frac:.2%}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
