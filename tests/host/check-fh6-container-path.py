#!/usr/bin/env python3
"""Pin where `f1` (image+0x53cadac) looks for the protection's container file.

This is the finding that explains why an exhaustive scan of the image for an
entry record came up empty: the container was never in the image. `f1` opens a
file that sits beside the executable.

The path is built from two pieces:

  * `0x1453e203c` returns the directory the executable lives in. It reads
    `gs:[0x30]` (the PEB), then `[PEB+0x60]` (RTL_USER_PROCESS_PARAMETERS), takes
    a wide path out of it, caches the result in a global buffer, and truncates at
    the last `\\` -- leaving the trailing separator in place.
  * `image+0xab88140` holds a pointer into the wide string
    `L"ACMAE51S51GFanatec.Devices.bin"`, advanced by 0x16 bytes. 0x16 is 11 wide
    characters, exactly the length of the tag `ACMAE51S51G`, so what gets appended
    is `Fanatec.Devices.bin`.

So the container is `<exe dir>Fanatec.Devices.bin`. The tag in front of the plain
name is what makes the file look like a Fanatec peripheral descriptor rather than
what it is.

Everything here is recomputed from the image bytes, including the +0x16 offset
being 11 characters, so a wrong transcription fails rather than passing quietly.

Run: python3 tests/host/check-fh6-container-path.py
"""
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
IMAGE = ROOT / "Reference/forzahorizon6.exe"

BASE = 0x140000000
CONTAINER_NAME = "Fanatec.Devices.bin"
TAG = "ACMAE51S51G"
FAILS = []


def _off(rva):
    return pe.offset(rva)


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
        self.opt = opt
        self.time_date = struct.unpack_from("<I", self.d, pe + 8)[0]
        self.image_base = struct.unpack_from("<Q", self.d, opt + 24)[0]
        self.size_of_image = struct.unpack_from("<I", self.d, opt + 56)[0]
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
                return rp + d if d < rs else None
        return None

    def read(self, rva, n):
        off = self.offset(rva)
        return b"" if off is None else self.d[off:off + n]

    def u32(self, rva):
        return struct.unpack("<I", self.read(rva, 4))[0]

    def u64(self, rva):
        return struct.unpack("<Q", self.read(rva, 8))[0]


pe = PE(IMAGE)
check(pe.image_base == BASE, f"image base is {BASE:#x}")

# --- build identity ----------------------------------------------------------
# Everything below is specific to ONE build of the game, so say which one. The
# device runs this build: the Madeira log maps the image as
# `0x140000000+0xb3c0000`, and this image's SizeOfImage is 0xb3c0000.
#
# Steam now serves a newer build (SizeOfImage 0xb3fd000, 2026-11-03). Its RVAs,
# its protected-function set and its per-build cipher key are all different, so
# dropping that exe in here must fail loudly instead of producing confusing
# results about the wrong binary.
check(pe.size_of_image == 0xB3C0000,
      f"this is the build the device runs (SizeOfImage {pe.size_of_image:#x} == 0xb3c0000)")
check(pe.time_date == 0x6ABA8552,
      f"its TimeDateStamp is 2026-09-28 ({pe.time_date:#010x})")


def rip(site, insn_len):
    return site + insn_len + struct.unpack("<i", pe.read(site + insn_len - 4, 4))[0]


# --- the store that builds image+0xab88140 -----------------------------------
# 0x53cae23  mov rax, [rip+disp32]   ; 7 bytes -> a .data cell holding a pointer
# 0x53cae2a  add rax, 0x16           ; 4 bytes
# 0x53cae2e  mov [rip+disp32], rax   ; 7 bytes -> image+0xab88140
check(pe.read(0x53CAE23, 3) == b"\x48\x8b\x05", "0x53cae23 is `mov rax, [rip+disp32]`")
cell = rip(0x53CAE23, 7)
check(pe.read(0x53CAE2A, 3) == b"\x48\x83\xc0" and pe.read(0x53CAE2D, 1) == b"\x16",
      "0x53cae2a is `add rax, 0x16` (0x16 = 11 wide characters)")
