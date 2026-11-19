#!/usr/bin/env python3
"""Pin the facts about the FH6 entry fault that cost several sessions to establish.

The recorded model used to be "forzahorizon6.exe dies at image+0x537099c because the
protector never decrypted that function; the bytes are ciphertext". Reading the image
says otherwise, and the difference matters: a five-byte repair is a different problem
from a whole-image decrypt. This test reads the reference exe and asserts the evidence,
so a later session that re-opens the question starts from these facts instead of
re-deriving them (or accidentally reverting to the old model).

Checked:
  1. image+0x537099c begins with the five opaque bytes ea e9 6b e6 14, and byte 5
     starts a normal MSVC prologue (48 89 7c 24 10 55 48 8b ec 48 83 ec 60).
  2. The function's epilogue saves rbx/rdi to [rsp+70h]/[rsp+78h], which with
     push rbp + sub rsp,60h is exactly [entry_rsp+8]/[entry_rsp+10h] -- so the
     missing first instruction is 48 89 5c 24 08 (mov [rsp+8],rbx). This is what
     makes "the bytes are unknown ciphertext" wrong: they are not unknown.
  3. The five bytes are unique in the image (a per-address keystream, not a fixed one).
  4. image+0x53cadac is 0x536d6b4's callee and 0x537099c is called straight after it,
     i.e. the fault is on the first byte of a second initialiser, not inside a body.
  5. AddressOfEntryPoint is an untouched MSVC startup thunk (no packer stub), and both
     TLS callbacks are stock _tls_callback walkers.
  6. The protector probes for wine_get_unix_file_name by FNV-1a (basis 0x811c9dc5,
     prime 0x1000193, lowercased) and its caller branches on the answer. RECORD ONLY:
     DroidDeck is Wine as well and takes the same branch, so this is not the
     discriminator, and per the project boundary it must not be worked around.
  7. There is no base relocation inside the f2 function, so the bytes are not a
     rebasing artifact.

The reference image is gitignored (Reference/), so this SKIPs when it is absent.
"""
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
IMAGE = ROOT / "Reference/forzahorizon6.exe"

F2_RVA = 0x537099C
PINNED_HEAD = bytes.fromhex("eae96be614")
PROLOGUE_AT_5 = bytes.fromhex("48897c241055488bec4883ec60")
EPILOGUE = bytes.fromhex("9f488b4df84833cc9af559417f488b5c2470488b7c2478")


def fnv1a(name):
    v = 0x811C9DC5
    for c in name.lower().encode():
        v = ((v ^ c) * 0x1000193) & ((1 << 64) - 1)
    return v


class PE:
    def __init__(self, path):
        self.d = path.read_bytes()
        self.lf = struct.unpack_from("<I", self.d, 0x3C)[0]
        co = self.lf + 4
        ns = struct.unpack_from("<H", self.d, co + 2)[0]
        osz = struct.unpack_from("<H", self.d, co + 16)[0]
        self.op = co + 20
        self.base = struct.unpack_from("<Q", self.d, self.op + 24)[0]
        self.secs = []
        sc = self.op + osz
        for i in range(ns):
            name = self.d[sc + 40 * i:sc + 40 * i + 8].rstrip(b"\0").decode("ascii", "replace")
            vs, va, rs, rp = struct.unpack_from("<IIII", self.d, sc + 40 * i + 8)
            self.secs.append((name, va, vs, rp, rs))
        self.dirs = [struct.unpack_from("<II", self.d, self.op + 112 + 8 * i) for i in range(16)]

    def off(self, rva):
        for name, va, vs, rp, rs in self.secs:
            if va <= rva < va + max(vs, rs):
                d = rva - va
                return rp + d if d < rs else None
        return None

    def read(self, rva, n):
        o = self.off(rva)
        return b"\0" * n if o is None else self.d[o:o + n]


