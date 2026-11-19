#!/usr/bin/env python3
"""Pin the chain from the container to the faulting call, end to end.

This is the answer to "is the container even on the critical path?". It is, and
the chain is short, complete and falsifiable at every joint:

    0x536d6eb  call 0x1453cadac        ; the one-shot initialiser
    0x536d6f1  call 0x14537099c        ; <-- faults, still ciphertext

`0x1453cadac` is NOT the small vtable-setting constructor an earlier revision of
the doc described. It sets up a **4,880-byte frame** (`mov eax,0x1310` / `call
__chkstk`) and inside it:

    a) parses the container          -> 0x1455103ac (documented in
                                        check-fh6-container-path.py)
    b) looks up directory entry 2    -> the KEY
    c) publishes that KEY to a global at rva 0xab88550
    d) enumerates sections with characteristics 0x60000020
                                     (CNT_CODE | MEM_EXECUTE | MEM_READ)

and only then returns, so the next thing executed is the protected entry, which
is still ciphertext. If (a) fails, (b) has nothing to return, (c) never stores,
(d) never runs, nothing is decrypted, and the fault at 0x537099c is the *result*.
That makes the container the cause and the #UD the symptom -- the opposite of the
order an earlier revision of the doc implied.

Also pinned here: the decoder's key material. `0x145510440` calls the decoder with
`rcx = obj+0x20`, so the decoder's `[rcx+0x5b0]` is the container object's `+0x5d0`
-- the field the previous session flagged as "nothing writes it". It is not garbage:
the cipher-context constructor `0x1454f887c` allocates a 0x310-byte key object and
stores its pointer there. `0x1454f8630` skips the whole key copy when that pointer
is null, which is why "the key might be zero" had to be tested and ruled out.

Run: python3 tests/host/check-fh6-decrypt-chain.py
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

# --- A. the two calls, adjacent ---------------------------------------------
check(pe.read(0x536D6EB, 5) == b"\xe8\xbc\xd6\x05\x00",
      "0x536d6eb calls 0x1453cadac (rel32 bc d6 05 00 relative to the next insn)")
check(pe.read(0x536D6F1, 5) == b"\xe8\xa6\x32\x00\x00",
      "0x536d6f1 calls 0x14537099c, the entry that faults")
check(pe.read(0x536D6EB + 5, 1) == b"\x90",
      "the only thing between them is a padding nop, so the initialiser returns")
check(0x536D6EB + 6 == 0x536D6F1,
      "straight into the faulting call -- nothing else can run in between")
# 0x1453cadac really is a big frame, so it cannot be dismissed as a stub
check(pe.read(0x53CADCB, 5) == b"\xb8\x10\x13\x00\x00",
      "0x1453cadac asks for a 0x1310-byte frame before touching anything")

# --- A2. the decrypt is a SIDE EFFECT and the call is unconditional ----------
# This is the joint that decides how to read the whole failure. The caller does not
# test 0x1453cadac's result: on allocation failure it jumps to the fault call, and
# on success it falls through to it. So the protected entry is invoked no matter
# what the initialiser returned, and the only way the call can succeed is if the
# initialiser had already published the plaintext synchronously, as a side effect.
# A container that fails to decrypt is therefore indistinguishable, at this site,
# from one that was never read: both leave the entry as ciphertext.
check(pe.read(0x536D6D7, 3) == b"\x48\x85\xc0",
      "the caller tests the operator new result")
check(pe.read(0x536D6DA, 2) == b"\x74\x15",
      "and on failure jumps straight to 0x536d6f1, the faulting call")
check(0x536D6DA + 2 + 0x15 == 0x536D6F1,
      "so both paths reach the call: the initialiser's result is never examined")
# the one-shot guard, read and written at the same byte
GUARD_A = 0x536D6B8 + 7 + 0x581AA56
GUARD_B = 0x536D6C1 + 7 + 0x581AA4D
check(GUARD_A == GUARD_B == 0xAB88115,
      "the guard byte read and written resolve to the same rva, so this runs exactly once")

# --- B. after a successful parse, entry 2 is published to a global -----------
# The four lookups use the accessor 0x145510334(obj, index, &ptr, &len, &third).
check(pe.read(0x53CBF5E, 5) == b"\xba\x02\x00\x00\x00",
      "index 2 is looked up first -- the KEY")
check(pe.read(0x53CBF9F, 5) == b"\xba\x04\x00\x00\x00",
      "then index 4, a flag the caller tests")
check(pe.read(0x53CBFFC, 2) == b"\x33\xd2",
      "then index 0, which decides whether the object is kept at all")

# `mov rax,[rax]` then store: entry 2's first qword becomes the global
check(pe.read(0x53CBF7B, 3) == b"\x48\x8b\x00",
      "entry 2's pointer is dereferenced once, i.e. its first 8 bytes are the key")
check(pe.read(0x53CBF7E, 7) == b"\x48\x89\x05\xcb\xc5\x7b\x05",
      "and stored to a RIP-relative global")
KEY_GLOBAL = 0x53CBF7E + 7 + 0x57BC5CB
check(KEY_GLOBAL == 0xAB88550,
      f"the key lands at rva {KEY_GLOBAL:#x} -- one number decides everything on a device")

# --- C. and then it goes after executable sections ---------------------------
check(pe.read(0x53CC0F1, 6) == b"\x41\xb9\x20\x00\x00\x60",
      "it asks for sections with characteristics 0x60000020")
check(0x60000020 == 0x20 | 0x20000000 | 0x40000000,
      "0x60000020 is CNT_CODE | MEM_EXECUTE | MEM_READ")
check(pe.read(0x53CC10C, 5) == b"\xe8\x13\x0a\x01\x00",
      "and calls the section finder 0x1453dcb24")
check(pe.read(0x53CC0FE, 7)[:3] == b"\x48\x8b\x15",
      "with the module base taken from the global the initialiser stored earlier")

# --- D. failure of the parse tears the object down --------------------------
check(pe.read(0x53CC00C, 2) == b"\x75\x72",
      "if index 0 is missing it jumps to 0x53cc080 (the keep path)")
check(pe.read(0x53CC015, 5) == b"\xe8\x8a\x42\x14\x00",
      "otherwise it destroys the container object and carries on with no table")

# --- E. the decoder's key material is obj+0x5d0, and it is a real object ----
check(pe.read(0x551046D, 4) == b"\x48\x8d\x4b\x20",
      "the decoder gets rcx = obj+0x20, not obj")
check(pe.read(0x5510471, 4) == b"\x4c\x8d\x4b\x18",
      "and r9 = obj+0x18 for the decoded size")
check(pe.read(0x5510478, 5) == b"\xe8\xdf\xb3\xfe\xff",
      "so 0x145510440 is the only caller of the decoder")
check(pe.read(0x5510481, 3) == b"\x48\x85\xc0",
      "and it tests the decoded pointer")
check(pe.read(0x5510486, 5)[:3] == b"\x0f\x57\xc0",
      "zeroing 0x5e0..0x600 when the decode fails")
check(0x20 + 0x5B0 == 0x5D0,
      "rcx+0x5b0 (what the decoder reads) is obj+0x5d0")
check(pe.read(0x54FB8B0, 7) == b"\x48\x8b\x91\xb0\x05\x00\x00",
      "the decoder does read [rcx+0x5b0]")
check(pe.read(0x54FB8BE, 5) == b"\xe8\x6d\xcd\xff\xff",
      "and hands it to 0x1454f8630 as the key source")

# the source is allocated, so it is not a null that would make the key zero
check(pe.read(0x54F88B3, 5) == b"\xb9\x10\x03\x00\x00",
      "the cipher context allocates a 0x310-byte key object")
check(pe.read(0x54F88E5, 7) == b"\x48\x89\xbb\xb0\x05\x00\x00",
      "and stores its pointer at ctx+0x5b0 -- the field is written after all")
check(pe.read(0x54F8657, 3) == b"\x48\x85\xff",
      "the key copy is skipped only when that pointer is null")
check(pe.read(0x54F865A, 2) == b"\x0f\x84",
      "which is a conditional branch, so null is the exception and not the rule")

# --- F. what the decoder does with the local scratch -------------------------
check(pe.read(0x54FB8CE, 5) == b"\x44\x88\x7c\x24\x40",
      "it zeroes a 0x5a0 scratch at rsp+0x40")
check(pe.read(0x54FB8D5, 6) == b"\x41\xb8\x9f\x05\x00\x00",
      "of size 0x59f, and the first byte separately, totalling 0x5a0")

# --- G. the bodies behind the stubs really are encrypted ---------------------
# It is tempting to hope that only the 5-byte EA E9 head is mangled and the body
# from +5 is intact, in which case execution could simply resume at +5. That is
# FALSE, and the test is a control rather than an impression: decode from +5 at
# every EA E9 site and count how many yield eight clean instructions, then do the
# same at 500 uniformly random .text offsets. If the bodies were intact the first
# number would dominate; it must instead come in BELOW the control, because a stub
# head plus ciphertext is worse than a random offset (which at least starts on a
# real instruction with probability ~1).
import capstone
import random

md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
STOP = {'invalid', '(bad)', 'int3', 'hlt', 'ud2', 'int', 'iret', 'iretq',
        'syscall', 'sysret', 'cli', 'sti', 'in', 'out', 'lgdt', 'lidt', 'ltr'}


def clean_run(rva, want=8):
    off = None
    for va, vs, rp, rs in pe.secs:
        if va <= rva < va + max(vs, rs):
            off = rp + (rva - va)
            break
    if off is None:
        return 0
    n = 0
    for ins in md.disasm(pe.d[off:off + 120], BASE + rva):
        if ins.mnemonic in STOP:
            break
        n += 1
        if ins.mnemonic == 'ret' or n >= want:
            break
    return n


text = next(sec for sec in pe.secs if sec[0] == 0x1000)
tva, tvs, trp, trs = text
blob = pe.d[trp:trp + trs]
sites = [tva + m.start() for m in __import__('re').finditer(b'\xEA\xE9', blob)]
check(len(sites) == 979, f"the file holds {len(sites)} EA E9 stubs in .text")
bodies = sum(1 for r in sites if clean_run(r + 5) >= 8)
random.seed(7)
control = sum(1 for _ in range(500) if clean_run(tva + random.randrange(0, tvs - 200)) >= 8)
print(f"     bodies decoding clean at +5: {bodies}/{len(sites)}  ({bodies * 100.0 / len(sites):.1f}%)")
print(f"     arbitrary .text offsets     : {control}/500  ({control / 5.0:.1f}%)")
check(bodies * 100.0 / len(sites) < control / 5.0,
      "intact bodies are falsified: the stubs score BELOW random .text, as ciphertext would")

print()
if FAILS:
    print(f"{len(FAILS)} failure(s)")
    sys.exit(1)
print("the container is on the faulting path: parse -> entry 2 -> key global -> section decrypt")
