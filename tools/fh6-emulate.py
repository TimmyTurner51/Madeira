#!/usr/bin/env python3
"""Run FH6's own container-crypto code under Unicorn, so nothing is inferred.

Hand-reading the key schedule kept producing plausible-but-wrong permutations (which
register holds which state word; whether the nonce precedes the counter in the Salsa20
input). This harness maps the reference image section by section, hands the real
functions the real bytes, and reads the real outputs -- so every link in the chain is a
measurement instead of a guess.

Emulated entry points (all in-image, self-contained):

  0x140597a470(out32, k32, u32, -)        the derive: an X25519 Montgomery ladder
                                            (clamp, 254-bit ladder, 121666)
  0x14059704e0(dst, src, n, ivbuf, kbuf)  the stream wrapper the decoder calls
  0x1405983840(out32, in16, k32, sigma)   HSalsa20
  0x140597be10(out, len, iv8, k32)        Salsa20 keystream (nonce8 || counter8)

The stack cookie is bypassed by patching 0x145a66440 to a bare `ret`; a call returns
when RIP reaches the sentinel. The derive is validated against the published RFC 7748
test vector before it is trusted, so a harness bug cannot masquerade as a finding.

Run: python3 tools/fh6-emulate.py [container-path]
"""
import struct
import sys
from pathlib import Path

try:
    from unicorn import Uc, UC_ARCH_X86, UC_MODE_64, UC_PROT_ALL
    from unicorn.x86_const import (
        UC_X86_REG_RCX, UC_X86_REG_RDX, UC_X86_REG_R8, UC_X86_REG_R9,
        UC_X86_REG_RSP, UC_X86_REG_RIP, UC_X86_REG_RAX,
    )
except ImportError:
    print("SKIP unicorn is not installed (pip install unicorn)")
    sys.exit(0)

ROOT = Path(__file__).resolve().parents[1]
IMAGE = ROOT / "Reference/forzahorizon6.exe"
BASE = 0x140000000
STACK = 0x200000000
STACK_SZ = 0x400000
SENTINEL = 0x1FFFFFF0
COOKIE_CHECK = 0x145A66440

DERIVE = 0x140597A470
WRAPPER = 0x14059704E0
HSALSA20 = 0x1405983840
KEYSTREAM = 0x140597BE10

DEFAULT_CONTAINER = ("/Volumes/RETROBACKUP/SteamLibrary/steamapps/common/"
                     "ForzaHorizon6/Fanatec.Devices.bin")
RFC_K = bytes.fromhex("77076d0a7318a57d3c16c17251b26645df4c2f87ebc0992ab177fba51db92c2a")
RFC_U = bytes(31) + b"\x09"
RFC_WANT = bytes.fromhex("8520f0098930a754748b7ddcb43ef75a0dbf3a0d26381af4eba4a98eaa9b4e6a")


