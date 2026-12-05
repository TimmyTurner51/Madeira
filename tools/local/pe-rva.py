#!/usr/bin/env python3
"""Resolve a guest `<dll>+0xRVA` to the function that contains it.

    tools/local/pe-rva.py <dll> <rva> [rva ...]
    tools/local/pe-rva.py --from-log <log> [--dll-dir DIR] [--top N]

Why this exists. The [xp-api-top] sampler reports the hottest guest
instruction pointers as `<module>+0x<rva>` at tens of thousands of calls per
second, and that is the only place the runtime says *which code* is running.
Turning those into function names by hand is guesswork: an RVA is not an export
index, most Windows DLLs are huge, and the interesting functions are usually
private ones that sit between two exports. This joins the two facts the image
already carries:

  * the export table, for a name (nearest export at or below the RVA, and the
    RVA of the next one, so a large gap is visible rather than implied), and
  * the .pdata unwind table, which is the authoritative function-start list --
    every non-leaf function has an entry, so the containing function's start is
    exact rather than guessed from padding or alignment.

A symbol with a large gap to the next export is almost always a private helper;
reporting the gap stops `ntdll.dll+0x7332c` from being read as "somewhere inside
RtlAllocateHeap" when it is 0x9000 bytes past it.

The arm64ec images are mixed: their ARM64EC half is native and their x86-64 half
is FEX-translated, but both halves share one PE layout, so an RVA resolves the
same way for either. Reading the log's own module sizes (see below) is what made
the comctl32 architecture mistake visible, so `--from-log` also reports a
`SizeOfImage` for each module it is asked about.
"""

import argparse
import os
import re
import struct
import sys


