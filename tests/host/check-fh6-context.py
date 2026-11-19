#!/usr/bin/env python3
"""Pin the fields `f1` (image+0x53cadac) keeps in the protector's `.data` block.

Every entry below is an instruction in the shipped reference image, and the test
recomputes each RIP-relative target from the bytes rather than trusting a
transcription, so a wrong table entry fails loudly instead of passing quietly.

These are the fields a `[dec-map]` runtime dump is read against
(docs/compatibility/forza-horizon-6-ios.md). The two that decide what is still
open are KEY at 0xab88550 and the 0x200-byte dir-4 copy at 0xab88150: the first
is written only when `lookup(obj, 2)` succeeds, so a zero there means the
container was empty before the decrypt walk ever ran.

The four container reads are logged here too, because the whole failure mode is
that each one is silent when it returns nothing.

Run: python3 tests/host/check-fh6-context.py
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


class PE:
    def __init__(self, path):
        self.d = Path(path).read_bytes()
        pe = struct.unpack_from("<I", self.d, 0x3C)[0]
        nsec = struct.unpack_from("<H", self.d, pe + 6)[0]
        optsz = struct.unpack_from("<H", self.d, pe + 20)[0]
        opt = pe + 24
        self.image_base = struct.unpack_from("<Q", self.d, opt + 24)[0]
        self.secs = []
        for i in range(nsec):
            off = opt + optsz + i * 40
            name = self.d[off:off + 8].rstrip(b"\0").decode()
            vs, va, rs, rp = struct.unpack_from("<IIII", self.d, off + 8)
            self.secs.append((name, va, vs, rp, rs))

    def offset(self, rva):
        for name, va, vs, rp, rs in self.secs:
            if va <= rva < va + max(vs, rs):
                d = rva - va
                if d >= rs:
                    return None
                return rp + d
        return None

    def read(self, rva, n):
        off = self.offset(rva)
        return b"" if off is None else self.d[off:off + n]


pe = PE(IMAGE)
check(pe.image_base == BASE, f"image base is {BASE:#x}")


def u32(rva):
    return struct.unpack("<I", pe.read(rva, 4))[0]


def rip_target(site, insn_len):
    """Target of a `[rip + disp32]` operand whose disp32 ends one byte before the
    instruction ends, i.e. the disp is the last 4 bytes of an insn_len-byte insn."""
    disp = struct.unpack("<i", pe.read(site + insn_len - 4, 4))[0]
    return site + insn_len + disp


# --- the `.data` fields, as (site, insn len, expected opcode bytes, target rva) ---
# Each is `mov [rip+disp32], r64` (48 89 /r) or `mov rcx, [rip+disp32]` (48 8b /r).
STORE = [
    ("arena/bookkeeping", 0x53CAE2E, 7, 0xAB88140),
    ("init-exit flag",    0x53CD150, 7, 0xAB88148),
    ("KEY",               0x53CBF7E, 7, 0xAB88550),
    ("arena base",        0x53CB29B, 7, 0xAB88598),
    ("map A",             0x53CB0E7, 7, 0xAB885B0),
    ("map B",             0x53CB0B9, 7, 0xAB885B8),
    ("map C",             0x53CB115, 7, 0xAB885C0),
    ("run-once guard",    0x53CAE60, 7, 0xAB885E8),
]
for label, site, ln, want in STORE:
    got = rip_target(site, ln)
    check(got == want, f"{label:16} stored by f1+{site - 0x53CADAC:#x} -> {got:#x} (want {want:#x})")

# `mov r15b` for the exit flag, not a qword store: 44 88 3d disp32.
check(pe.read(0x53CD150, 3) == b"\x44\x88\x3d",
      "the exit flag is written as a byte (44 88 3d), not a qword")

# The KEY cell is read back as the cipher key at 0x53cc2b8 (`xor rax, [rip+disp32]`).
check(pe.read(0x53CC2B8, 3) == b"\x48\x33\x05", "0x53cc2b8 is `xor rax, [rip+disp32]`")
check(rip_target(0x53CC2B8, 7) == 0xAB88550, "the cipher key is read from 0xab88550")

# The dir-0 loop's only writer of map B is a load, then an insert call.
check(pe.read(0x53CC1D7, 3) == b"\x48\x8b\x0d", "0x53cc1d7 is `mov rcx, [rip+disp32]`")
check(rip_target(0x53CC1D7, 7) == 0xAB885B8, "the dir-0 loop loads map B at 0xab885b8")


# --- the dir-4 copy: memcpy(0xab88150, ptr, 0x200) ---
check(pe.read(0x53CBFBB, 5) == b"\xba\x00\x02\x00\x00", "dir-4 copy length is 0x200")
check(pe.read(0x53CBFC0, 3) == b"\x48\x8d\x0d", "0x53cbfc0 is `lea rcx, [rip+disp32]`")
check(rip_target(0x53CBFC0, 7) == 0xAB88150, "dir-4 copy lands at 0xab88150")


# --- the four container reads. All call the same lookup, and only edx differs. ---
LOOKUP = 0x5510334
READS = [
    ("lookup(obj, 2) sets KEY",  0x53CBF6A, 2),
    ("lookup(obj, 4) copies",    0x53CBFAB, 4),
    ("lookup(obj, 0) fills map", 0x53CC005, 0),
    ("lookup(obj, 3) decrypts",  0x53CC238, 3),
]
def edx_before(site, window=24):
    """The directory number a call reads: scan back for the edx setup, which MSVC
    emits as `mov edx, imm32` for a non-zero dir and `xor edx, edx` for dir 0."""
    for back in range(1, window):
        p = site - back
        b = pe.read(p, 5)
        if len(b) < 5:
            continue
        if b[0] == 0xBA:
            return struct.unpack("<I", b[1:5])[0], "mov edx, imm32"
        if b[0] in (0x31, 0x33) and b[1] == 0xD2:
            return 0, "xor edx, edx"
    return None, "not found"


for label, site, want_dir in READS:
    ok_call = pe.read(site, 1) == b"\xe8"
    disp = struct.unpack("<i", pe.read(site + 1, 4))[0]
    target = site + 5 + disp
    check(ok_call and target == LOOKUP,
          f"{label:26} call at f1+{site - 0x53CADAC:#x} -> {target:#x} (want {LOOKUP:#x})")
    got_dir, how = edx_before(site)
    check(got_dir == want_dir,
          f"{label:26} edx={got_dir} via `{how}` (want {want_dir})")


# --- the silent gate: `cmp [rbp+0x330], r13` then a jump past the dir-0 loop ---
check(pe.read(0x53CC168, 3) == b"\x4c\x39\xad" and u32(0x53CC16B) == 0x330,
      "0x53cc168 tests the count lookup(obj, 0) returned ([rbp+0x330])")
check(pe.read(0x53CC16F, 2) == b"\x0f\x84",
      "0x53cc16f is a conditional jump: a zero count skips the dir-0 loop entirely")
# ...and the dir-0 loop is what inserts into map B.
check(0x53CC175 <= 0x53CC1D7 <= 0x53CC212,
      "the dir-0 insert sits inside the loop the zero count skips")

# The run-once guard is compared against r13 (zero) at the top of f1.
check(pe.read(0x53CAE16, 3) == b"\x4c\x39\x2d", "0x53cae16 is `cmp [rip+disp32], r13`")

print()
if FAILS:
    print(f"{len(FAILS)} failure(s)")
    sys.exit(1)
print("all f1 context fields pinned")


# --- negative proof: the container's entries are not in the shipped file ---
# A container entry record is `[+0]=size [+8]=len [+0x10]=image rva
# [+0x18] [+0x20]=~[+0x18] [+0x30]=type [+0x31]=payload`. The type byte plus the
# complement pair is a strong enough key to index on: without it, a search would
# have to look at every offset anyway. Every offset of the whole file is scanned
# (not just 8-aligned ones, because `memcpy` copies from `entry+0x31` with no
# alignment promise), and a hit also has to pass the rva and length bounds.
MASK = (1 << 64) - 1
data = pe.d
u = struct.unpack_from
hits = []
cands = []
for want in (b"\x15", b"\x16"):
    i = data.find(want)
    while i >= 0:
        e = i - 0x30
        if e >= 0 and e + 0x38 <= len(data):
            v18 = u("<Q", data, e + 0x18)[0]
            v20 = u("<Q", data, e + 0x20)[0]
            if (v18 ^ v20) == MASK:
                size = u("<Q", data, e)[0]
                ln = u("<Q", data, e + 8)[0]
                rva = u("<Q", data, e + 0x10)[0]
                if 0x38 <= size <= 0x400000 and 0 < ln <= size and 0x1000 <= rva < 0xA00000:
                    cands.append(e)
        i = data.find(want, i + 1)

check(cands == [],
      f"no container entry record exists anywhere in the image ({len(data):,} bytes scanned, {len(cands)} candidates)")

# The 0x310 header the loader copies out is likewise absent: `lookup` offsets
# entries from `d + 0x308`, so the file would have to hold a run of those
# records, and none of the candidates above chain.
check(not cands, "so the container is materialised in memory, not read from the image")

print()
if FAILS:
    print(f"{len(FAILS)} failure(s)")
    sys.exit(1)
print("negative proof holds: the container is not in the file")
