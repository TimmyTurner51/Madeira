#!/usr/bin/env python3
"""Find what reaches the protected entry point in forzahorizon6.exe.

The device faults at image+0x537099c holding ciphertext. On disk those same bytes
are ciphertext too (verified: file 0x536ff9c = eae96be61448897c), so the file is
shrunk/encrypted in place and the protector decrypts at runtime. Everything AROUND
that region is plaintext, which means the callers are readable -- and a caller is
where "should I decrypt first?" is decided.

This finds every static reference to the virtual address, three ways:
  * rel32 call (E8) / jmp (E9) landing on it,
  * the absolute va as an 8-byte little-endian value (vtables, dispatch tables),
  * RIP-relative lea/mov whose target is it.

Usage: tools/pe/find-protected-entry-refs.py [--pe path] [--rva 0x537099c]
"""
import argparse
import struct
import sys
from pathlib import Path

try:
    from capstone import Cs, CS_ARCH_X86, CS_MODE_64
    from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP
except ImportError:
    sys.exit("capstone is required: python3 -m pip install capstone")

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PE = ROOT / "Reference/forzahorizon6.exe"
DEFAULT_RVA = 0x537099C


def parse_pe(path):
    data = Path(path).read_bytes()
    e_lfanew = struct.unpack_from("<I", data, 0x3C)[0]
    if data[e_lfanew:e_lfanew + 4] != b"PE\0\0":
        raise SystemExit("not a PE: %s" % path)
    machine, nsec = struct.unpack_from("<HH", data, e_lfanew + 4)
    optsz = struct.unpack_from("<H", data, e_lfanew + 20)[0]
    opt = e_lfanew + 24
    magic = struct.unpack_from("<H", data, opt)[0]
    image_base = struct.unpack_from("<Q", data, opt + 24)[0] if magic == 0x20B \
        else struct.unpack_from("<I", data, opt + 28)[0]
    secs = []
    off = opt + optsz
    for i in range(nsec):
        name = data[off + i * 40:off + i * 40 + 8].rstrip(b"\0").decode("latin-1")
        vsize, va, rsize, rptr = struct.unpack_from("<IIII", data, off + i * 40 + 8)
        chars = struct.unpack_from("<I", data, off + i * 40 + 36)[0]
        secs.append(dict(name=name, va=va, vsize=vsize, rsize=rsize, rptr=rptr, chars=chars))
    return data, image_base, machine, secs


def rva_to_off(secs, rva):
    for s in secs:
        if s["va"] <= rva < s["va"] + max(s["vsize"], s["rsize"]):
            delta = rva - s["va"]
            if delta < s["rsize"]:
                return s["rptr"] + delta
    return None


def off_to_rva(secs, foff):
    for s in secs:
        if s["rptr"] <= foff < s["rptr"] + s["rsize"]:
            return s["va"] + (foff - s["rptr"])
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pe", default=str(DEFAULT_PE))
    ap.add_argument("--rva", type=lambda x: int(x, 0), default=DEFAULT_RVA)
    ap.add_argument("--context", type=int, default=48)
    args = ap.parse_args()

    data, image_base, machine, secs = parse_pe(args.pe)
    target_rva = args.rva
    target_va = image_base + target_rva
    print("pe        %s" % args.pe)
    print("machine   0x%04x   image_base 0x%x" % (machine, image_base))
    print("target    rva 0x%x  va 0x%x" % (target_rva, target_va))

    off = rva_to_off(secs, target_rva)
    print("file off  0x%x  bytes %s" % (off, data[off:off + 16].hex()))

    exec_sections = [s for s in secs if s["chars"] & 0x20000000]
    print("sections  %s" % ", ".join(
        "%s(va=0x%x,exec=%d)" % (s["name"], s["va"], bool(s["chars"] & 0x20000000))
        for s in secs))

    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True

    # --- 1. rel32 call/jmp landing on the target ---------------------------
    print("\n== rel32 E8/E9 landing on the target ==")
    found = 0
    for s in exec_sections:
        blob = data[s["rptr"]:s["rptr"] + s["rsize"]]
        for i in range(len(blob) - 4):
            op = blob[i]
            if op not in (0xE8, 0xE9):
                continue
            rel = struct.unpack_from("<i", blob, i + 1)[0]
            src_rva = s["va"] + i
            dst_rva = src_rva + 5 + rel
            if dst_rva == target_rva:
                found += 1
                print("  call/jmp at rva 0x%x (va 0x%x) -> op 0x%02x" % (src_rva, image_base + src_rva, op))
    if not found:
        print("  (none)")

    # --- 2. the absolute va as data ---------------------------------------
    print("\n== absolute va as an 8-byte value ==")
    needle = struct.pack("<Q", target_va)
    found = 0
    start = 0
    while True:
        i = data.find(needle, start)
        if i < 0:
            break
        found += 1
        rva = off_to_rva(secs, i)
        print("  at file 0x%x  rva %s" % (i, ("0x%x" % rva) if rva is not None else "(headers)"))
        start = i + 1
    if not found:
        print("  (none)")

    # --- 3. rip-relative references ---------------------------------------
    print("\n== rip-relative references to the target ==")
    found = 0
    for s in exec_sections:
        blob = data[s["rptr"]:s["rptr"] + s["rsize"]]
        base_va = image_base + s["va"]
        for ins in md.disasm(blob, base_va):
            for op in ins.operands:
                if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                    if ins.address + ins.size + op.mem.disp == target_va:
                        found += 1
                        print("  0x%x: %s %s" % (ins.address, ins.mnemonic, ins.op_str))
                elif op.type == X86_OP_IMM and op.imm == target_va:
                    found += 1
                    print("  0x%x: %s %s  (immediate)" % (ins.address, ins.mnemonic, ins.op_str))
    if not found:
        print("  (none)")

    return 0


if __name__ == "__main__":
    sys.exit(main())
