#!/usr/bin/env python3
"""Disassemble a VA range of the reference FH6 image (x86-64).

The arena hunt and the initialiser around it have been read by eye across several
sessions; this makes the range reproducible from a single command, so the next
question about the protector costs one run instead of a manual dump.

    python3 tools/fh6-disasm.py 0x53cb240 0x53cb2e0
    python3 tools/fh6-disasm.py --bytes 0x5370990 0x53709b0
"""
import struct
import sys
from pathlib import Path

import capstone

ROOT = Path(__file__).resolve().parents[1]
IMAGE = ROOT / "Reference/forzahorizon6.exe"
IMAGE_BASE = 0x140000000


class PE:
    def __init__(self, path):
        self.data = path.read_bytes()
        self.lfanew = struct.unpack_from("<I", self.data, 0x3C)[0]
        assert self.data[self.lfanew:self.lfanew + 4] == b"PE\0\0"
        coff = self.lfanew + 4
        self.nsec = struct.unpack_from("<H", self.data, coff + 2)[0]
        optsz = struct.unpack_from("<H", self.data, coff + 16)[0]
        self.opt = coff + 20
        assert struct.unpack_from("<H", self.data, self.opt)[0] == 0x20B, "not PE32+"
        self.image_base = struct.unpack_from("<Q", self.data, self.opt + 24)[0]
        self.size_of_image = struct.unpack_from("<I", self.data, self.opt + 56)[0]
        self.sections = []
        sec = self.opt + optsz
        for i in range(self.nsec):
            name = self.data[sec + 40 * i:sec + 40 * i + 8].rstrip(b"\0").decode("ascii", "replace")
            vsize, vaddr, rawsize, rawptr = struct.unpack_from("<IIII", self.data, sec + 40 * i + 8)
            flags = struct.unpack_from("<I", self.data, sec + 40 * i + 36)[0]
            self.sections.append((name, vaddr, vsize, rawptr, rawsize, flags))

    def offset(self, va):
        rva = va - self.image_base
        for name, vaddr, vsize, rawptr, rawsize, flags in self.sections:
            if vaddr <= rva < vaddr + max(vsize, rawsize):
                delta = rva - vaddr
                if delta < rawsize:
                    return rawptr + delta
                return None  # zero-filled tail (.bss)
        return None

    def read(self, va, size):
        off = self.offset(va)
        if off is None:
            return b"\0" * size
        return self.data[off:off + size]


def va_from(text, image_base):
    """Accept either a full VA (0x1453cb278) or an image-relative one (0x53cb278).

    The notes in docs/ write addresses relative to the image, because that is how
    they read in a debugger; accepting both stops that costing a round trip.
    """
    value = int(text, 16)
    return value + image_base if value < 0x100000000 else value


def main(argv):
    pe = PE(IMAGE)
    show_bytes = "--bytes" in argv
    args = [a for a in argv if not a.startswith("--")]
    start = va_from(args[0], pe.image_base)
    end = va_from(args[1], pe.image_base)
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
    md.detail = True
    code = pe.read(start, end - start)
    print(f"image base 0x{pe.image_base:x}  range 0x{start:x}..0x{end:x}")
    for insn in md.disasm(code, start):
        extra = ""
        if show_bytes:
            extra = f"   ; {insn.bytes.hex()}"
        print(f"  0x{insn.address:x}: {insn.mnemonic:<8} {insn.op_str}{extra}")
    return 0


if __name__ == "__main__":
    sys.exit(main([a for a in sys.argv[1:]]) if len(sys.argv) > 2 else
             (print(__doc__), 1)[1])
