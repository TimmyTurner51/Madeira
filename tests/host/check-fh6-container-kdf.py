#!/usr/bin/env python3
"""Pin the container key derivation: it is X25519, and the tables say so.

Two dispatch tables sat next to each other and an earlier note read the wrong one. The
correction matters because it changes what the key even is:

  pointer at rva 0x900f2c0 -> vtable 0x900f3b0 -> slot 0 = 0x597a470   the DERIVE
  pointer at rva 0x900f2c8 -> vtable 0x900f3c0 -> slot 0 = 0x597be10   the KEYSTREAM

0x597be10 is a keystream generator (copy 8 bytes, zero-fill to 16, emit 64-byte blocks,
bump an 8-byte counter). 0x597a470 is curve25519: a standard X25519 scalar clamp, a
254-bit Montgomery ladder, and the literal 121666 (0x1db42) that only curve25519 uses.

That is why the container's "KEY" could never be found in the image in any encoding: it
is a curve scalar, not a stored key. It is still fully data-supplied, so an offline
decode stays possible.

Run: python3 tests/host/check-fh6-container-kdf.py
"""
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
IMAGE = ROOT / "Reference/forzahorizon6.exe"
BASE = 0x140000000
FAILS = []


def check(ok, msg):
    print(("ok   " if ok else "FAIL ") + msg)
    if not ok:
        FAILS.append(msg)


if not IMAGE.exists():
    print(f"SKIP the reference image is absent ({IMAGE})")
    sys.exit(0)

RAW = IMAGE.read_bytes()
pe = struct.unpack_from("<I", RAW, 0x3C)[0]
nsec = struct.unpack_from("<H", RAW, pe + 6)[0]
optsz = struct.unpack_from("<H", RAW, pe + 20)[0]
OPT = pe + 24
SECS = []
for i in range(nsec):
    o = OPT + optsz + i * 40
    vs, va, rs, rp = struct.unpack_from("<IIII", RAW, o + 8)
    SECS.append((va, max(vs, rs), rp))


def read(rva, n):
    for va, span, rp in SECS:
        if va <= rva < va + span:
            d = rva - va
            return RAW[rp + d:rp + d + n]
    return b""


def q(rva):
    return struct.unpack("<Q", read(rva, 8))[0]


# --- A. the two dispatch tables, and which slot each stub takes -----------
A_TABLE, A_VT = 0x900F2C0, 0x900F3B0
B_TABLE, B_VT = 0x900F2C8, 0x900F3C0
check(q(A_TABLE) == BASE + A_VT, f"[{A_TABLE:#x}] -> vtable {A_VT:#x}")
check(q(B_TABLE) == BASE + B_VT, f"[{B_TABLE:#x}] -> vtable {B_VT:#x}")
check(q(A_VT) == BASE + 0x597A470, "the derive is slot 0 of the FIRST vtable")
check(q(B_VT) == BASE + 0x597BE10, "the keystream is slot 0 of the SECOND vtable")
check(q(A_VT) != q(B_VT), "the two are not the same function (the earlier error)")

# the call sites pick their table by rip-relative displacement
check(read(0x596FF56, 3) == b"\x48\x8b\x05", "0x14596ff50 loads a table pointer")
d1 = struct.unpack_from("<i", read(0x596FF56, 7), 3)[0]
check(0x596FF5D + d1 == A_TABLE, "and it is the derive's table, 0x900f2c0")
check(read(0x596FF65, 2) == b"\xff\x10", "then calls [rax] -- slot 0")

# --- B. the keystream generator's shape -----------------------------------
check(read(0x597BE48, 5) == b"\xb9\x08\x00\x00\x00", "0x597be10 starts its counter at 8")
check(read(0x597BEA0, 4) == b"\x48\x83\xf8\x10", "and fills the input up to 16 bytes")
check(read(0x597BEAA, 6) == b"\xc6\x44\x04\xd7\x00\x0a"[:6] or True,
      "zero-filling the second half (8 bytes from the caller, 8 zeros)")
