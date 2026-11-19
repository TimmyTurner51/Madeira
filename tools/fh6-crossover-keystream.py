#!/usr/bin/env python3
"""Recover a code protector's keystream by diffing a live process's memory
against the on-disk PE it was mapped from.

The protector in Forza Horizon 6 encrypts selected 4 KB code islands in
forzahorizon6.exe and decrypts them at runtime. Capturing a window while it is
decrypted therefore yields a plaintext/ciphertext pair, and

    keystream[i] = disk_ciphertext[i] XOR memory_plaintext[i]

for that window.

Two hard-won details are encoded here:

* The in-memory PE and the on-disk PE MUST be the same build. Section offsets
  are taken from the on-disk file's own headers rather than a reference copy,
  because a reference copy of a different build silently produces garbage.
* Windows that were not populated at capture time read as all zero. Those are
  reported and skipped instead of being mistaken for a keystream.

Usage:
  fh6-crossover-keystream.py <dump.bin> <va_of_dump_start> [--exe PATH]

VA is the address the dump was taken at (image base is 0x140000000).
"""
import argparse
import collections
import hashlib
import math
import struct
import sys

IMAGE_BASE = 0x140000000


def parse_sections(data):
    e_lfanew = struct.unpack_from("<I", data, 0x3C)[0]
    nsec = struct.unpack_from("<H", data, e_lfanew + 6)[0]
    opt = e_lfanew + 0x18
    soh = struct.unpack_from("<H", data, e_lfanew + 0x14)[0]
    secs = []
    for i in range(nsec):
        o = opt + soh + i * 0x28
        name = data[o:o + 8].rstrip(b"\0").decode("latin1")
        vsz, va, rsz, ra = struct.unpack_from("<IIII", data, o + 8)
        secs.append((name, va, vsz, ra, rsz))
    return secs


def rva_to_off(secs, rva):
    for _name, va, vsz, ra, rsz in secs:
        if va <= rva < va + max(vsz, rsz):
            d = rva - va
            if d < rsz:
                return ra + d
    return None


def entropy(b):
    if not b:
        return 0.0
    c = collections.Counter(b)
    return -sum(v / len(b) * math.log2(v / len(b)) for v in c.values())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dump")
    ap.add_argument("va", help="virtual address the dump starts at, e.g. 0x145360000")
    ap.add_argument("--exe", required=False,
                    default="/Volumes/RETROBACKUP/SteamLibrary/steamapps/common/"
                            "ForzaHorizon6/forzahorizon6.exe")
    ap.add_argument("--out", default=None, help="write recovered keystream here")
    args = ap.parse_args()

    va_start = int(args.va, 16)
    mem = open(args.dump, "rb").read()
    game = open(args.exe, "rb").read()
    secs = parse_sections(game)

    print("exe      :", args.exe)
    print("exe bytes:", len(game), hashlib.sha256(game).hexdigest()[:32])
    print("dump     :", args.dump, len(mem), "bytes at", hex(va_start))

    nonzero = sum(1 for b in mem if b)
    print("nonzero  :", nonzero)
    if nonzero == 0:
        print("RESULT: window was zero (not decrypted at capture time) -- no keystream")
        return 3

    ks = bytearray()
    missing = 0
    for i, m in enumerate(mem):
        off = rva_to_off(secs, va_start + i - IMAGE_BASE)
        if off is None or off >= len(game):
            ks.append(0)
            missing += 1
        else:
            ks.append(m ^ game[off])

    print("mem_ent  : %.3f" % entropy(mem))
    print("mem[:32] :", mem[:32].hex())
    print("ks [:32] :", bytes(ks[:32]).hex())
    if missing:
        print("WARNING  : %d bytes outside any mapped section (set to 0)" % missing)

    if args.out:
        with open(args.out, "wb") as f:
            f.write(bytes(ks))
        print("wrote    :", args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
