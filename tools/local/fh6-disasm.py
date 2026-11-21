#!/usr/bin/env python3
"""Disassemble the reference build by RVA.

    tools/local/fh6-disasm.py 0x550f934 [bytes]
    tools/local/fh6-disasm.py --find-disp 0x5b0

RVAs only, on purpose. The compatibility notes quote addresses as `image+0x...`,
and adding the image base by hand produced `0x140550f934` for what is really
`0x14550F934` during this investigation -- an extra digit, a disassembly of
nothing, and a few minutes spent believing `lookup` was not where the map said. The
script refuses a VA outright.

The reference PE is `Reference/forzahorizon6.exe` (the September build the phone
runs, SizeOfImage 0xb3c0000, entry 0x5a66394). `--find-disp` scans `.text` for
instructions whose memory operand uses a given displacement, which is how "who
writes obj[+0x5d0]" was bounded: ~100 hits, nearly all unrelated structs, so the
writer has to come from a call graph instead (56 stores at +0x5b0, 44 at
+0x5d0, nearly all on unrelated structs). That negative is recorded here so the
scan is not re-run expecting a different answer.
"""
import struct, sys
from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from capstone.x86 import X86_OP_MEM, X86_OP_IMM

PATH = "Reference/forzahorizon6.exe"
d = open(PATH, "rb").read()
pe = struct.unpack_from("<I", d, 0x3c)[0]
nsec = struct.unpack_from("<H", d, pe + 6)[0]
optsz = struct.unpack_from("<H", d, pe + 20)[0]
base = struct.unpack_from("<Q", d, pe + 24 + 24)[0]
secs = []
for i in range(nsec):
    o = pe + 24 + optsz + i * 40
    name = d[o:o+8].rstrip(b"\0").decode(errors="replace")
    vsz, va, rsz, rptr = struct.unpack_from("<IIII", d, o + 8)
    secs.append((name, va, max(vsz, rsz), rptr))
assert base == 0x140000000, hex(base)

def va2off(va):
    for name, sva, span, rptr in secs:
        if base + sva <= va < base + sva + span:
            return rptr + (va - (base + sva))
    return None

md = Cs(CS_ARCH_X86, CS_MODE_64)
md.detail = True

def dis(va, n=0x400):
    off = va2off(va)
    blob = d[off:off+n]
    out = []
    for ins in md.disasm(blob, va):
        out.append(ins)
    return out

def rva(off):
    """RVA -> file offset. RVAs are what the compatibility doc quotes
    ("image+0x537099c"), and adding the base by hand is how a past session
    produced 0x140550f934 for what is really 0x14550F934."""
    return va2off(base + off)

def dis_rva(r, n=0x400):
    return dis(base + r, n)

if __name__ == "__main__":
    if sys.argv[1] == "--find-disp":
        # Every instruction in .text whose memory operand uses this displacement,
        # by trying each byte offset as an instruction start. Stores are marked,
        # because the question is normally "who writes this field".
        from capstone.x86 import X86_OP_MEM
        name, sva, span, rptr = [x for x in secs if x[0] == ".text"][0]
        blob = d[rptr:rptr + span]
        disp = int(sys.argv[2], 16)
        lo, hi = disp & 0xff, (disp >> 8) & 0xff
        seen = {}
        i = 0
        pat = bytes([lo, hi, 0, 0])
        while True:
            j = blob.find(pat, i)
            if j < 0: break
            i = j + 1
            for st in range(max(0, j - 11), j):
                for ins in md.disasm(blob[st:j + 4], base + sva + st):
                    if ins.address + ins.size != base + sva + j + 4:
                        break
                    seen[ins.address] = ins
        print("%d instructions touch +0x%x" % (len(seen), disp))
        for a in sorted(seen):
            ins = seen[a]
            if ins.mnemonic.startswith(("jmp", "call")):
                continue
            store = "STORE" if ins.operands and ins.operands[0].type == X86_OP_MEM else ""
            print("%x %-7s %-22s %s %s" % (a, store, ins.bytes.hex(), ins.mnemonic, ins.op_str))
        raise SystemExit(0)
    if sys.argv[1].startswith("0x1"):
        raise SystemExit("pass an RVA (e.g. 0x550f934), not a VA: see rva()")
    lo = int(sys.argv[1], 16); n = int(sys.argv[2], 0) if len(sys.argv) > 2 else 0x400
    for ins in dis_rva(lo, n):
        print("%x  %-24s %s %s" % (ins.address, ins.bytes.hex(), ins.mnemonic, ins.op_str))