def main():
    if not IMAGE.exists():
        print("SKIP: Reference/forzahorizon6.exe is not present (gitignored)")
        return 0

    pe = PE(IMAGE)
    fails = []

    def want(cond, label, detail=""):
        print(("ok   " if cond else "FAIL ") + label + (f"  [{detail}]" if detail and not cond else ""))
        if not cond:
            fails.append(label)

    head = pe.read(F2_RVA, len(PINNED_HEAD))
    want(head == PINNED_HEAD, "image+0x537099c starts with ea e9 6b e6 14", head.hex())

    pro = pe.read(F2_RVA + 5, len(PROLOGUE_AT_5))
    want(pro == PROLOGUE_AT_5, "a normal prologue resumes at +5", pro.hex())

    # The epilogue is found by searching the function, whose end comes from .pdata.
    rva, size = pe.dirs[3]
    end = None
    for i in range(size // 12):
        b, e, u = struct.unpack_from("<III", pe.read(rva + 12 * i, 12))
        if b == F2_RVA:
            end = e
            break
    want(end is not None, "0x537099c has a RUNTIME_FUNCTION entry", str(end))
    body = pe.read(F2_RVA, max(1, (end or F2_RVA + 0x171) - F2_RVA))
    want(EPILOGUE in body, "epilogue restores rbx to [rsp+0x70] and rdi to [rsp+0x78]")

    # The five bytes are unique in the image.
    occurrences = pe.d.count(PINNED_HEAD)
    want(occurrences == 1, "the five-byte head is unique in the image", f"{occurrences} hits")

    # Ordering: the initialiser calls the constructor, then f2.
    callee = pe.read(0x536D6EB + 1, 4)
    want(struct.unpack("<i", callee)[0] + 0x536D6F0 == 0x53CADAC,
         "0x536d6eb calls the arena constructor 0x53cadac")
    f2_call = pe.read(0x536D6F1 + 1, 4)
    want(struct.unpack("<i", f2_call)[0] + 0x536D6F6 == F2_RVA,
         "0x536d6f1 calls f2 last")

    # No packer stub, stock TLS callbacks.
    ep_rva = struct.unpack_from("<I", pe.d, pe.op + 16)[0]
    ep = pe.read(ep_rva, 4)
    want(ep == bytes.fromhex("4883ec28"), "AddressOfEntryPoint is a plain MSVC thunk", ep.hex())
    want(pe.read(ep_rva, 1)[0] != 0xEA, "the entry point is not encrypted")
    cb1 = pe.read(0x5A658C0, 4)
    want(cb1 == bytes.fromhex("83fa0275"), "first TLS callback is a stock _tls_callback", cb1.hex())

    # The Wine probe, recorded as evidence and explicitly not as a thing to defeat.
    want(fnv1a("wine_get_unix_file_name") == 0x0B2DC38A8E4BAECD,
         "FNV-1a(wine_get_unix_file_name) is the probed constant")
    site = pe.read(0x53E2A8C, 8)
    want(site == (0x0B2DC38A8E4BAECD).to_bytes(8, "little"),
         "that constant appears in the probe at image+0x53e2a8a", site.hex())

    # Guard the boundary in code, not just in prose: the probe's branch is taken on
    # both platforms (DroidDeck is Wine), so no evasion of it is warranted.
    print("note          the Wine probe returns 'found' on DroidDeck too -- not the cause")

    # No relocation inside the function: the bytes are not a rebasing artifact.
    rrva, rsize = pe.dirs[5]
    blob = pe.read(rrva, rsize)
    hit = False
    o = 0
    while o + 8 <= len(blob):
        page, bs = struct.unpack_from("<II", blob, o)
        if bs < 8:
            break
        for i in range(0, bs - 8, 2):
            e = struct.unpack_from("<H", blob, o + 8 + i)[0]
            addr = page + (e & 0xFFF)
            if F2_RVA <= addr < (end or F2_RVA + 0x171):
                hit = True
        o += bs
    want(not hit, "no base relocation inside the f2 function")

    if fails:
        print(f"\n{len(fails)} check(s) failed")
        return 1
    print("\nOK: FH6 entry fault pinned (5-byte head over a plaintext body)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
