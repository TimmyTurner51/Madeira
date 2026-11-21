#!/usr/bin/env python3
"""Require the SSPI modules (kerberos, msv1_0) in every PE farm, per architecture.

Why this exists: Steam's CEF webhelper delay-loads `Kerberos.dll` and
`MSV1_0.dll` for Chromium's negotiate auth. The i386 farm had both; the two
64-bit farms had neither, and the x64 webhelper logged

    004c:err:module:load_dll [dll-missing] #1 L"Kerberos.dll" status=c0000135
    004c:err:module:load_dll [dll-missing] #2 L"MSV1_0.dll"  status=c0000135

`build/wine-pe/farm-modules.txt` now names both. This test is the check that the
listing survives, because a missing entry is invisible until a guest needs it:
the loader reports a delay-load miss as ordinary log noise and the process dies
later, somewhere else.

Deliberately does NOT assert codec/credential behaviour. Without krb5 in the
tree these build from `krb5_ap.c` alone, so they load and report "no
credentials" -- which Chromium is written to fall back from. That is the
property being protected here: the module LOADS.
"""
from pathlib import Path
import struct
import sys

ROOT = Path(__file__).resolve().parents[2]
FARM = ROOT / 'app' / 'Madeira'

# Directory -> (required PE machine, human name)
FARMS = {
    'aarch64-windows': (0xaa64, 'ARM64'),
    'arm64ec-windows': (0x8664, 'AMD64/ARM64EC'),
    'i386-windows':    (0x014c, 'i386'),
}
MODULES = ('kerberos.dll', 'msv1_0.dll')


def machine_of(data):
    if data[:2] != b'MZ':
        return None
    pe = struct.unpack_from('<I', data, 0x3c)[0]
    if data[pe:pe + 4] != b'PE\0\0':
        return None
    return struct.unpack_from('<H', data, pe + 4)[0]


def main():
    failures, checked = [], 0
    for farm, (want, label) in FARMS.items():
        for name in MODULES:
            path = FARM / farm / name
            checked += 1
            if not path.is_file():
                failures.append(f'{farm}/{name}: missing (farm-modules.txt should name it)')
                continue
            data = path.read_bytes()
            got = machine_of(data)
            if got != want:
                failures.append(
                    f'{farm}/{name}: Machine={got if got is None else hex(got)}, want {hex(want)} ({label})')
            elif len(data) < 4096:
                failures.append(f'{farm}/{name}: only {len(data)} bytes, not a real image')

    if failures:
        for f in failures:
            print(f'FAIL {f}')
        print(f'\n{len(failures)} of {checked} SSPI farm files are wrong.')
        print('Build with: build/wine-pe/build-modules.sh msv1_0 kerberos')
        return 1

    print(f'PASS {checked} SSPI farm files present with the right Machine '
          f'({", ".join(sorted(MODULES))} x {len(FARMS)} farms)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
