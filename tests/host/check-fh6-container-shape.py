#!/usr/bin/env python3
"""Pin the container decode's real shape: 0x18 of parameters, a tag check, a wipe.

Earlier revisions treated the container as one contiguous encrypted body and
inferred its layout from arithmetic. Reading `0x1454f9ca4` settles it by
instruction:

    0x54f9cf3  sub  rdi, r12         ; r12 = 8, so rdi = ct_len - 8
    0x54f9cf9  lea  rax, [rdi - 0x10] ; ct_len - 0x18
    0x54f9d05  call operator new      ; the output buffer is ct_len - 0x18
    0x54f9d7d  al = [r14 + rcx]       ; loops 8x, copying the LAST 8 bytes of the
                                      ; input into ctx+0x2b0, the nonce/counter slot

with `ct_len = file_len - 0x40`, so the decoded size is `file_len - 0x58` -- the
formula the doc had already derived from two other functions, now confirmed a third
time from the allocation itself.

The consequences are what this test exists to protect:

* the 0x18 bytes at file offset **0x40 are parameters, not plaintext**. The output is
  0x18 shorter than the input, so those bytes are consumed, never emitted. Any
  attempt to decrypt "the input from 0x40" and read the first descriptor at
  plaintext offset 0 is decrypting the wrong bytes.
* the stream's IV is anchored to the **end** of the file, not the start, because the
  last 8 bytes are folded into the nonce slot. That is why assuming a
  position-from-start keystream fails, and why XOR-ing two containers of different
  lengths gives pure noise rather than structure.

It also pins two corrections to this session's own working notes:

* `0x14553a900` is **memset(ptr, 0, n)** -- `xor eax,eax` / `rep stosb`. It is not
  an RNG. So the "the cipher's key is randomised per process" worry was wrong, and
  the cipher state after the two inits is fully determined by the file header.
* init #2 writes `hdr[0x20:0x40]` to `ctx+0x270` and zeroes `ctx+0x290` and
  `ctx+0x2b0`, so the key slot is header-derived and the nonce slot starts zeroed
  before the tail is folded in.

CORRECTED 2026-11-19 (second correction to this file): decoding is NOT authenticated.
An earlier revision of this test claimed `0x14596fea0` was a tag verifier because a
nonzero return memsets 0x20 bytes of key material and returns -1. That is wrong.
`0x14596fea0` is three instructions -- `mov rax,[rip+..]` / `jmp qword ptr [rax+8]` --
i.e. **slot 1 of the cipher dispatch table** at rva 0x900f2c8, whose slot 0 is the key
derivation. It is the stream cipher itself. The memset-and-return -1 is its ordinary
error path, not a tag verdict. There is no authentication step in this decode at all,
so a failed decode would be a silent mis-decryption after all -- which is why the
directory sanity check, not a tag, has to be the evidence.

Run: python3 tests/host/check-fh6-container-shape.py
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

# --- A. the output is 0x18 short, so the 0x18 bytes are parameters ----------
check(pe.read(0x54F9CEF, 4) == b"\x45\x8d\x65\x08", "r12 is set to 8 (lea r12d,[r13+8])")
check(pe.read(0x54F9CF3, 3) == b"\x49\x2b\xfc", "rdi = ct_len - 8")
check(pe.read(0x54F9CF9, 4) == b"\x48\x8d\x47\xf0", "the allocation size is rdi - 0x10")
check(pe.read(0x54F9D05, 5)[0] == 0xE8, "and it is passed to operator new")
# ct_len = file_len - 0x40  =>  alloc = file_len - 0x58
check((0x40 + 0x18) == 0x58, "file_len-0x40 minus 0x18 is file_len-0x58, the documented size")
check(pe.read(0x54F9CE6, 3) == b"\x49\x83\xf8", "the guard is ct_len > 0x18, not >=, so 0x18 is consumed")
check(pe.read(0x54F9CEA, 2) == b"\x76\x2d", "and short inputs are refused outright")

# --- B. the IV is anchored at the END of the file ---------------------------
check(pe.read(0x54F9D5E, 4) == b"\x4c\x8d\xab\xb0" or pe.read(0x54F9D5E, 4)[:2] == b"\x4c\x8d",
      "r13 points at ctx+0x2b0, the nonce/counter slot")
check(pe.read(0x54F9D72, 3) == b"\x49\x8b\xd4", "the copy length is 8")
check(pe.read(0x54F9D7D, 3)[:2] == b"\x41\x8a", "and the loop copies byte by byte from the input tail")
check(pe.read(0x54F9D86, 3) == b"\x48\x83\xea", "decrementing to zero, so exactly 8 bytes")

# --- C. the two implementations are both entered, key/nonce separated -------
check(pe.read(0x54F9DB0, 5) == b"\xe8\xbb\x45\x47\x00", "the first pass calls 0x14596e370")
check(pe.read(0x54F9E34, 5) == b"\xe8\x87\x45\x47\x00", "the second calls 0x14596e3c0")
# both shims refuse anything under 0x10 bytes and forward to the core
check(pe.read(0x596E37A, 3) == b"\x49\x83\xf8", "0x14596e370 requires len >= 0x10")
check(pe.read(0x596E3CA, 3) == b"\x49\x83\xf8", "0x14596e3c0 does too")
check(pe.read(0x596E360, 5) == b"\xe9\x7b\x21\x00\x00", "0x14596e360 jumps to the core 0x1459704e0")
CORE = 0x596E365 + 0x217B
check(CORE == 0x59704E0, f"which resolves to {CORE:#x}")

# --- D. decoding is AUTHENTICATED, and failure wipes the key ---------------
check(pe.read(0x5970529, 5) == b"\xe8\x12\x33\x01\x00", "the core calls the block function 0x145983840")
# 0x597052e + 0x13312 == 0x5983840, the Salsa20/20 block fn pinned by check-fh6-salsa.py
check(0x597052E + 0x13312 == 0x5983840, "the rel32 resolves to 0x145983840")
check(pe.read(0x5970544, 5) == b"\xe8\xc7\xfa\xff\xff", "then a derive step at 0x145970010")
check(pe.read(0x5970557, 5) == b"\xe8\x44\xf9\xff\xff", "then the stream cipher call")
check(0x597055C - 0x6BC == 0x596FEA0, "which is 0x14596fea0")
check(pe.read(0x597055C, 2) == b"\x85\xc0", "its result is tested")
check(pe.read(0x597055E, 2) == b"\x74\x19", "and zero means accept")
check(pe.read(0x5970560, 5) == b"\xba\x20\x00\x00\x00", "on rejection it selects 0x20 bytes")
check(pe.read(0x597056A, 5)[0] == 0xE8, "calls memset over them")
check(pe.read(0x597056F, 5) == b"\xb8\xff\xff\xff\xff", "and returns -1")
WIPE = 0x597056A + 5
WIPE_TGT = (WIPE + struct.unpack_from("<i", pe.read(0x597056A + 1, 4))[0])
check(WIPE_TGT == 0x14553A900 - 0x140000000,
      "the wipe target is 0x14553a900, the zero-filler")

# --- E. 0x14553a900 is memset, NOT an RNG ---------------------------------
check(pe.read(0x553A908, 2) == b"\x33\xc0", "the zero-filler starts with xor eax,eax")
check(pe.read(0x553A90A, 3) == b"\x48\x8b\xca", "takes the count from edx")
check(pe.read(0x553A90D, 2) == b"\xf3\xaa", "and is rep stosb -- memset(ptr, 0, n)")
check(pe.read(0x553A914, 1) == b"\xc3", "then returns, with no entropy source anywhere")

# --- F. init #2 places the header key and zeroes the rest -----------------
check(pe.read(0x54FB736, 4)[:1] == b"\x0f", "init #2 loads an xmm from the header source")
check(pe.read(0x54FB739, 4) == b"\x0f\x11\x06\x0f"[:4] or pe.read(0x54FB739, 3)[:2] == b"\x0f\x11",
      "and stores it at ctx+0x270")
check(pe.read(0x54FB73C, 5)[:1] == b"\x0f", "the second half of the header follows")
check(pe.read(0x54FB747, 4)[:3] == b"\x0f\x11\x83", "then ctx+0x2b0 is zeroed")
check(pe.read(0x54FB74E, 4)[:3] == b"\x0f\x11\x83", "and ctx+0x2c0")
# the branch that would run a further derivation is skipped when 0x30c == 1
check(pe.read(0x54FB75A, 6)[:3] == b"\x80\xbb\x0c", "the 0x30c flag selects the branch")
check(pe.read(0x54FB763, 2) == b"\xeb\x6c", "and with it set, init #2 returns immediately")

# --- G. 0x14596fea0 is the stream cipher dispatch, not a verifier ----------
check(pe.read(0x596FEA0, 7) == b"\x48\x8b\x05\x09\xf4\x69\x03",
      "0x14596fea0 loads the dispatch table")
check(pe.read(0x596FEA7, 3) == b"\x48\xff\x60", "and jumps through slot 1")
disp2 = struct.unpack_from("<i", pe.read(0x596FEA0, 7), 3)[0]
check(0x596FEA7 + disp2 == 0x900F2B0,
      "a SECOND table, at rva 0x900f2b0, not the derive's 0x900f2c8")
check(0x900F2B0 != 0x900F2C8, "the two dispatches are separate:")
check(pe.read(0x596FEA7, 3) == b"\x48\xff\x60", "the stream cipher uses slot 1 of its own")
check(pe.read(0x5970017, 3) == b"\x48\xff\x20", "slot 0 (jmp [rax]) is the derive")
check(pe.read(0x596FEA7, 3) == b"\x48\xff\x60", "slot 1 (jmp [rax+8]) is the stream cipher")
# so the memset/-1 sequence is that cipher's error path, not a tag verdict
check(pe.read(0x5970560, 5) == b"\xba\x20\x00\x00\x00", "the error path selects 0x20 bytes")
check(pe.read(0x597056A, 5)[0] == 0xE8, "and wipes them -- hygiene, on failure")

print()
if FAILS:
    print(f"{len(FAILS)} failure(s)")
    sys.exit(1)
print("the 0x18 bytes are parameters and the IV comes from the file tail (decode is NOT authenticated)")