class PE:
    def __init__(self, path):
        self.path = path
        self.data = open(path, "rb").read()
        d = self.data
        if d[:2] != b"MZ":
            raise ValueError(f"{path}: not a PE")
        e = struct.unpack_from("<I", d, 0x3C)[0]
        if d[e:e + 4] != b"PE\0\0":
            raise ValueError(f"{path}: bad PE signature")
        self.machine = struct.unpack_from("<H", d, e + 4)[0]
        nsec = struct.unpack_from("<H", d, e + 6)[0]
        optsz = struct.unpack_from("<H", d, e + 20)[0]
        opt = e + 24
        self.size_of_image = struct.unpack_from("<I", d, opt + 56)[0]
        self.size_of_headers = struct.unpack_from("<I", d, opt + 60)[0]
        self.image_base = struct.unpack_from("<Q", d, opt + 24)[0]
        magic = struct.unpack_from("<H", d, opt)[0]
        dd = opt + (112 if magic == 0x20B else 96)
        self.export_rva = struct.unpack_from("<I", d, dd)[0]
        self.exception_rva = struct.unpack_from("<I", d, dd + 24)[0]
        self.exception_size = struct.unpack_from("<I", d, dd + 28)[0]

        self.sections = []
        o = opt + optsz
        for _ in range(nsec):
            name = d[o:o + 8].rstrip(b"\0").decode("latin1")
            vsize, va, rawsize, rawptr = struct.unpack_from("<IIII", d, o + 8)
            self.sections.append((name, va, vsize, rawptr, rawsize))
            o += 40

        self.exports = self._exports()
        self.starts = self._pdata()

    def rva_to_off(self, rva):
        for _, va, vsize, rawptr, rawsize in self.sections:
            if va <= rva < va + max(vsize, rawsize):
                return rawptr + (rva - va)
        return None

    def _exports(self):
        """[(rva, name)] sorted by rva, including ordinals with no name."""
        if not self.export_rva:
            return []
        off = self.rva_to_off(self.export_rva)
        if off is None:
            return []
        d = self.data
        base = struct.unpack_from("<I", d, off + 16)[0]
        nfun = struct.unpack_from("<I", d, off + 20)[0]
        nname = struct.unpack_from("<I", d, off + 24)[0]
        funs = struct.unpack_from("<I", d, off + 28)[0]
        names = struct.unpack_from("<I", d, off + 32)[0]
        ords = struct.unpack_from("<I", d, off + 36)[0]

        by_index = {}
        no = self.rva_to_off(names)
        oo = self.rva_to_off(ords)
        for i in range(nname):
            nrva = struct.unpack_from("<I", d, no + 4 * i)[0]
            idx = struct.unpack_from("<H", d, oo + 2 * i)[0]
            if idx >= nfun:
                continue
            fo = self.rva_to_off(funs)
            rva = struct.unpack_from("<I", d, fo + 4 * idx)[0]
            so = self.rva_to_off(nrva)
            if so is None:
                continue
            end = d.index(b"\0", so)
            by_index[idx] = (rva, d[so:end].decode("latin1"))

        out = []
        fo = self.rva_to_off(funs)
        for idx in range(nfun):
            rva = struct.unpack_from("<I", d, fo + 4 * idx)[0]
            if not rva:
                continue
            if idx in by_index:
                out.append(by_index[idx])
            else:
                # Ordinal-only export (comctl32's TaskDialog was one of these:
                # present in the table, no name, a stub body).
                out.append((rva, f"#{base + idx}"))
        out.sort()
        return out

    def _pdata(self):
        """Function start RVAs from .pdata (x64/arm64 runtime function entries)."""
        if not self.exception_rva or not self.exception_size:
            return []
        off = self.rva_to_off(self.exception_rva)
        if off is None:
            return []
        d = self.data
        starts = set()
        # RUNTIME_FUNCTION is 12 bytes on both x64 and arm64.
        for i in range(self.exception_size // 12):
            begin = struct.unpack_from("<I", d, off + 12 * i)[0]
            if 0 < begin < self.size_of_image:
                starts.add(begin)
        return sorted(starts)

    def locate(self, rva):
        """(function_start, export_name, export_rva, gap_to_next_export)."""
        if rva >= self.size_of_image:
            return None, None, None, None

        start = None
        if self.starts:
            lo, hi = 0, len(self.starts) - 1
            while lo <= hi:
                mid = (lo + hi) // 2
                if self.starts[mid] <= rva:
                    start = self.starts[mid]
                    lo = mid + 1
                else:
                    hi = mid - 1

        name = exp_rva = nxt = None
        if self.exports:
            lo, hi = 0, len(self.exports) - 1
            idx = -1
            while lo <= hi:
                mid = (lo + hi) // 2
                if self.exports[mid][0] <= rva:
                    idx = mid
                    lo = mid + 1
                else:
                    hi = mid - 1
            if idx >= 0:
                exp_rva, name = self.exports[idx]
                if idx + 1 < len(self.exports):
                    nxt = self.exports[idx + 1][0]
        return start, name, exp_rva, nxt


def fmt(pe, rva, verbose=True):
    start, name, exp_rva, nxt = pe.locate(rva)
    section = None
    for sname, va, vsize, _rawptr, _rawsize in pe.sections:
        if va <= rva < va + vsize:
            section = sname
            break
    if section is None:
        return f"0x{rva:x}: not in any section (SizeOfImage 0x{pe.size_of_image:x})"
    parts = [f"0x{rva:x}", section]
    if name:
        delta = rva - exp_rva
        parts.append(f"{name}+0x{delta:x}" if delta else name)
    if start is not None:
        parts.append(f"func@0x{start:x}")
        if rva != start:
            parts.append(f"({rva - start} into func)")
    if not name and start is None:
        # This is the common case for a hot RIP on an ARM64EC image, and it is
        # NOT a parse failure: .pdata covers only the native ARM64EC half, so
        # FEX-translated x86-64 code has no unwind entry, and code below the
        # first exported function has no export either. Say so, instead of
        # implying the address is outside the image.
        parts.append("(no export/.pdata entry: x86-64 half, FEX-translated)")
    if verbose and nxt is not None and name:
        gap = nxt - exp_rva
        if gap and rva - exp_rva > gap * 2:
            parts.append(f"[NOTE {rva - exp_rva:#x} past {name}, next export at +{gap:#x}]")
    return "  ".join(parts)


LOG_RE = re.compile(r"([A-Za-z0-9_.-]+\.(?:dll|exe|sys))\+0x([0-9a-fA-F]+)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dll", nargs="?")
    ap.add_argument("rvas", nargs="*")
    ap.add_argument("--from-log", metavar="LOG")
    ap.add_argument("--dll-dir",
                    default="app/build/Debug-iphoneos/Madeira.app/arm64ec-windows")
    ap.add_argument("--top", type=int, default=16)
    a = ap.parse_args()

    if a.from_log:
        seen = {}
        counts = {}
        order = []
        with open(a.from_log, "rb") as f:
            for line in f:
                if b"xp-api-top" not in line:
                    continue
                for m in LOG_RE.finditer(line.decode("latin1")):
                    mod, rva = m.group(1).lower(), int(m.group(2), 16)
                    n = re.search(r"([A-Za-z0-9_.-]+\.(?:dll|exe))\+0x%x=(\d+)/s" % rva,
                                  line.decode("latin1"))
                    rate = int(n.group(2)) if n else 0
                    key = (mod, rva)
                    if key not in counts:
                        order.append(key)
                    counts[key] = max(counts.get(key, 0), rate)
        order.sort(key=lambda k: -counts[k])
        cache = {}
        for mod, rva in order[:a.top]:
            path = os.path.join(a.dll_dir, mod)
            if not os.path.exists(path):
                print(f"{counts[(mod, rva)]:>10}/s  {mod}+0x{rva:x}  (no local copy of {mod})")
                continue
            pe = cache.setdefault(mod, PE(path))
            print(f"{counts[(mod, rva)]:>10}/s  {mod}+0x{rva:x}  SizeOfImage=0x{pe.size_of_image:x}")
            print(f"            {fmt(pe, rva)}")
        return 0

    if not a.dll or not a.rvas:
        ap.error("give <dll> <rva>... or --from-log")
    pe = PE(a.dll)
    print(f"{a.dll}  SizeOfImage=0x{pe.size_of_image:x}  exports={len(pe.exports)}  "
          f"functions={len(pe.starts)}")
    for s in a.rvas:
        print("  " + fmt(pe, int(s, 0)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
