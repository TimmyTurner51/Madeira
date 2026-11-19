#!/usr/bin/env python3
"""Find every export-name hash the reference FH6 protector probes for.

Established from the disassembly of image+0x53e2a50:

    r13d = 0x811c9dc5                     FNV-1a basis
    per byte: c = tolower(c); h = (h ^ c) * 0x1000193   (64-bit accumulate)
    rsi = hash of an export name; compared against r14
    on match: hash the module name (after the '.') and store the module base
    returns  (eax == 2) ? 1 : 0           -> 1 if the export exists

The caller at image+0x53caedb then does:

    cmp byte [flag], 0
    jne skip                              ; found -> skip the hook/detour block

With r14 = 0x0b2dc38a8e4baecd the hash resolves to `wine_get_unix_file_name`,
a Wine-only kernel32 export. So the protector positively detects Wine.

Scanning for the same hash shape finds the rest of the probe set, which matters
because a probe for an export that Wine-on-Linux has but this Wine build lacks
would be a genuine platform gap -- unlike the Wine probe itself, which returns
"found" on both Madeira and the working DroidDeck reference.
"""
import glob
import re
import struct
import sys
from pathlib import Path

import capstone

ROOT = Path(__file__).resolve().parents[1]
IMAGE = ROOT / "Reference/forzahorizon6.exe"
MASK = (1 << 64) - 1


def H(name):
    v = 0x811c9dc5
    for c in name.lower().encode():
        v = ((v ^ c) * 0x1000193) & MASK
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


def gather_names(pe):
    names = set()
    for f in glob.glob(str(ROOT / "wine/dlls/*/*.spec")):
        for line in open(f, errors="ignore"):
            line = line.split("#")[0]
            if "(" not in line:
                continue
            toks = line.split("(")[0].replace("@", " ").split()
            if toks and re.fullmatch(r"[A-Za-z_][\w@?$.\-]*", toks[-1]):
                names.add(toks[-1])

    def off(rva):
        for n, va, vs, rp, rs in pe.secs:
            if va <= rva < va + max(vs, rs):
                d = rva - va
                return rp + d if d < rs else None
        return None

    def rd(rva, n):
        o = off(rva)
        return b"\0" * n if o is None else pe.d[o:o + n]

    def cs(rva):
        out = bytearray()
        for i in range(512):
            b = rd(rva + i, 1)
            if b in (b"", b"\0"):
                break
            out += b
        return out.decode("ascii", "replace")

    imp = pe.dirs[1][0]
    k = 0
    while True:
        ilt, ts, fwd, nr, iat = struct.unpack("<IIIII", rd(imp + 20 * k, 20))
        if not (ilt or iat or nr):
            break
        w = ilt or iat
        j = 0
        while True:
            e = struct.unpack("<Q", rd(w + 8 * j, 8))[0]
            if e == 0:
                break
            if not (e >> 63):
                names.add(cs((e & 0x7FFFFFFF) + 2))
            j += 1
        k += 1
    return names


def main():
    pe = PE(IMAGE)
    names = gather_names(pe)
    table = {H(n): n for n in names}
    print(f"hashes known: {len(table)} (from Wine specs + the game's own import names)")

    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
    md.detail = False
    # The encrypted islands make capstone stop at the first undecodable byte;
    # skipdata keeps the linear sweep going across them.
    md.skipdata = True

    hits = {}
    for name, va, vs, rp, rs in pe.secs:
        if name not in (".text", ".rdata", "_RDATA", ".data", ".detourc"):
            continue
        code = pe.d[rp:rp + min(vs, rs)]
        found = 0
        for insn in md.disasm(code, pe.base + va):
            if insn.mnemonic != "movabs":
                continue
            m = re.search(r"0x([0-9a-f]+)$", insn.op_str)
            if not m:
                continue
            v = int(m.group(1), 16)
            if v in table:
                hits.setdefault(table[v], set()).add((name, insn.address - pe.base))
                found += 1
        print(f"  scanned {name:8s} {len(code)/1e6:.1f} MB")

    print(f"\nexport-name hash probes found: {len(hits)}")
    for n, where in sorted(hits.items()):
        locs = ", ".join(f"{s}+{a:#x}" for s, a in sorted(where))
        print(f"  {n:44s} {locs}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
