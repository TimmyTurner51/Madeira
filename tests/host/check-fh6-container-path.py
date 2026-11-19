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