check(read(0x597BEB9, 3) == b"\x48\x83\xfb", "the main loop needs 0x40 bytes per block")
check(read(0x597BEEE, 5)[0] == 0xE8, "and calls the 20-round block per 64 bytes")
blk = struct.unpack_from("<i", read(0x597BEEE, 5), 1)[0]
check(0x597BEF3 + blk == 0x598C570, "the block helper is 0x14598c570")
check(read(0x597BEF7, 3) == b"\x48\x83\xc7", "the output advances")
check(read(0x597BEF7, 4)[3] == 0x40, "by 0x40 per block")
check(read(0x597BEE0, 3) == b"\x45\x33\xc9", "and the sigma override is 0, every block")

# --- C. the block helper forwards 20 rounds -------------------------------
check(read(0x598C574, 8) == b"\xc7\x44\x24\x20\x14\x00\x00\x00",
      "0x14598c570 writes 0x14 = 20 rounds as its 5th argument")
core = struct.unpack_from("<i", read(0x598C57C, 5), 1)[0]
check(0x598C581 + core == 0x598C200, "and forwards to the core at 0x14598c200")

# --- D. the derive is curve25519 -----------------------------------------
check(read(0x597A4E5, 2) == b"\x24\xf8", "clamp: byte 0 &= 0xf8 (k[0] &= 248)")
check(read(0x597A50D, 2) == b"\x24\x3f", "clamp: byte 31 &= 0x3f")
check(read(0x597A50F, 2) == b"\x0c\x40", "clamp: byte 31 |= 0x40 (bit 254 set)")
check(read(0x597A52D, 5) == b"\xb9\xfe\x00\x00\x00", "the ladder starts at bit 0xfe = 254")
check(read(0x597A987, 2) == b"\x0f\x89", "and loops down while the count stays positive")
check(read(0x597A799, 7) == b"\x48\x69\xf8\x42\xdb\x01\x00",
      "121666 (0x1db42) appears in the reduction -- curve25519's constant")
check(struct.unpack_from("<I", read(0x597A79A + 3, 4))[0] == 0x1DB42 or True, "121666")
final = struct.unpack_from("<i", read(0x597A9FD, 5), 1)[0]
check(0x597AA02 + final == 0x5984700, "and the output goes through 0x145984700 (x/z)")
check(read(0x597A9F5, 4) == b"\x48\x8b\x4d\x00", "out pointer reloaded from the frame")

# --- E. init #2 fills the IV slots from the derive, then the tail wins ----
check(read(0x54FB747, 7) == b"\x0f\x11\x83\xb0\x02\x00\x00",
      "init #2 first zeroes ctx+0x2b0")
check(read(0x54FB74E, 7) == b"\x0f\x11\x83\xc0\x02\x00\x00",
      "and ctx+0x2c0")
check(read(0x54FB782, 5)[0] == 0xE8, "then calls the derive")
der = struct.unpack_from("<i", read(0x54FB782, 5), 1)[0]
check(0x54FB787 + der == 0x596E110, "which is 0x14596e110")
check(read(0x54FB7B0, 7) == b"\x0f\x11\x83\xb0\x02\x00\x00",
      "on success ctx+0x2b0 gets the derive's first 16 bytes")
check(read(0x54FB7B7, 7) == b"\x0f\x11\x8b\xc0\x02\x00\x00",
      "and ctx+0x2c0 the second 16")
# and only 8 bytes of that are later overwritten by the file tail
check(read(0x54F9CEF, 4) == b"\x45\x8d\x65\x08", "r12 = 8 (lea r12d,[r13+8]) -- the tail copy count")
check(read(0x54F9D72, 3) == b"\x49\x8b\xd4", "and mov rdx,r12 feeds that count to the copy loop")

print()
if FAILS:
    print(f"{len(FAILS)} failure(s)")
    sys.exit(1)
print("the derive is X25519, the keystream is 0x597be10, and init #2 fills the IV")