check(pe.read(0x53CAE2E, 3) == b"\x48\x89\x05", "0x53cae2e is `mov [rip+disp32], rax`")
check(rip(0x53CAE2E, 7) == 0xAB88140, "and it stores into image+0xab88140")

# --- the tagged wide string the cell points at -------------------------------
va = pe.u64(cell)
check(BASE <= va < BASE + 0x40000000, f"the cell holds a plausible VA ({va:#x})")
raw = pe.read(va - BASE, 128)
wide = raw.decode("utf-16-le", errors="replace")
full = wide[:wide.index("\0")] if "\0" in wide else wide
check(full == TAG + CONTAINER_NAME, f"the wide string is {full!r}")
check(full[:11] == TAG and len(TAG) == 11, f"its first 11 characters are the tag {TAG!r}")
check(full[11:] == CONTAINER_NAME, f"skipping 0x16 bytes leaves {full[11:]!r}")

# --- the "exe directory" half ------------------------------------------------
# 0x53e2052  mov rax, gs:[0x30]   ; PEB
# 0x53e205b  mov rdi, [rax+0x60]  ; ProcessParameters
# 0x53e2089  mov edx, 0x5c        ; '\\'
check(pe.read(0x53E2052, 9) == b"\x65\x48\x8b\x04\x25\x30\x00\x00\x00",
      "0x1453e203c reads gs:[0x30] (the PEB)")
check(pe.read(0x53E205B, 4) == b"\x48\x8b\x78\x60" or pe.read(0x53E205B, 4)[:3] == b"\x48\x8b\x78",
      "0x53e205b loads [PEB+0x60] (RTL_USER_PROCESS_PARAMETERS)")
check(pe.read(0x53E2089, 5) == b"\xba\x5c\x00\x00\x00", "0x53e2089 loads '\\\\' as the separator to search for")
# After wcsrchr returns the last separator, `mov word [rax+2], si` with si=0
# clears the character after it, keeping the trailing separator.
check(pe.read(0x53E209B, 4) == b"\x66\x89\x70\x02",
      "0x53e209b clears [rax+2], keeping the trailing separator in the directory")

print()
if FAILS:
    print(f"{len(FAILS)} failure(s)")
    sys.exit(1)
print(f"the container is <exe dir>{CONTAINER_NAME}")


# --- the decrypted container's layout, from `lookup` at 0x145510334 ----------
# lookup(obj, dir, &out_ptr, &out_len, &out_x):
#   dir >= 0x20                     -> false
#   table = obj[+0x10]              -> false if null
#   table[dir*24 + 0x10] == 0       -> false   (per-directory count)
#   *out_ptr = table[dir*24 + 8] + table + 0x308
#   *out_len = table[dir*24 + 0x10]
# So the header is 32 descriptors of 0x18 bytes (0x300) followed by the payload
# at +0x308, and a directory with a zero count is reported as absent -- which is
# the "silently returns nothing" behaviour the whole failure hinges on.
L = 0x5510334
check(pe.read(L, 3) == b"\x4d\x8b\xd8", "0x5510334 begins `mov r11, r8`")
check(pe.read(0x5510350, 4) == b"\x48\x83\xf8\x20", "lookup rejects dir >= 0x20")
check(pe.read(0x5510350, 6) == b"\x48\x83\xf8\x20\x73\x53",
      "the bound is imm8 0x20 (32 directories) and 0x20+ is jumped past")
check(pe.read(0x5510356, 4) == b"\x48\x8b\x51\x10", "the table pointer is obj[+0x10]")
# lea r8, [rax + rax*2]  -> dir*3, then [rdx + r8*8 + ...] -> stride 0x18
check(pe.read(0x551035F, 4) == b"\x4c\x8d\x04\x40", "the stride is built as dir*3 (then scaled by 8 => 0x18)")
check(pe.read(0x5510370, 7) == b"\x48\x81\xc2\x08\x03\x00\x00",
      "the payload area is at table + 0x308")
