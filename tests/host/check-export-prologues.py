#!/usr/bin/env python3
"""Pin the export-prologue question, which has been re-litigated three times.

Forza hashes the first bytes of exported functions in the DLLs it loads, so a wine
export thunk that is a bare `ff 25` (jmp *__imp_x) instead of x86_64's hotpatch
prologue (48 8d a4 24 00 00 00 00) looks like a hook. DroidDeck's own Wine carries
wine/spec32-arm64x-import-thunk.patch for exactly this, so it keeps coming back as a
suspect. Three measurements settle it, and this test keeps them settled:

  1. Madeira's winebuild already contains fixup_arm64x_import_thunks, and the shipped
     x86_64 kernel32/user32 export tables contain ZERO bare `ff 25` thunks. The patch
     target (ARM64X, machine 0xAA64) is not even the shape of the modules the game
     loads here (machine 0x8664).
  2. imagehlp.dll does have 69 bare thunks of 107 exports -- but the game imports only
     MapAndLoad and UnMapAndLoad, and both have genuine `48 8b c4` bodies. Measured
     below rather than remembered.
  3. opengl32.dll ships 19 bare thunks. That is a LATENT risk for a title that opens
     GL through Wine, not a Forza finding; recorded so nobody rediscovers it as one.

Run: python3 tests/host/check-export-prologues.py
"""
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / "app/Madeira"
HOTPATCH = bytes.fromhex("488da42400000000")
FAILS = []


def check(ok, msg):
    print(("ok   " if ok else "FAIL ") + msg)
    if not ok:
        FAILS.append(msg)


class PE:
    def __init__(self, path):
        self.d = path.read_bytes()
        if self.d[:2] != b"MZ":
            raise ValueError(f"{path} is not a PE")
        self.nt = struct.unpack_from("<I", self.d, 0x3C)[0]
        if self.d[self.nt:self.nt + 4] != b"PE\0\0":
            raise ValueError(f"{path} has no PE signature")
        self.machine, nsec = struct.unpack_from("<HH", self.d, self.nt + 4)
        optsz = struct.unpack_from("<H", self.d, self.nt + 20)[0]
        opt = self.nt + 24
        self.secs = []
        for i in range(nsec):
            o = opt + optsz + i * 40
            vs, va, rs, rp = struct.unpack_from("<IIII", self.d, o + 8)
            self.secs.append((va, max(vs, rs), rp))
        self.exp_rva = struct.unpack_from("<I", self.d, opt + 112)[0]

    def off(self, rva):
        for va, span, rp in self.secs:
            if va <= rva < va + span:
                return rp + (rva - va)
        return None

    def exports(self):
        """name -> first 16 bytes of the exported body."""
        o = self.off(self.exp_rva)
        nfunc, nname = struct.unpack_from("<II", self.d, o + 20)
        fr, nr, orr = struct.unpack_from("<III", self.d, o + 28)
        fo, no, oo = self.off(fr), self.off(nr), self.off(orr)
        out = {}
        for i in range(nname):
            name_rva = struct.unpack_from("<I", self.d, no + 4 * i)[0]
            q = self.off(name_rva)
            if q is None:
                continue
            name = self.d[q:self.d.index(b"\0", q)].decode("latin1", "replace")
            ordinal = struct.unpack_from("<H", self.d, oo + 2 * i)[0]
            func = struct.unpack_from("<I", self.d, fo + 4 * ordinal)[0]
            body = self.off(func)
            out[name] = self.d[body:body + 16] if body is not None else b""
        return out

    def census(self):
        hot = bare = 0
        for body in self.exports().values():
            if not body:
                continue
            if body[:8] == HOTPATCH:
                hot += 1
            elif body[:2] == b"\xff\x25":
                bare += 1
        return hot, bare


def classify(body):
    if body[:8] == HOTPATCH:
        return "hotpatch"
    if body[:2] == b"\xff\x25":
        return "bare"
    if body[:3] == b"\x48\x8b\xc4":   # mov rax,rsp -- a real function body
        return "body"
    return "other"


def main():
    k32 = APP / "arm64ec-windows/kernel32.dll"
    u32 = APP / "arm64ec-windows/user32.dll"
    ihlp = APP / "arm64ec-windows/imagehlp.dll"
    for p in (k32, u32, ihlp):
        if not p.exists():
            print(f"SKIP {p} is absent (unbuilt tree)")
            return 0

    # 1. the modules the game actually runs under have no bare thunks at all
    for p in (k32, u32):
        pe = PE(p)
        check(pe.machine == 0x8664, f"{p.name} is x86-64 ({pe.machine:#06x}), not ARM64X")
        hot, bare = pe.census()
        check(bare == 0, f"{p.name}: 0 bare ff25 export thunks (hotpatch={hot})")

    # 2. imagehlp's bare thunks are real, but the two imported exports are not thunks
    pe = PE(ihlp)
    hot, bare = pe.census()
    check(bare == 69, f"imagehlp: 69 bare thunks, unchanged ({bare})")
    ex = pe.exports()
    for name in ("MapAndLoad", "UnMapAndLoad"):
        check(name in ex, f"imagehlp exports {name}")
        kind = classify(ex.get(name, b""))
        check(kind == "body", f"imagehlp!{name} is a genuine body, not a thunk ({kind})")

    # 3. the latent one, pinned so it is not mistaken for a Forza finding
    gl = APP / "x86_64-opengl/opengl32.dll"
    if gl.exists():
        hg, bg = PE(gl).census()
        check(bg == 19, f"opengl32 keeps its 19 bare thunks (latent, not a Forza finding)")
    else:
        print("skip opengl32 (absent)")

    # 4. the source fix is present, so a rebuild cannot silently drop it
    spec32 = ROOT / "wine/tools/winebuild/spec32.c"
    if spec32.exists():
        src = spec32.read_text(errors="replace")
        check("fixup_arm64x_import_thunks" in src,
              "winebuild still contains fixup_arm64x_import_thunks")
        check("0x48,0x8d,0xa4,0x24,0x00,0x00,0x00,0x00" in src,
              "and it still emits the x86_64 hotpatch prologue")

    print()
    if FAILS:
        print(f"{len(FAILS)} failure(s)")
        return 1
    print("export prologues: the thunk thread is closed by measurement, not memory")
    return 0


if __name__ == "__main__":
    sys.exit(main())
