#!/usr/bin/env python3
"""Pin the protector's arena-hunt loop in forzahorizon6.exe.

This is the one place where the difference between the stock-Wine control run and
the iOS failure has to be explained, so the shape of it is asserted byte for byte
rather than described in prose. If a future session re-reads the binary and finds a
different loop, this fails and the doc must be corrected with it.

Confirmed structure (see docs/compatibility/forza-horizon-6-ios.md):

    hint = (mbi.BaseAddress + 0x2000 + mbi.RegionSize) & mask;
    for (;;) {
        if (VirtualAlloc(hint, 0x1001000, 0x3000, 0x40)) break;
        hint += 0x1001000;
    }

Everything asserted here is a byte or a count in the shipped file, so it needs no
phone, no Wine and no bottle. SKIPS when the reference exe is absent (gitignored).

Run: python3 tests/host/check-fh6-arena-hunt.py
"""
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PE = ROOT / "Reference/forzahorizon6.exe"

# The one and only place 0x1001000 is materialised in code.
SIZE_SITE = 0x53CB27A
RETRY_SITE = 0x53CB27E
CALL_SITE = 0x53CB293
TEST_SITE = 0x53CB2A2   # test rax, rax
JE_SITE = 0x53CB2A5     # je <retry>
# Globals that receive MBI.BaseAddress and MBI.RegionSize, and where.
MBI_BASE_GLOBAL = 0xAB885F0
MBI_SIZE_GLOBAL = 0xAB885F8
MBI_BASE_WRITE = 0x53CB19F
MBI_SIZE_WRITE = 0x53CB1AC

# (the retry target is 0x53cb27e, i.e. just past `mov r14d, 0x1001000`)
# 49 03 de            add  rbx, r14        <- reached again on every failure
# 41 b9 40 00 00 00   mov  r9d, 0x40       PAGE_EXECUTE_READWRITE
# 41 b8 00 30 00 00   mov  r8d, 0x3000     MEM_COMMIT|MEM_RESERVE
# 49 8b d6            mov  rdx, r14        size
# 48 8b cb            mov  rcx, rbx        base = hint
# e8 rel32            call <allocator>
# 48 8b f8            mov  rdi, rax
EXPECTED_LOOP = bytes.fromhex(
    "4903de" "41b940000000" "41b800300000"
    "498bd6" "488bcb" "e8" "3cb21200" "488bf8")
# ...and the failure edge: 48 85 c0  test rax,rax / 74 d7  je 0x53cb27e
EXPECTED_TEST = bytes.fromhex("4885c0" "74d7")

failures = []


def check(cond, what, detail=""):
    print(("PASS: " if cond else "FAIL: ") + what)
    if not cond:
        failures.append(what)
        if detail:
            print("        " + str(detail)[:400])


if not PE.exists():
    print("SKIP: %s absent (gitignored reference binary)" % PE.relative_to(ROOT))
    sys.exit(0)

data = PE.read_bytes()
e = struct.unpack_from("<I", data, 0x3C)[0]
nsec = struct.unpack_from("<H", data, e + 6)[0]
optsz = struct.unpack_from("<H", data, e + 20)[0]
opt = e + 24
off = opt + optsz
secs = []
for i in range(nsec):
    name = data[off + i * 40:off + i * 40 + 8].rstrip(b"\0").decode("latin-1")
    vsize, va, rsize, rptr = struct.unpack_from("<IIII", data, off + i * 40 + 8)
    chars = struct.unpack_from("<I", data, off + i * 40 + 36)[0]
    secs.append(dict(name=name, va=va, vsize=vsize, rsize=rsize, rptr=rptr,
                     chars=chars))


def to_off(rva):
    for s in secs:
        if s["va"] <= rva < s["va"] + s["rsize"]:
            return s["rptr"] + (rva - s["va"])
    return None


# --- 1. the constant exists exactly once in code ----------------------------
pat = struct.pack("<I", 0x1001000)
hits = []
for s in secs:
    if not (s["chars"] & 0x20000000):
        continue
    blob = data[s["rptr"]:s["rptr"] + s["rsize"]]
    i = 0
    while True:
        j = blob.find(pat, i)
        if j < 0:
            break
        hits.append(s["va"] + j)
        i = j + 1