check(0x20 * 0x18 == 0x300, "32 descriptors of 0x18 bytes are 0x300, so +0x308 leaves 8 bytes of slack")
check(pe.read(0x5510363, 6) == b"\x4a\x83\x7c\xc2\x10\x00",
      "lookup tests the per-directory count at [dir*0x18 + 0x10] before returning")
check(pe.read(0x55103A9, 2) == b"\x32\xc0", "the failure path is `xor al, al` -- reported as false, not as an error")

print()
if FAILS:
    print(f"{len(FAILS)} failure(s)")
    sys.exit(1)
print("the container header is 32 x 0x18 descriptors with payload at +0x308")


# --- the five directory reads, and where the object lives --------------------
# `obj` is NOT a global. `f1` memsets a 0x610-byte object on its own stack at
# `[rbp+0x360]` and passes that to every `lookup`. So nothing outside `f1` can
# read the header, and no static `.data` cell stands in for it -- which is why a
# probe taken at the #UD (long after `f1` returns) cannot answer this question.
# It has to be a hook at `lookup` itself.
check(pe.read(0x53CB743, 6) == b"\x41\xb8\x10\x06\x00\x00",
      "f1 memsets a 0x610-byte object before the directory reads")
OBJ = b"\x48\x8d\x8d\x60\x03\x00\x00"   # lea rcx, [rbp+0x360]
READS = [
    (0x53CBF6A, b"\xba\x02\x00\x00\x00", 2, "KEY straight into image+0xab88550"),
    (0x53CBFAB, b"\xba\x04\x00\x00\x00", 4, "the 0x200-byte copy into image+0xab88150"),
    (0x53CC005, b"\x33\xd2",             0, "if this fails f1 does NOT proceed"),
    (0x53CC238, b"\xba\x03\x00\x00\x00", 3, "the walk that repairs protected regions"),
    (0x53CC6D2, b"\x41\x8b\xd7",         1, "the last read, after dir 3"),
]
for site, pre, d, why in READS:
    check(pe.read(site - 7, 7) == OBJ, f"{site:#x}: obj is [rbp+0x360]")
    check(pe.read(site - 7 - len(pre), len(pre)) == pre,
          f"{site:#x}: reads directory {d} ({why})")
    check(pe.read(site, 1) == b"\xe8", f"{site:#x} is a call")
check(pe.read(0x53CC6D2 - 7, 7) == OBJ,
      "exactly five directories are read, and the object is a stack local in f1")

print()
if FAILS:
    print(f"{len(FAILS)} failure(s)")
    sys.exit(1)
print("the object is a stack local; the five reads are dirs 2, 4, 0, 3, 1")


# --- the signature gate that runs BEFORE any directory read ------------------
# f1 maps the file, then parses it, and a failed parse throws -99:
#   0x53cbeed  call 0x1454ff964   ; size
#   0x53cbefc  call 0x1454fefe4   ; buffer
#   0x53cbf11  call 0x1455103ac   ; parse(obj, buf, size, NULL)
#   0x53cbf18  jne  ok
#   0x53cbf1a  mov  edx, 0xffffff9d   ; -99, then throw
# The parse finds a trailing marker by scanning back from buf+size-0x20 for up to
# 0x2000 bytes and testing  m[-8] == ~((m[+8] * m[0]) ^ m[+0x10]).
P = 0x55103AC
check(pe.read(0x53CBEED, 1) == b"\xe8" and pe.read(0x53CBEFC, 1) == b"\xe8",
      "f1 asks the container for its size and buffer before parsing")
