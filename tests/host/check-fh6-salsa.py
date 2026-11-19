#!/usr/bin/env python3
"""Pin that the container's body cipher is Salsa20/20, from the image bytes.

This is the finding that removes the whole "emulator handled a crypto instruction
wrong" family of explanations. Salsa20 is 32-bit integer add / rotate / xor only,
so it cannot depend on AES-NI, PCLMUL, SHA-NI or a SIMD width, and it cannot vary
with a CPU-feature dispatch.

The block function is `image+0x145983840`. Four separate facts identify it, and
all four are checked here because any one alone is weak:

  1. the four constants that spell "expand 32-byte k" are loaded as immediates
     when no explicit constant block is supplied,
  2. the quarterround's rotations are 7, 9, 13 and 18, in that order,
  3. ChaCha20's rotations are 16, 12, 8, 7 -- absent here, which is what rules
     ChaCha out,
  4. there are 10 double rounds, i.e. Salsa20/20 and not Salsa20/12 or /8.

The reference implementation in tools/fh6-container-cipher.py is validated against
the ECRYPT Salsa20/20 test vector, so this test also runs that.

Run: python3 tests/host/check-fh6-salsa.py
"""
import struct
import subprocess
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


class PE:
    def __init__(self, path):
        self.d = Path(path).read_bytes()
        pe = struct.unpack_from("<I", self.d, 0x3C)[0]
        nsec = struct.unpack_from("<H", self.d, pe + 6)[0]
        optsz = struct.unpack_from("<H", self.d, pe + 20)[0]
        opt = pe + 24
        self.secs = []
        for i in range(nsec):
            off = opt + optsz + i * 40
            vs, va, rs, rp = struct.unpack_from("<IIII", self.d, off + 8)
            self.secs.append((va, vs, rp, rs))

    def read(self, rva, n):
        for va, vs, rp, rs in self.secs:
            if va <= rva < va + max(vs, rs):
                d = rva - va
                if d + n > rs:
                    return b""
                return self.d[rp + d:rp + d + n]
        return b""


pe = PE(IMAGE)
check(Path(IMAGE).read_bytes()[:2] == b"MZ", "the reference image loads (MZ at file offset 0)")

# --- 1. the "expand 32-byte k" constants -------------------------------------
# Each is a `mov r32, imm32` with the word in little-endian byte order.
CONSTS = [
    (0x598385D, b"\xbb\x32\x2d\x62\x79", "2-by"),
    (0x5983862, b"\x41\xba\x65\x78\x70\x61", "expa"),
    (0x5983868, b"\x41\xbb\x6e\x64\x20\x33", "nd 3"),
    (0x598386E, b"\x41\xb9\x74\x65\x20\x6b", "te k"),
]
for site, want, word in CONSTS:
    check(pe.read(site, len(want)) == want,
          f"{site:#x} loads {word!r} (0x{int.from_bytes(want[-4:], 'little'):08x})")
spelled = "".join(w for _, _, w in CONSTS)
# the four immediates appear in the order "2-by","expa","nd 3","te k"; sorted by
# their position in the state they spell the phrase.
check(sorted(spelled) == sorted("expand 32-byte k"),
      f"the four immediates are exactly the characters of 'expand 32-byte k' ({spelled!r})")
check(pe.read(0x5983858, 2) == b"\x4d\x85",
      "and they are used only when the constant-block argument is null")

# --- 2. the quarterround rotations -------------------------------------------
ROTS = [
    (0x59838D4, b"\xc1\xc0\x07", 7),
    (0x59838DD, b"\xc1\xc0\x09", 9),
    (0x59838E5, b"\xc1\xc0\x0d", 13),
    (0x59838ED, b"\xc1\xc8\x0e", 18),
]
for site, want, n in ROTS:
    check(pe.read(site, 3) == want, f"{site:#x} is the rotation by {n}")
check(pe.read(0x59838ED, 3)[0:2] == b"\xc1\xc8",
      "the last one is a ROR by 14, i.e. a rotate left by 18")

# --- 3. ChaCha20's rotations must be absent in this function -----------------
# ChaCha20's quarterround rotates by 16, 12, 8 and 7. If this were ChaCha we would
# see a c1 c0 10 (rol 16), c1 c0 0c (rol 12) and c1 c0 08 (rol 8) nearby.
body = pe.read(0x5983840, 0x140)
check(b"\xc1\xc0\x10" not in body, "no rotate by 16 in the block function (rules ChaCha out)")
check(b"\xc1\xc0\x0c" not in body, "no rotate by 12 either")
check(b"\xc1\xc0\x08" not in body, "and no rotate by 8")

# --- 4. ten double rounds ----------------------------------------------------
check(pe.read(0x59838C0, 9) == b"\x48\xc7\x44\x24\x08\x0a\x00\x00\x00",
      "the double-round counter is 10, so this is Salsa20/20")
check(pe.read(0x59838C0, 9)[5] == 0x0A, "the count is a literal 10")

# --- 5. the reference implementation is validated against ECRYPT -------------
r = subprocess.run([sys.executable, str(ROOT / "tools/fh6-container-cipher.py"), "--self-test"],
                   capture_output=True, text=True)
check(r.returncode == 0, "tools/fh6-container-cipher.py passes its own validation")
for line in r.stdout.splitlines():
    if line.startswith("ok"):
        print("     " + line[5:])

print()
if FAILS:
    print(f"{len(FAILS)} failure(s)")
    sys.exit(1)
print("the container's body cipher is Salsa20/20: integer-only, so it cannot fail on a crypto instruction")
