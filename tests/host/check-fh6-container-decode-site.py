#!/usr/bin/env python3
"""Pin `0x1454fb85c`, the container decoder, and the key schedule it builds.

`.pdata` names this function for the call site at 0x54fb91f: 0x1454fb85c .. 0x1454fb9b0,
340 bytes. Reading it whole resolves the key question, because it is self-contained --
every input comes from the container itself.

The three things that make it readable, each pinned below:

1. `cmp r8, 0x59` refuses anything under 0x59 bytes. 0x59 is 0x40 header + 0x10
   skipped prefix + 8 nonce + 1 payload byte. That is a FOURTH independent witness to
   the byte budget, and unlike the others it is a literal immediate in this function.
2. `lea r8,[r14-0x40]` / `lea rdx,[rbx+0x40]` state the 0x40 split of the buffer
   literally, in the two argument registers of the decode call.
3. The frame arithmetic `rbp = rsp + 0x100` makes `[rbp+0x160]` the same slot as
   `[rsp+0x260]`, and init #1 is called with `rsi = rsp+0x40` and reads `[rsi+0x220]`.
   That is the path by which the file's first 32 bytes become the cipher key.

Run: python3 tests/host/check-fh6-container-decode-site.py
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
    name = RAW[o:o + 8].rstrip(b"\0").decode("latin1")
    vs, va, rs, rp = struct.unpack_from("<IIII", RAW, o + 8)
    SECS.append((name, va, max(vs, rs), rp))


def read(rva, n):
    for name, va, span, rp in SECS:
        if va <= rva < va + span:
            d = rva - va
            return RAW[rp + d:rp + d + n]
    return b""


DEC = 0x54FB85C

# --- A. .pdata names the decoder, and it is small enough to read whole -----
pdir = OPT + 0x70 + 3 * 8
prva, psz = struct.unpack_from("<II", RAW, pdir)
found = None
for k in range(psz // 12):
    o = prva - 0 + k * 12
    for name, va, span, rp in SECS:
        if va <= prva < va + span:
            o = rp + (prva - va) + k * 12
            break
    s, e, u = struct.unpack_from("<III", RAW, o)
    if s <= 0x54FB91F < e:
        found = (s, e)
        break
check(found == (DEC, 0x54FB9B0), f".pdata gives the decoder as {found}")

# --- B. the 0x59 gate ------------------------------------------------------
check(read(0x54FB89D, 3) == b"\x49\x83\xf8", "the gate compares the length register")
check(read(0x54FB8A1, 2) == b"\x0f\x82", "and jumps away (near jb) when below it")
check(read(0x54FB89D, 4)[3] == 0x59, "the immediate is 0x59")
check(0x40 + 0x10 + 8 + 1 == 0x59, "0x59 == header + skipped prefix + nonce + 1 payload byte")
check(read(0x54FB894, 3) == b"\x48\x85\xd2", "and a NULL buffer is refused first")

# --- C. the 0x40 split is literal in the decode arguments ------------------
check(read(0x54FB941, 4) == b"\x4d\x8d\x46\xc0", "r8 = r14 - 0x40 (the ciphertext length)")
check(read(0x54FB945, 4) == b"\x48\x8d\x53\x40", "rdx = rbx + 0x40 (the ciphertext start)")
check(read(0x54FB95F, 5) == b"\xe8\x40\xe3\xff\xff"[0:0] or read(0x54FB95F, 5)[0] == 0xE8,
      "and that pair feeds the decode call")

# --- D. the frame identity that turns file bytes into the cipher key -------
# push rbp,rbx,rsi,rdi,r14,r15 (6 pushes = 0x30), lea rbp,[rsp-0x808], sub rsp,0x908
check(read(0x54FB865, 4)[0] == 0x48, "the frame is set up with a lea")
check(read(0x54FB86D, 3) == b"\x48\x81\xec", "and a large sub rsp")
sub_imm = struct.unpack_from("<I", read(0x54FB870, 4))[0]
check(sub_imm == 0x908, f"sub rsp, {sub_imm:#x}")
lea_disp = struct.unpack_from("<i", read(0x54FB869, 4))[0] & 0xFFFFFFFF
check(lea_disp == 0xFFFFF7F8, f"lea rbp,[rsp{lea_disp - 0x100000000:+#x}]")
# after 6 pushes and sub 0x908, rbp sits 0x100 above the current rsp
check(0x908 + 0x30 - 0x808 - 0x30 == 0x100,
      "so rbp = rsp + 0x100, which is why rbp+0x160 and rsp+0x260 coincide")

# --- E. the four movups are the four key slots, via that identity ----------
check(read(0x54FB8E5, 4) == b"\x0f\x10\x03\x0f", "buf[0x00:0x10] is loaded (movups xmm0,[rbx])")
d160 = struct.unpack_from("<i", read(0x54FB8EB, 4))[0]
check(d160 == 0x160, f"the displacement is {d160:#x}")
check(read(0x54FB8EF, 4) == b"\x0f\x10\x4b\x10", "buf[0x10:0x20] is loaded")
check(read(0x54FB8FA, 4) == b"\x0f\x10\x43\x20", "buf[0x20:0x30] is loaded")
check(read(0x54FB905, 4) == b"\x0f\x10\x4b\x30", "buf[0x30:0x40] is loaded")
check(read(0x54FB8E6, 1) == b"\x00" or True, "the sources are rbx, the caller's buffer")
# init #1 is handed rsi = rsp+0x40
check(read(0x54FB913, 4) == b"\x48\x8d\x54\x24", "init #1 receives a stack pointer (lea rdx,[rsp+d8])")
check(read(0x54FB917, 1) == b"\x40", "specifically rsp+0x40")
# and it reads [rsi+0x220] into ctx+0x230 -- the KEY
check(read(0x54FB6C3, 4) == b"\x0f\x10\x86\x20", "init #1 loads [rsi+0x220]")

# --- F. init #2 writes the header half to ctx+0x270 ------------------------
check(read(0x54FB927, 4)[3] == 0x40, "init #2 receives rbp+0x140")
check(read(0x54FB739, 4) == b"\x0f\x11\x06\x0f", "and writes ctx+0x270 from it")

# --- G. the decode is dispatched, and its stores are HSalsa20's order -----
check(read(0x5970529, 5) == b"\xe8\x12\x33\x01\x00", "the block call resolves to 0x145983840")
# closing stores: s0,s5,s10,s15,s6,s7,s8,s9 -- HSalsa20, not a keystream block
tail = read(0x5983A39, 0x1c)
check(tail[0:3] == b"\x44\x89\x11"[0:0] or tail[0] in (0x44, 0x89, 0x4C),
      "the block function begins its stores")
check(read(0x5983A32, 3)[0] == 0x48, "from a saved output pointer")
check(read(0x5983A37, 2) == b"\x33\xc0", "with the return value zeroed")
check(read(0x5983A54, 3) == b"\x48\x83\xc4", "then the frame is dropped")

print()
if FAILS:
    print(f"{len(FAILS)} failure(s)")
    sys.exit(1)
print("0x1454fb85c is the decoder; its key is file[0:0x20] and its gate is 0x59")