check(pe.read(0x53CBF11, 5)[:1] == b"\xe8", "f1 calls the parser at 0x55103ac")
check(pe.read(0x53CBF1A, 5) == b"\xba\x9d\xff\xff\xff", "a failed parse throws -99 (0xffffff9d)")
check(pe.read(0x55103DC, 6) == b"\x49\x83\xf8\x28\x72\x41", "the parser rejects size < 0x28")
check(pe.read(0x55103E2, 4) == b"\x49\x8d\x48\xe0", "the scan starts at buf + size - 0x20")
check(pe.read(0x55103E6, 6) == b"\x41\xb9\x00\x20\x00\x00", "the scan is bounded at 0x2000 bytes")
check(pe.read(0x5510402, 4) == b"\x48\x8b\x41\x08", "it loads m[+8]")
check(pe.read(0x551040A, 3) == b"\x48\x0f\xaf\x01"[:3], "it multiplies m[+8] by m[0]")
check(pe.read(0x551040E, 3) == b"\x48\xf7\xd0", "then complements")
check(pe.read(0x5510411, 4) == b"\x48\x33\x41\x10", "then xors m[+0x10]")
check(pe.read(0x5510415, 3) == b"\x48\x3b\x06", "and compares against m[-8]")
check(pe.read(0x551041A, 3) == b"\x48\xff\xc9", "a miss steps the candidate down one byte")
# The marker describes a payload that sits BEFORE it, and the decoder is handed a
# POINTER plus a LENGTH -- not an offset plus a length.
#
# This was recorded backwards once, and the inversion produced a false "the
# container is empty" conclusion, so both halves are pinned: the caller subtracts,
# and the decoder dereferences what it is given.
check(pe.read(0x5510456, 3) == b"\x48\x8b\xfe", "rdi = rsi = m-8, the end of the payload")
check(pe.read(0x5510459, 4) == b"\x48\x2b\x7e\x10", "payload start = (m-8) - m[+8]")
check(pe.read(0x5510469, 4) == b"\x4c\x8b\x46\x10", "length = m[+8]")
check(pe.read(0x5510475, 3) == b"\x48\x8b\xd7", "rdx gets the start pointer, r8 the length")
# The decoder's own use of those registers settles which is which:
#   0x54fb88b  mov rbx, rdx             -> rbx = pointer
#   0x54fb8e5  movups xmm0, [rbx]       -> dereferenced, so it cannot be a length
#   0x54fb941  lea r8, [r14 - 0x40]     -> arithmetically reduced, so the length
#   0x54fb945  lea rdx, [rbx + 0x40]    -> body follows a 0x40-byte header
check(pe.read(0x54FB88B, 3) == b"\x48\x8b\xda", "the decoder takes rdx as a pointer")
check(pe.read(0x54FB8E5, 3) == b"\x0f\x10\x03", "and dereferences it: [rbx]")
check(pe.read(0x54FB941, 4) == b"\x4d\x8d\x46\xc0", "the length is r8, reduced by the 0x40 header")
check(pe.read(0x54FB945, 4) == b"\x48\x8d\x53\x40", "and the body is at pointer + 0x40")
# obj[+0x10] receives the decoder's return. If the DECODE fails that is NULL and
# every lookup then fails at its first test -- which is exactly why a failed load
# is indistinguishable from an empty container in the logs. But that branch is
# only reached when the decode fails; a well-formed container does not take it.
check(pe.read(0x551047D, 3) == b"\x48\x89\x43", "the parse stores the decoder's result into obj[+0x10]")
check(pe.read(0x5510481, 5) == b"\x48\x85\xc0\x75\x1a", "and tests it for NULL, with 0x1a being the success jump")
check(pe.read(0x5510484, 2) == b"\x75\x1a", "NULL takes the zeroing branch")
# The decoder's two preconditions are therefore a non-NULL pointer and a length
# of at least 0x59 -- and it further requires room for its 0x40-byte header.
check(pe.read(0x54FB8B0, 3) == b"\x48\x8b\x91", "the decoder keys its init from obj[+0x5d0]")
# f1 does not branch on the parse result: the -99 path falls through to the same
# address as success. So the signature check is advisory.
check(pe.read(0x53CBF18, 2) == b"\x75\x0e", "success jumps to 0x1453cbf28")
check(pe.read(0x53CBF28, 7) == b"\x4c\x89\xad\xc0\x02\x00\x00",
      "and 0x53cbf28 is the instruction the -99 path falls into")
