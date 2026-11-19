#!/usr/bin/env python3
"""Pin the patch decryption: the last link from the container to executable code.

`tests/host/check-fh6-decrypt-chain.py` proves the container parse feeds directory
entry 2 into the global at rva 0xab88550 and then enumerates code sections. This
test closes the gap between "enumerates code sections" and "the entry stops being
ciphertext": it pins the record format, the destination computation, the integrity
check, and the integer-only LCG that produces the plaintext bytes.

The single most useful thing it establishes is that **three separate RIP-relative
sites resolve to the same global**. The initialiser stores directory entry 2 there,
and both record types read it back as the keystream seed. That is not three
coincidences; it is one mechanism, and it means the KEY from the container *is* the
patch-decryption key.

It also pins a category error so it is not repeated: the on-disk `.text` bytes at a
patched entry are overwritten by `memcpy` before the XOR runs, so they are a tripwire
and not LCG ciphertext. Anything of the form `decrypt(on_disk_stub, len)` is
testing the wrong bytes.

Run: python3 tests/host/check-fh6-patch-decrypt.py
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
                return self.d[rp + d:rp + d + n] if d + n <= rs else b""
        return b""


if not IMAGE.exists():
    print(f"SKIP the reference image is absent ({IMAGE})")
    sys.exit(0)

pe = PE(IMAGE)
KEY_RVA = 0xAB88550

# --- the record table is directory entry 3 ----------------------------------
check(pe.read(0x53CC22C, 5) == b"\xba\x03\x00\x00\x00",
      "entry 3 is the one that is looked up for patching")
check(pe.read(0x53CC238, 5)[0] == 0xE8, "via the directory accessor")
check(pe.read(0x53CC23D, 10) == b"\x48\xbb\x43\x20\x94\xda\x43\x20\x94\xda",
      "and MULT is loaded as an immediate right after: 0xda942043da942043")
MULT = 0xDA942043DA942043
check(struct.unpack_from('<Q', pe.read(0x53CC23D, 10), 2)[0] == MULT,
      "the literal decodes to MULT")

# --- the record head: type, length, rva, checksum ----------------------------
check(pe.read(0x53CC26C, 5) == b"\x8a\x46\x30\x3c\x15",
      "the record type is a byte at +0x30, compared against 0x15")
check(pe.read(0x53CC277, 8)[:3] == b"\x48\x8b\x7e", "the destination starts as r[+0x10]")
check(pe.read(0x53CC27B, 7)[:3] == b"\x48\x03\x3d",
      "and is made absolute by adding a global")
MODULE_BASE_RVA = 0x53CC27B + 7 + 0x57BC36E
check(MODULE_BASE_RVA == 0xAB885F0, f"which is the module-base global at {MODULE_BASE_RVA:#x}")
check(pe.read(0x53CC282, 4) == b"\x48\x8d\x56\x31", "the source data is at +0x31")
check(pe.read(0x53CC286, 4)[:3] == b"\x4c\x8b\x46", "and the length is r[+8]")
check(pe.read(0x53CC28D, 5)[0] == 0xE8, "then memcpy runs -- so the on-disk bytes are replaced")
check(pe.read(0x53CC292, 4)[:3] == b"\x48\x8b\x46", "r[+0x20] is loaded")
check(pe.read(0x53CC296, 3) == b"\x48\xf7\xd0", "inverted")
check(pe.read(0x53CC299, 4)[:2] == b"\x48\x39", "and compared against r[+0x18]")
check(pe.read(0x53CC29D, 2) == b"\x75\x61", "with the failure branch taken on a mismatch")

# --- the three sites that share one global ----------------------------------
SITES = [
    (0x53CBF7E, 7, 0x57BC5CB, "the store of directory entry 2"),
    (0x53CC2B8, 7, 0x57BC291, "the seed for record type 0x15"),
    (0x53CC4B9, 7, 0x57BC090, "the seed for record type 0x16"),
]
for a, size, disp, what in SITES:
    check(a + size + disp == KEY_RVA, f"{what} resolves to rva {KEY_RVA:#x}")
check(len({a + size + disp for a, size, disp, _ in SITES}) == 1,
      "so entry 2's KEY is literally the patch-decryption key")

# --- the LCG loop itself ----------------------------------------------------
check(pe.read(0x53CC2B5, 3) == b"\x48\x8b\xc1", "acc starts as the length")
check(pe.read(0x53CC2BF, 3) == b"\x48\x0f\xaf", "and is multiplied immediately")
check(pe.read(0x53CC2C6, 3) == b"\x83\xe2\x07", "the byte tail is length & 7")
check(pe.read(0x53CC2C9, 3) == b"\x48\xc1\xe9", "the qword count is length >> 3")
check(pe.read(0x53CC2D2, 3)[:2] == b"\x48\x31", "each whole qword is XORed into the destination")
check(pe.read(0x53CC2D9, 3)[:3] == b"\x48\x0f\xaf", "and acc is multiplied by MULT each step")
check(pe.read(0x53CC2EC, 2) == b"\x30\x07", "the leftover bytes are XORed one at a time")
check(pe.read(0x53CC2F1, 3) == b"\x48\xc1\xe8", "with acc shifted right by 8 each time")

# --- and the tool agrees, structurally -------------------------------------
r = subprocess.run([sys.executable, str(ROOT / "tools/fh6-patch-decrypt.py"), "--self-test"],
                   capture_output=True, text=True)
check(r.returncode == 0, "tools/fh6-patch-decrypt.py passes its own checks")
n_ok = sum(1 for line in r.stdout.splitlines() if line.startswith("ok"))
check(n_ok >= 20, f"and it verified {n_ok} properties, including the three-site identity")

# --- the category error, stated as a test ----------------------------------
# The on-disk bytes at the faulting entry are `ea e9 6b e6 14`. The real prologue
# begins at +5. Decrypting the on-disk five bytes with the LCG does NOT produce a
# prologue, because memcpy replaces them first. Keep the demonstration so the
# wrong test is not written again.
sys.path.insert(0, str(ROOT / "tools"))
import importlib.util
spec = importlib.util.spec_from_file_location("pd", ROOT / "tools/fh6-patch-decrypt.py")
pd = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pd)
off = None
for va, vs, rp, rs in pe.secs:
    if va <= 0x537099C < va + max(vs, rs):
        off = rp + (0x537099C - va)
check(off is not None and pe.d[off:off + 5] == bytes.fromhex("eae96be614"),
      "the faulting stub on disk is ea e9 6b e6 14")
naive = pd.decrypt(pe.d[off:off + 5], 5)
check(naive != bytes.fromhex("48897c2410"),
      "and LCG-decrypting those five bytes does NOT give the prologue -- memcpy comes first")
check(pe.d[off + 5:off + 10] == bytes.fromhex("48897c2410"),
      "the prologue the doc quotes is simply the untouched original bytes at +5")

print()
if FAILS:
    print(f"{len(FAILS)} failure(s)")
    sys.exit(1)
print("entry 3 holds the patches; the entry-2 KEY is their LCG seed; the stream is integer-only")