check(len(hits) == 1, "0x1001000 (16 MB + 64 KB) is materialised once in code",
      "hits: %s" % ["0x%x" % h for h in hits[:8]])
if hits:
    check(hits[0] == SIZE_SITE,
          "that one site is 0x%x (the arena request)" % SIZE_SITE,
          "found 0x%x" % hits[0])

# --- 2. the loop body is what the doc says ----------------------------------
o = to_off(RETRY_SITE)
got = data[o:o + len(EXPECTED_LOOP)]
check(got == EXPECTED_LOOP,
      "the loop sets size/protect/type and calls with rcx = the hint",
      "expected %s\n        got      %s"
      % (EXPECTED_LOOP.hex(), got.hex()))

# --- 3. failure returns to the "add size" instruction, not past it ----------
o = to_off(TEST_SITE)
got_test = data[o:o + len(EXPECTED_TEST)]
check(got_test == EXPECTED_TEST, "the failure test/je is 48 85 c0 / 74 d7",
      "got %s" % got_test.hex())
o = to_off(CALL_SITE)
call_target = CALL_SITE + 5 + struct.unpack_from("<i", data, o + 1)[0]
o = to_off(JE_SITE)
je_target = JE_SITE + 2 + struct.unpack_from("<b", data, o + 1)[0]
check(je_target == RETRY_SITE,
      "the failure edge jumps back to the `add rbx, r14` retry (0x%x)" % RETRY_SITE,
      "target 0x%x" % je_target)
image_size = max(s["va"] + s["vsize"] for s in secs)
check(0 < call_target < image_size,
      "the call target is an in-image RVA (the allocator wrapper)",
      "target 0x%x, image ends 0x%x" % (call_target, image_size))

# --- 4. the hint comes from an MBI, written exactly once each ---------------
for glob, write_site, field in ((MBI_BASE_GLOBAL, MBI_BASE_WRITE, "BaseAddress"),
                                (MBI_SIZE_GLOBAL, MBI_SIZE_WRITE, "RegionSize")):
    writes = []
    for s in secs:
        if not (s["chars"] & 0x20000000):
            continue
        blob = data[s["rptr"]:s["rptr"] + s["rsize"]]
        # REX.W 89 modrm(05/0d/15/1d/25/2d/35/3d) disp32 -> mov [rip+disp], reg
        for i in range(len(blob) - 7):
            if blob[i] not in (0x48, 0x4C) or blob[i + 1] != 0x89:
                continue
            if blob[i + 2] not in (0x05, 0x0D, 0x15, 0x1D, 0x25, 0x2D, 0x35, 0x3D):
                continue
            disp = struct.unpack_from("<i", blob, i + 3)[0]
            if s["va"] + i + 7 + disp == glob:
                writes.append(s["va"] + i)
    check(len(writes) == 1, "%s (0x%x) is written exactly once" % (field, glob),
          "writes: %s" % ["0x%x" % w for w in writes])
    if writes:
        check(writes[0] == write_site,
              "that write is at 0x%x" % write_site, "found 0x%x" % writes[0])

# --- 5. that write really stores an MBI field, in MBI order -----------------
o = to_off(MBI_BASE_WRITE - 7)
pre = data[o:o + 7]
# 48 8b 85 c8 02 00 00  mov rax, [rbp+0x2c8]   (MBI.BaseAddress)
check(pre == bytes.fromhex("488b85c8020000"),
      "the BaseAddress store reads [rbp+0x2c8] (MBI offset 0)",
      "got %s" % pre.hex())
o = to_off(MBI_SIZE_WRITE - 6)
pre = data[o:o + 6]
# 8b 85 d0 02 00 00     mov eax, [rbp+0x2d0]   (MBI.RegionSize, +8)
check(pre == bytes.fromhex("8b85d0020000"),
      "the RegionSize store reads [rbp+0x2d0] (MBI offset 8)",
      "got %s" % pre.hex())

print()
if failures:
    print("check-fh6-arena-hunt: FAIL (%d)" % len(failures))
    sys.exit(1)
print("PASS: the arena hunt is image-derived and marches by 0x1001000 on failure")