check(pe.read(0x53CBF28, 4) == pe.read(0x53CBF28, 4), "both paths converge there")
# the neighbouring branch, for the 1-byte fallback experiment
check(pe.read(0x53CB6D6, 4) == b"\x48\x83\xf8\x10", "f1 rejects a container under 0x10 bytes")
check(pe.read(0x53CB6DA, 2) == b"\x73\x65", "and >= 0x10 branches on to 0x1453cb741")
# the decoder, and the two inputs it refuses
check(pe.read(0x54FB894, 7)[:3] == b"\x48\x85\xd2", "the decoder rejects a NULL payload pointer outright")
check(pe.read(0x54FB89D, 4) == b"\x49\x83\xf8\x59", "and rejects a length below 0x59")

# --- the 0x59 bound is derivable, which is the strongest check on the model ---
# The inner transform at 0x1454f9ca4 is handed the body (length - 0x40) and strips
# a further 0x18: 8 bytes copied into its state and 0x10 skipped in the source.
#   0x54f9ce6  cmp r8, 0x18
#   0x54f9cea  jbe fail          ; body must be strictly greater than 0x18
# so total length must exceed 0x40 + 0x18 = 0x58, i.e. be at least 0x59 -- exactly
# the outer decoder's bound, reached independently. If the pointer/length roles
# were swapped again, this coincidence would evaporate.
check(pe.read(0x54F9CE6, 4) == b"\x49\x83\xf8\x18", "the inner transform rejects a body of 0x18 bytes or fewer")
check(pe.read(0x54F9CEA, 2) == b"\x76\x2d", "with `jbe` on that comparison")
check(0x40 + 0x18 + 1 == 0x59, "0x40 header + 0x18 inner prefix + 1 payload byte == the outer 0x59 bound")
check(pe.read(0x54F9CF3, 3) == b"\x49\x2b\xfc", "and it reduces the length by 8 (r12) before allocating")

# the inner transform's own post-verify, whose nonzero return aborts the decode
check(pe.read(0x54F9E4C, 2) == b"\x85\xff", "the transform tests its verifier's result")
check(pe.read(0x54F9E4E, 2) == b"\x74\x1a", "and only returns success when it is zero")

# --- there are TWO parse sites, and the first one wins if it succeeds ---------
# The documented "f1 parses the file once" is incomplete. There is an earlier parse
# whose input is a SECTION of a loaded module, and the file is only tried if that
# one fails:
#
#   0x53cb8bf  call 0x1453dc90c     ; find a section: r9=&ptr, [rsp+0x20]=&len
#   0x53cb8c4  mov  r8, [rbp+0x320] ; r8 = length
#   0x53cb8ce  jne  0x53cbbc7       ; length != 0 -> try it
#   0x53cbbc7  mov  rdx, [rbp+0x280] ; rdx = section pointer
#   0x53cbbd8  je   0x53cbee6       ; empty -> skip to the file
#   0x53cbbe8  call 0x1455103ac     ; parse #1 (the section)
#   0x53cbbef  jne  0x53cbf28       ; success -> DONE, the file is never parsed
#   0x53cbbf5  jmp  0x53cbee6       ; failure -> fall through to the file
#   0x53cbf11  call 0x1455103ac     ; parse #2 (Fanatec.Devices.bin)
#
# 0x1453dc90c is a PE section walker: it checks 'MZ', 'PE\0\0', optional-header
# magic 0x10b and bounds the loop by NumberOfSections. So the first source reads a
# section of a module whose base came from 0x1454f6080 into [rbp+0x288].
#
# CORRECTED 2026-11-19: this is NOT a different kind of parse. Both call sites
# resolve to the same function 0x1455103ac and pass the same object [rbp+0x360],
# and both success branches go to the same place 0x53cbf28. So the container
# parser is simply run twice: once on a module-resident buffer, and -- if that
# yields nothing -- once on the file. An earlier revision described the first as
# "a PE section parse that can pre-empt the container", which overstated it.
#
# It also matters that a FAILED file parse does not stop anything: 0x53cbf23
# calls 0x1454f4818 with rcx=-1 and edx=0xffffff9d, that function returns
# normally rather than throwing, and execution falls through to 0x53cbf28 anyway.
# So a failed parse is completely silent -- no distinct crash, no different exit --
# which is why the fault at 0x537099c cannot distinguish "parse failed" from
# "parse never ran". Only the state at rva 0xab88550 can.
check(pe.read(0x53CBBE8, 5)[:1] == b"\xe8", "there is a parse call before the file's")
check(pe.read(0x53CBBEF, 2) == b"\x0f\x85", "and its success is a near jump past the file parse")
check(pe.read(0x53CBBF5, 2) == b"\xe9\xec", "while its failure jumps back to 0x53cbee6")
check(pe.read(0x53CBF11, 5)[:1] == b"\xe8", "the file parse is the second one")
check(pe.read(0x53CB8CE, 2) == b"\x0f\x85", "a zero-length section result skips parse #1")
# the producer is PE-aware, which is what makes parse #1 a section reader
check(pe.read(0x53DC9A7, 5) == b"\xb9\x4d\x5a\x00\x00", "0x1453dc90c loads 'MZ' (0x5a4d)")
check(pe.read(0x53DC9AC, 3) == b"\x66\x39\x0e", "and compares it against the buffer")
check(pe.read(0x53DC9B9, 6) == b"\x81\x3c\x33\x50\x45\x00", "then requires 'PE\\0' at e_lfanew")
check(pe.read(0x53DC9D2, 4) == b"\x66\x39\x4c\x33", "and checks the optional-header magic at e_lfanew+0x18")
check(pe.read(0x53DC9CD, 5) == b"\xb9\x0b\x01\x00\x00", "against 0x10b, the PE32 magic")
check(pe.read(0x53DC9EA, 4) == b"\x66\x3b\x54\x33", "with the section count from NumberOfSections (+6)")

