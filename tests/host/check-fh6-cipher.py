#!/usr/bin/env python3
"""Pin the recovered outer-protection cipher of the reference FH6 image.

Recovered from `image+0x53cadac` (`f1`), then confirmed against the shipped file:

    keystream[0] = ((len ^ KEY) * MULT) mod 2**64
    keystream[n+1] = keystream[n] * MULT            (one per 8 plaintext bytes)

with MULT = 0xda942043da942043 and KEY = 0xfdfd7759bd295b75.  The strongest
evidence is statistical and is asserted here on a fixed sample so the suite stays
fast: functions of equal length share a keystream, so their decrypted heads must
differ only where their prologues differ, and a large majority must decode.

What must NOT be asserted as true, because it was measured false:
  * the 5 bytes at image+0x537099c are NOT this cipher. No region length below
    2**24 and no 8-aligned mid-region offset reproduces their keystream, so they
    are supplied from the protector's container instead of by decryption.

Run: python3 tests/host/check-fh6-cipher.py
"""
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
IMAGE = ROOT / "Reference/forzahorizon6.exe"

MULT = 0xDA942043DA942043
KEY = 0xFDFD7759BD295B75
MASK = (1 << 64) - 1
BASE = 0x140000000

FAILS = []


def check(ok, msg):
    print(("ok   " if ok else "FAIL ") + msg)
    if not ok:
        FAILS.append(msg)


def note(msg):
    print("note          " + msg)


class PE:
    def __init__(self, path):
        self.data = path.read_bytes()
        lfanew = struct.unpack_from("<I", self.data, 0x3C)[0]
        coff = lfanew + 4
        nsec = struct.unpack_from("<H", self.data, coff + 2)[0]
        optsz = struct.unpack_from("<H", self.data, coff + 16)[0]
        opt = coff + 20
        self.base = struct.unpack_from("<Q", self.data, opt + 24)[0]
        self.sections = []
        sec = opt + optsz
        for i in range(nsec):
            name = self.data[sec + 40 * i:sec + 40 * i + 8].rstrip(b"\0").decode("ascii", "replace")
            vsize, vaddr, rawsize, rawptr = struct.unpack_from("<IIII", self.data, sec + 40 * i + 8)
            self.sections.append((name, vaddr, vsize, rawptr, rawsize))

    def offset(self, rva):
        for name, vaddr, vsize, rawptr, rawsize in self.sections:
            if vaddr <= rva < vaddr + max(vsize, rawsize):
                d = rva - vaddr
                return rawptr + d if d < rawsize else None
        return None

    def read(self, rva, size):
        off = self.offset(rva)
        return b"\0" * size if off is None else self.data[off:off + size]

    def pdata(self):
        for name, vaddr, vsize, rawptr, rawsize in self.sections:
            if name != ".pdata":
                continue
            for i in range(min(vsize, rawsize) // 12):
                b, u, _ = struct.unpack_from("<III", self.data, rawptr + 12 * i)
                if b and u > b:
                    yield b, u


def decrypt(buf, len_):
    out = bytearray(buf)
    rax = ((len_ ^ KEY) * MULT) & MASK
    q = len(out) >> 3
    for i in range(q):
        o = i * 8
        out[o:o + 8] = (int.from_bytes(out[o:o + 8], "little") ^ rax).to_bytes(8, "little")
        rax = (rax * MULT) & MASK
    for i in range(q * 8, len(out)):
        out[i] ^= rax & 0xFF
        rax >>= 8
    return bytes(out)


def decodes(body):
    try:
        import capstone
    except ImportError:
        return None
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
    off = 0
    for insn in md.disasm(body, 0):
        if insn.address != off:
            return False
        off += insn.size
        if off >= len(body):
            break
    return off >= len(body) - 8


def main():
    if not IMAGE.exists():
        print(f"SKIP: {IMAGE} not present")
        return 0
    pe = PE(IMAGE)
    check(pe.base == BASE, f"image base is {BASE:#x}")

    funcs = list(pe.pdata())
    enc = [(b, u) for b, u in funcs if pe.read(b, 1) == b"\xea"]
    check(len(enc) == 4538, f"protected (0xea-headed) functions: {len(enc)}")

    # --- the driver that uses MULT and KEY lives in f1 -----------------------
    body = pe.read(0x53cc2a0, 0x50)
    check(b"\x48\x0f\xaf\xc3" in pe.read(0x53cc2b5, 0x30),
          "f1 multiplies the seed by a register (imul rax, rbx) at the decrypt loop")
    check(bytes.fromhex("48bb432094da432094da") == pe.read(0x53cc23d, 10),
          "f1 loads MULT = 0xda942043da942043 as an immediate")
    check(pe.read(0x53cc247, 2) == bytes.fromhex("84c0") and pe.read(0x53cc249, 1) == b"\x0f",
          "f1 gates ALL decryption on test al, al (the container lookup result)")
    check(pe.read(0x53cc28d, 5) == bytes.fromhex("e8eae0ad00"),
          "f1 calls memcpy before decrypting (the head/region repair)")

    # --- statistical evidence, on a fixed sample ----------------------------
    sample = enc[::7][:600]
    good = bad = 0
    for b, u in sample:
        ln = u - b
        r = decodes(decrypt(pe.read(b, ln), ln))
        if r is None:
            note("capstone unavailable -- decodability not measured")
            break
        good += 1 if r else 0
        bad += 0 if r else 1
    elif_total = good + bad
    if elif_total:
        pct = 100.0 * good / elif_total
        check(pct >= 85.0, f"{good}/{elif_total} sampled bodies decrypt to decodable x86-64 ({pct:.1f}%)")

    # --- the key itself: a wrong KEY gives 4538 uniformly random heads -------
    import collections
    heads = collections.Counter(decrypt(pe.read(b, 5), u - b) for b, u in enc)
    n = len(enc)
    top = heads.most_common(20)
    coverage = 100.0 * sum(c for _, c in top) / n
    check(coverage >= 60.0,
          f"top-20 decrypted heads cover {coverage:.1f}% of {n} functions (random garbage would be ~0.1%)")
    check(heads.most_common(1)[0][0][:1] in (b"\x48", b"\x40"),
          f"the commonest decrypted head starts with a MSVC REX byte: {heads.most_common(1)[0][0].hex()}")

    # --- the falsification result ------------------------------------------
    known = bytes.fromhex("a26037c21c")
    hit = any(((((L ^ KEY) * MULT) & MASK).to_bytes(8, "little"))[:5] == known
              for L in range(1, 0x10000))
    check(not hit, "no region length below 0x10000 yields f2's keystream (head is container-supplied)")

    print()
    if FAILS:
        print(f"{len(FAILS)} check(s) failed")
        return 1
    print("OK: FH6 outer-protection cipher pinned (LCG, length-seeded, single key)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
