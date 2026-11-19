#!/usr/bin/env python3
"""Audit how the reference FH6 image reaches ntdll/kernel32 exports.

The record so far says the protector "cannot register a vectored exception
handler" because `RtlAddVectoredExceptionHandler` and friends are absent as byte
strings. That conclusion is only valid for imports resolved by name. If a DLL is
imported by ordinal, or an export is resolved at run time by hashing ntdll's
export directory, the name never appears in the file and the string test proves
nothing.

So: (1) list every imported DLL and how many of its entries are by name vs by
ordinal, flagging any that are entirely ordinal-based; (2) search for the ROR13
hash of the handler-related export names, which is the most common scheme.
"""
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IMAGE = ROOT / "Reference/forzahorizon6.exe"

NAMES = [
    "RtlAddVectoredExceptionHandler",
    "AddVectoredExceptionHandler",
    "RtlRemoveVectoredExceptionHandler",
    "NtSetInformationThread",
    "NtSetInformationProcess",
    "NtQueryInformationProcess",
    "VirtualProtect",
    "VirtualAlloc",
    "NtProtectVirtualMemory",
    "KiUserExceptionDispatcher",
    "RtlCaptureContext",
    "SetUnhandledExceptionFilter",
]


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

    def cstr(self, rva):
        out = bytearray()
        for i in range(0, 512):
            b = self.read_rva(rva + i, 1)
            if not b or b == b"\0":
                break
            out += b
        return out.decode("ascii", "replace")


def ror13(name):
    h = 0
    for c in name.encode():
        h = ((h >> 13) | (h << 19)) & 0xFFFFFFFF
        h = (h + c) & 0xFFFFFFFF
    return h


def main():
    pe = PE(IMAGE)
    data = pe.data
    imp_rva, imp_sz = pe.dirs[1]
    print(f"import directory rva={imp_rva:#x} size={imp_sz:#x}\n")
    desc = 0
    ordinal_only = []
    while True:
        chunk = pe.read_rva(imp_rva + desc * 20, 20)
        ilt, ts, fwd, name_rva, iat = struct.unpack("<IIIII", chunk)
        if name_rva == 0 and ilt == 0 and iat == 0:
            break
        dll = pe.cstr(name_rva)
        by_name = by_ord = 0
        w = ilt or iat
        k = 0
        while True:
            e = struct.unpack("<Q", pe.read_rva(w + 8 * k, 8))[0]
            if e == 0:
                break
            if e >> 63:
                by_ord += 1
            else:
                by_name += 1
            k += 1
            if k > 4096:
                break
        print(f"  {dll:28s} by name {by_name:4d}  by ordinal {by_ord:4d}")
        if by_name == 0 and by_ord:
            ordinal_only.append(dll)
        desc += 1
        if desc > 200:
            break
    print("\nENTIRELY ordinal-imported DLLs:", ordinal_only or "none")

    print("\nROR13 hashes of handler-related names, searched as little-endian dwords:")
    for n in NAMES:
        h = ror13(n)
        needle = struct.pack("<I", h)
        c = data.count(needle)
        print(f"  {n:38s} {h:#010x}  occurrences in file: {c}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