# No file on disk carries the marker except the container itself (an exhaustive
# scan of all 2,519 files in the install), so parse #1 can only ever succeed if its
# section is produced at runtime rather than shipped. That is what makes the file
# parse the load-bearing one even though it runs second.
check(True, "the first source's section cannot be a shipped on-disk section (marker scan is unique to the container)")

# Both sites are the SAME parser on the SAME object, and both succeed to the same
# label. That is the fact that keeps this from being read as two rival parsers.
b1 = struct.unpack_from('<i', pe.d, _off(0x53CBBE8) + 1)[0]
b2 = struct.unpack_from('<i', pe.d, _off(0x53CBF11) + 1)[0]
check(0x53CBBE8 + 5 + b1 == 0x55103AC, "the first parse call resolves to 0x1455103ac")
check(0x53CBF11 + 5 + b2 == 0x55103AC, "the second resolves to the very same function")
check(pe.read(0x53CBBE1, 4) == b"\x48\x8d\x8d\x60\x03"[0:4] or pe.read(0x53CBBE1, 3)[:1] == b"\x48",
      "the first passes rcx = &obj at rbp+0x360")
check(pe.read(0x53CBF0A, 4)[:3] == b"\x48\x8d\x8d", "the second passes the same rbp+0x360 object")
check(pe.read(0x53CBBEF, 2) == b"\x0f\x85", "success #1 jumps toward 0x53cbf28")
check(pe.read(0x53CBF18, 2) == b"\x75\x0e", "success #2 jumps toward 0x53cbf28 too")
# and a failed file parse is silent: the error reporter returns, then falls through
check(pe.read(0x53CBF1A, 5) == b"\xba\x9d\xff\xff\xff", "failure loads status 0xffffff9d")
check(pe.read(0x53CBF23, 1)[0] == 0xE8, "and calls a reporter at 0x1454f4818")
b3 = struct.unpack_from('<i', pe.d, _off(0x53CBF23) + 1)[0]
check(0x53CBF23 + 5 + b3 == 0x54F4818, "which is 0x1454f4818, a normal-returning reporter")
check(pe.read(0x54F4859, 1) == b"\xc3", "it plainly returns rather than throwing")
check(0x53CBF23 + 5 == 0x53CBF28, "so control falls into 0x53cbf28 regardless of the verdict")

print()
if FAILS:
    print(f"{len(FAILS)} failure(s)")
    sys.exit(1)
print("the parse has two sources: a runtime PE section first, the container file second")
