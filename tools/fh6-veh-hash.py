#!/usr/bin/env python3
"""Find hashed export lookups for the vectored-exception-handler APIs.

The FH6 protector resolves exports by FNV-1a(name.lower()) and compares the
64-bit result against an immediate/constant, exactly as tools/fh6-hash-probes.py
established for kernel32!wine_get_unix_file_name. That is why a *string* search
for "RtlAddVectoredExceptionHandler" finds nothing even though the import table
does not list it either: the name never appears in the image at all.

A live CrossOver run (2026-11-19) shows the protector DOES own a vectored
exception handler -- seh trace: "calling handler at 00000001453E3708" 304,698
times, each servicing a #UD that becomes a SIGSYS direct syscall. So the handler
is installed by *something*, and a hashed lookup is the mechanism that fits the
missing-string evidence.

This scans the image for the hash constants so the claim is measured, not assumed.

Usage: find-veh-hash.py [more names...]
"""
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXE = ROOT / "Reference/forzahorizon6.exe"
LOCAL = Path("/Volumes/RETROBACKUP/SteamLibrary/steamapps/common/ForzaHorizon6/forzahorizon6.exe")
MASK = (1 << 64) - 1

NAMES = [
    "RtlAddVectoredExceptionHandler",
    "RtlRemoveVectoredExceptionHandler",
    "AddVectoredExceptionHandler",
    "RemoveVectoredExceptionHandler",
    "RtlAddVectoredContinueHandler",
    "NtSetInformationProcess",
    "NtSetInformationThread",
    "NtQueryInformationProcess",
    "RtlInstallFunctionTableCallback",
    "RtlAddFunctionTable",
    "SetUnhandledExceptionFilter",
    "NtProtectVirtualMemory",
    "NtAllocateVirtualMemory",
    "NtQueryVirtualMemory",
    "NtCreateThreadEx",
    "VirtualProtect",
    "VirtualAlloc",
    "GetProcAddress",
    "LoadLibraryA",
    "LoadLibraryW",
    "RtlCaptureContext",
    "RtlRestoreContext",
    "RtlVirtualUnwind",
]


def H(name):
    v = 0x811c9dc5
    for c in name.lower().encode():
        v = ((v ^ c) * 0x1000193) & MASK
    return v


def scan(path, hashes):
    d = path.read_bytes()
    hits = {}
    for name, h in hashes.items():
        pat_le = struct.pack("<Q", h)
        # many x86-64 encodings use a 32-bit compare of the low half too
        pat_lo = struct.pack("<I", h & 0xFFFFFFFF)
        where = []
        i = d.find(pat_le)
        while i != -1:
            where.append(("q", i))
            i = d.find(pat_le, i + 1)
            if len(where) > 12:
                break
        j = d.find(pat_lo)
        n = 0
        while j != -1 and n < 6:
            where.append(("d", j))
            n += 1
            j = d.find(pat_lo, j + 1)
        if where:
            hits[name] = where
    return hits


def main():
    names = NAMES + sys.argv[1:]
    hashes = {n: H(n) for n in names}
    for label, path in (("Reference/", EXE), ("local Steam", LOCAL)):
        if not path.exists():
            print(f"{label}: missing {path}")
            continue
        print(f"\n=== {label} ({path.name}, {path.stat().st_size} bytes) ===")
        hits = scan(path, hashes)
        if not hits:
            print("  no hash constant found for any candidate name")
        for name, where in sorted(hits.items()):
            q = [hex(o) for k, o in where if k == "q"]
            dw = [hex(o) for k, o in where if k == "d"]
            print(f"  {name}")
            if q:
                print(f"     64-bit: {', '.join(q[:6])}")
            if dw:
                print(f"     32-bit: {', '.join(dw[:6])}")
    print("\nReminder: a 64-bit hit is strong; a 32-bit-only hit is weak "
          "(4 bytes collide by chance in a 184 MB image).")


if __name__ == "__main__":
    sys.exit(main())