class Emu:
    def __init__(self):
        raw = IMAGE.read_bytes()
        pe = struct.unpack_from("<I", raw, 0x3C)[0]
        n = struct.unpack_from("<H", raw, pe + 6)[0]
        optsz = struct.unpack_from("<H", raw, pe + 20)[0]
        opt = pe + 24
        self.uc = Uc(UC_ARCH_X86, UC_MODE_64)
        for i in range(n):
            o = opt + optsz + i * 40
            vs, va, rs, rp = struct.unpack_from("<IIII", raw, o + 8)
            sz = (vs + 0xFFF) & ~0xFFF
            if not sz:
                continue
            self.uc.mem_map(BASE + va, sz, UC_PROT_ALL)
            self.uc.mem_write(BASE + va, raw[rp:rp + min(rs, sz)])
        self.uc.mem_map(STACK, STACK_SZ, UC_PROT_ALL)
        # the sentinel must live in mapped memory or the final ret faults
        self.uc.mem_map(SENTINEL & ~0xFFF, 0x1000, UC_PROT_ALL)
        self.uc.mem_write(COOKIE_CHECK, b"\xc3")
        self.scratch = STACK + 0x100000
        self.sp = STACK + STACK_SZ - 0x8000

    def put(self, off, data):
        va = self.scratch + off
        self.uc.mem_write(va, data)
        return va

    def read(self, va, n):
        return bytes(self.uc.mem_read(va, n))

    def call(self, fn, rcx=0, rdx=0, r8=0, r9=0, a5=None, a6=None,
             max_instr=40_000_000):
        uc = self.uc
        uc.mem_write(self.sp, struct.pack("<Q", SENTINEL))
        # Windows x64: at entry, arg5 = [rsp+0x28], arg6 = [rsp+0x30]
        uc.mem_write(self.sp + 0x28, struct.pack("<Q", a5 or 0))
        uc.mem_write(self.sp + 0x30, struct.pack("<Q", a6 or 0))
        for reg, val in ((UC_X86_REG_RCX, rcx), (UC_X86_REG_RDX, rdx),
                         (UC_X86_REG_R8, r8), (UC_X86_REG_R9, r9)):
            uc.reg_write(reg, val)
        uc.reg_write(UC_X86_REG_RSP, self.sp)
        uc.emu_start(fn, SENTINEL, count=max_instr)
        rip = uc.reg_read(UC_X86_REG_RIP)
        if rip != SENTINEL:
            raise RuntimeError(f"stopped at {rip:#x}, not the sentinel")
        return uc.reg_read(UC_X86_REG_RAX)

    def derive(self, key32, u32):
        pout = self.put(0x00000, bytes(32))
        pk = self.put(0x00100, key32)
        pu = self.put(0x00200, u32)
        rc = self.call(DERIVE, pout, pk, pu, 0)
        if rc != 0:
            raise RuntimeError(f"derive returned {rc}")
        return self.read(pout, 32)

    def wrapper(self, src, n, ivbuf, keybuf):
        """0x1459704e0(dst, src, len, ivbuf, keybuf)."""
        pdst = self.put(0x010000, bytes(n))
        psrc = self.put(0x200000, src[:n])
        piv = self.put(0x1F0000, ivbuf)
        pkey = self.put(0x1F1000, keybuf)
        rc = self.call(WRAPPER, pdst, psrc, n, piv, a5=piv, a6=pkey,
                       max_instr=400 * 1000 * 1000)
        return rc, self.read(pdst, n)


def main():
    if not IMAGE.exists():
        print(f"SKIP {IMAGE} is absent")
        return 0
    e = Emu()
    print("image mapped per section")

    # --- 1. validate the harness against a published vector ---------------
    got = e.derive(RFC_K, RFC_U)
    ok = got == RFC_WANT
    print(f"derive 0x14597a470 on the RFC 7748 vector: {'MATCH' if ok else 'MISMATCH'}")
    if not ok:
        print(f"  got  {got.hex()}\n  want {RFC_WANT.hex()}")
        print("  -> the harness or the derive call convention is wrong; stopping")
        return 1
    print("  so the derive IS X25519(scalar, u), and the emulation is sound")

    path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(DEFAULT_CONTAINER)
    if not path.exists():
        print(f"\nSKIP {path} is absent (pass a container path)")
        return 0
    buf = path.read_bytes()
    n = len(buf)
    print(f"\ncontainer {path.name}: {n:,} bytes")

    K = buf[0x00:0x20]
    U = buf[0x20:0x40]
    tail = buf[-8:]
    Ko = e.derive(K, U)
    print(f"  Ko = derive(file[0:0x20], file[0x20:0x40])")
    print(f"     = {Ko.hex()}")

    # init #2 stores Ko at ctx+0x2b0/0x2c0; the decoder then overwrites [0x2b0:0x2b8]
    ivbuf = bytearray(Ko)
    ivbuf[0:8] = tail
    print(f"  iv buffer (tail overwrites Ko[0:8]) = {bytes(ivbuf).hex()}")

    src = buf[0x40 + 0x10:]
    plen = min(len(src), 0x40000)
    rc, out = e.wrapper(src, plen, bytes(ivbuf), Ko)
    print(f"\n  wrapper returned {rc}; output zero fraction "
          f"{out.count(0)/len(out):.4f} "
          f"(ciphertext {src[:plen].count(0)/plen:.4f})")
    print(f"  first 64: {out[:64].hex(' ')}")

    sane = 0
    for i in range(32):
        o = i * 0x18
        off, = struct.unpack_from("<Q", out, o + 8)
        cnt, = struct.unpack_from("<Q", out, o + 0x10)
        if cnt == 0 or (off <= n and cnt <= n - off):
            sane += 1
    print(f"  descriptor sanity: {sane}/32")
    key_oracle = bytes.fromhex("755b29bd5977fdfd")
    print(f"  dir-2 KEY at plaintext+{out.find(key_oracle):#x}"
          if key_oracle in out else "  dir-2 KEY not in the decoded window")
    return 0


if __name__ == "__main__":
    sys.exit(main())
