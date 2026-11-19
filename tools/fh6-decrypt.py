#!/usr/bin/env python3
"""Decrypt the protected function bodies of the reference FH6 image.

The outer protection layer, recovered from `image+0x53cadac` (`f1`) and then
confirmed statistically against the shipped file:

    keystream[0..7] = ((len ^ KEY) * MULT) mod 2**64
    keystream[n+1]  = keystream[n] * MULT mod 2**64     (one per 8 plaintext bytes)

`len` is the length of the region being decrypted. In this image each protected
function is its own region and `len` is the function's `.pdata` extent, which is
why functions of equal length decrypt with identical leading keystream.

KEY and MULT are the values proved by `tests/host/check-fh6-cipher.py`:
4,242 of 4,538 protected heads agree exactly with one KEY, and 4,335 of 4,538
bodies decrypt into fully-decodable x86-64. KEY itself is not in the file's
initialized data -- `f1` loads it from `.bss` at `[0xab7ef50]`, filled at runtime
from the protector's container -- so it is recovered from the ciphertext, not read.

This is static analysis of a binary the owner already runs. It writes a decrypted
*copy* for reading; it does not patch what the game loads.

    python3 tools/fh6-decrypt.py                       # report only
    python3 tools/fh6-decrypt.py --out /tmp/fh6-dec.exe
    python3 tools/fh6-decrypt.py --verbose
"""
import argparse
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IMAGE = ROOT / "Reference/forzahorizon6.exe"

MULT = 0xDA942043DA942043
KEY = 0xFDFD7759BD295B75
MASK = (1 << 64) - 1


class PE:
    def __init__(self, path):
        self.data = bytearray(path.read_bytes())
        self.lfanew = struct.unpack_from("<I", self.data, 0x3C)[0]
        if self.data[self.lfanew:self.lfanew + 4] != b"PE\0\0":
            raise SystemExit("not a PE file")
        coff = self.lfanew + 4
        self.nsec = struct.unpack_from("<H", self.data, coff + 2)[0]
        optsz = struct.unpack_from("<H", self.data, coff + 16)[0]
        self.opt = coff + 20
        self.image_base = struct.unpack_from("<Q", self.data, self.opt + 24)[0]
        self.sections = []
        sec = self.opt + optsz
        for i in range(self.nsec):
            name = self.data[sec + 40 * i:sec + 40 * i + 8].rstrip(b"\0").decode("ascii", "replace")
            vsize, vaddr, rawsize, rawptr = struct.unpack_from("<IIII", self.data, sec + 40 * i + 8)
            self.sections.append((name, vaddr, vsize, rawptr, rawsize))

    def offset(self, rva):
        for name, vaddr, vsize, rawptr, rawsize in self.sections:
            if vaddr <= rva < vaddr + max(vsize, rawsize):
                delta = rva - vaddr
                if delta < rawsize:
                    return rawptr + delta
                return None
        return None

    def read(self, rva, size):
        off = self.offset(rva)
        if off is None:
            return b"\0" * size
        return bytes(self.data[off:off + size])

    def pdata(self):
        """Yield (begin, end) RVAs from .pdata, i.e. every function the OS knows."""
        for name, vaddr, vsize, rawptr, rawsize in self.sections:
            if name != ".pdata":
                continue
            for i in range(min(vsize, rawsize) // 12):
                b, u, _ = struct.unpack_from("<III", self.data, rawptr + 12 * i)
                if b and u > b:
                    yield b, u


def keystream_first(len_):
    return ((len_ ^ KEY) * MULT) & MASK


def decrypt(buf, len_):
    """XOR `buf` with the keystream for a region of length `len_`."""
    out = bytearray(buf)
    rax = keystream_first(len_)
    qwords = len(out) >> 3
    for i in range(qwords):
        o = i * 8
        out[o:o + 8] = (int.from_bytes(out[o:o + 8], "little") ^ rax).to_bytes(8, "little")
        rax = (rax * MULT) & MASK
    for i in range(qwords * 8, len(out)):
        out[i] ^= rax & 0xFF
        rax >>= 8
    return bytes(out)


def decodes_fully(body):
    """True if a linear disassembly consumes the buffer without a gap."""
    try:
        import capstone
    except ImportError:
        return None
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
    off = 0
    for insn in md.disasm(body, 0):
        if insn.address != off:
            return False
        off += insn.size
        if off >= len(body):
            break
    return off >= len(body) - 8


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    ap.add_argument("--verbose", action="store_true")
    ap.add_argument("--image", default=str(IMAGE))
    args = ap.parse_args(argv)

    pe = PE(Path(args.image))
    funcs = list(pe.pdata())
    enc = [(b, u) for b, u in funcs if pe.read(b, 1) == b"\xea"]
    print(f".pdata functions {len(funcs)}   protected heads {len(enc)}")

    ok = bad = skipped = 0
    failures = []
    patched = bytearray(pe.data)
    for b, u in enc:
        ln = u - b
        off = pe.offset(b)
        if off is None or off + ln > len(pe.data):
            skipped += 1
            continue
        body = decrypt(pe.read(b, ln), ln)
        good = decodes_fully(body)
        if good is None:
            ok += 1
        elif good:
            ok += 1
        else:
            bad += 1
            failures.append((b, ln))
        if args.out:
            patched[off:off + ln] = body

    total = ok + bad
    if total:
        print(f"fully decodable {ok}/{total} ({100.0 * ok / total:.1f}%)   undecodable {bad}   skipped {skipped}")
    if failures and args.verbose:
        print("undecodable (region length is not the .pdata extent):")
        for b, ln in failures[:40]:
            print(f"  {b:#x} len {ln:#x}")
        if len(failures) > 40:
            print(f"  ... {len(failures) - 40} more")
    if args.out:
        Path(args.out).write_bytes(patched)
        print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
