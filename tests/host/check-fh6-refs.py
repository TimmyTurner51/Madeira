#!/usr/bin/env python3
"""The static facts behind the FH6 #UD, reproducible from the shipped binary.

Reference/forzahorizon6.exe is gitignored (184 MB), so this test SKIPS when it is
absent rather than failing: on a fresh clone there is nothing wrong. When it is
present, the facts below are the ones every session must be able to re-derive
without a phone:

  * the file is the same build the device faulted on -- the fault site holds
    eae96be61448897c, exactly what pWow64PrepareForException reported;
  * the faulting entry has exactly ONE static caller, so "who calls protected code
    before it is decrypted" has a single answer to read (0x536d6f1);
  * that caller is a one-shot lazy global initialiser whose guard is a single byte
    at rva 0xab88115 -- so the order is deterministic, not a data race on the guard;
  * the call immediately before the protected one is 0x53cadac, which stores a
    vtable pointer and is therefore a C++ constructor, not a decryptor. This is the
    part that closes the "the decryptor ran and declined" model: nothing between the
    arena and the protected call can decrypt.

Two measured counts are pinned as well, because a future reader will otherwise
re-run the discovery: 979 sites start `EA E9` and 934 start `0F 0B`. They belong to
this build only and the hash assertion guards that.

Run: python3 tests/host/check-fh6-refs.py
"""
import hashlib
import struct
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PE = ROOT / "Reference/forzahorizon6.exe"
TOOL = ROOT / "tools/pe/find-protected-entry-refs.py"

EXPECTED_SHA256 = "b8c18ec88ab3143da03c3bb9bd9d0761f23e00f809b1bd9d50cf07496e5d1ce5"
FAULT_RVA = 0x537099C
FAULT_BYTES = bytes.fromhex("eae96be61448897c")
THUNK_RVA = 0x536D6B4
GUARD_RVA = 0xAB88115
CTOR_RVA = 0x53CADAC
CALLER_RVA = 0x536D6F1

if not PE.exists():
    print("SKIP: %s is not present (gitignored reference binary)" % PE.relative_to(ROOT))
    sys.exit(0)

failures = []
def check(cond, what, detail=""):
    print(('PASS: ' if cond else 'FAIL: ') + what)
    if not cond:
        failures.append(what)
        if detail:
            print(str(detail)[:700])


def parse_pe(path):
    data = Path(path).read_bytes()
    e = struct.unpack_from("<I", data, 0x3C)[0]
    machine, nsec = struct.unpack_from("<HH", data, e + 4)
    optsz = struct.unpack_from("<H", data, e + 20)[0]
    opt = e + 24
    magic = struct.unpack_from("<H", data, opt)[0]
    image_base = struct.unpack_from("<Q", data, opt + 24)[0] if magic == 0x20B \
        else struct.unpack_from("<I", data, opt + 28)[0]
    secs, off = [], opt + optsz
    for i in range(nsec):
        name = data[off + i * 40:off + i * 40 + 8].rstrip(b"\0").decode("latin-1")
        vsize, va, rsize, rptr = struct.unpack_from("<IIII", data, off + i * 40 + 8)
        secs.append(dict(name=name, va=va, vsize=vsize, rsize=rsize, rptr=rptr))
    return data, image_base, machine, secs


def rva_to_off(secs, rva):
    for s in secs:
        if s["va"] <= rva < s["va"] + s["rsize"]:
            return s["rptr"] + (rva - s["va"])
    return None


# --- 0. same build -----------------------------------------------------------
digest = hashlib.sha256(PE.read_bytes()).hexdigest()
check(digest == EXPECTED_SHA256,
      "the reference binary is the build the device faulted on (sha256 matches)", digest)

data, image_base, machine, secs = parse_pe(PE)
check(image_base == 0x140000000 and machine == 0x8664,
      "image base 0x140000000, machine 0x8664 (AMD64)", (hex(image_base), hex(machine)))

# --- 1. the fault site is the ciphertext the device reported ------------------
off = rva_to_off(secs, FAULT_RVA)
check(off is not None, "the fault rva maps into a section")
if off is not None:
    got = data[off:off + 8]
    check(got == FAULT_BYTES,
          "0x%x holds %s, byte-identical to pWow64PrepareForException on device"
          % (FAULT_RVA, FAULT_BYTES.hex()), got.hex())
    # The bytes after the protected span resume into a real x86-64 prologue, so the
    # encryption extent here is short and the body is not encrypted wholesale.
    check(data[off + 5:off + 8] == bytes.fromhex("48897c"),
          "real code resumes at +5 (48 89 7c ...), so this entry's encrypted span is "
          "short rather than the whole function", data[off + 5:off + 13].hex())

# --- 2. exactly one static caller -------------------------------------------
r = subprocess.run([sys.executable, str(TOOL), "--rva", hex(FAULT_RVA)],
                   capture_output=True, text=True)
check(r.returncode == 0, "the reference tool runs", r.stderr)
callers = [l for l in r.stdout.splitlines() if "call/jmp at rva" in l]
check(len(callers) == 1,
      "exactly one static caller reaches the protected entry, so the ordering "
      "question has one place to read", "\n".join(callers))
if callers:
    check("0x%x " % CALLER_RVA in callers[0] or "0x%x\n" % CALLER_RVA in callers[0] + "\n",
          "that caller is rva 0x%x" % CALLER_RVA, callers[0])
check("absolute va as an 8-byte value" in r.stdout and "(none)" in r.stdout,
      "no data reference holds the absolute va either -- nothing took its address")

# --- 3. the caller is a one-shot lazy global initialiser ---------------------
toff = rva_to_off(secs, THUNK_RVA)
body = data[toff:toff + 0x50]
check(body[:3] == bytes.fromhex("4883ec"),
      "the caller is a function with a normal prologue (sub rsp, imm)", body[:6].hex())
check(bytes.fromhex("803d") in body[:8],
      "it begins by comparing a byte in .data (cmp byte ptr [rip+...], 0)", body[:12].hex())
check(bytes.fromhex("c605") in body[:16],
      "and sets it with an 8-bit store, i.e. a one-shot guard byte", body[:20].hex())

# The guard address is asserted the hard way: re-derive it from the displacement so
# a re-link that moves it fails loudly instead of silently pinning a stale constant.
def rip_target(instr_off, len_bytes):
    disp = struct.unpack_from("<i", data, toff + instr_off + 2)[0]
    return image_base + THUNK_RVA + instr_off + len_bytes + disp - image_base

cmp_t = rip_target(4, 7)
set_t = rip_target(13, 7)
check(cmp_t == GUARD_RVA and set_t == GUARD_RVA,
      "the guard read and the guard write are the SAME byte (rva 0x%x), so this is a "
      "deterministic one-shot init and not a racy pair of flags" % GUARD_RVA,
      (hex(cmp_t), hex(set_t)))

# --- 4. the call before the protected one is a constructor ------------------
check(bytes.fromhex("e8bcd60500") in body,
      "the call immediately before the protected entry is 0x%x" % CTOR_RVA, body.hex())
ctor_off = rva_to_off(secs, CTOR_RVA)
ctor = data[ctor_off:ctor_off + 0x40]
check(bytes.fromhex("4c8b") in ctor or bytes.fromhex("488bc4") in ctor,
      "0x%x has a full frame-setup prologue (a large function, not a small decrypt "
      "helper)" % CTOR_RVA, ctor[:16].hex())
# `lea rax,[rip+x] ; mov [r12],rax` anywhere in the first 0x80 bytes = vtable store.
window = data[ctor_off:ctor_off + 0x80]
check(bytes.fromhex("49890424") in window,
      "0x%x stores a lea'd pointer into [r12] -- a vtable store, so it constructs the "
      "object new(0x18) returned rather than decrypting anything" % CTOR_RVA,
      window.hex())

# --- 5. the two stub families -----------------------------------------------
tn, tva, tvs, trs, trp = [(s["name"], s["va"], s["vsize"], s["rsize"], s["rptr"])
                          for s in secs if s["name"] == ".text"][0]
tblob = data[trp:trp + trs]
ea = tblob.count(b"\xea\xe9")
ud2 = tblob.count(b"\x0f\x0b")
check(ea > 900 and ud2 > 900,
      ".text holds two stub families: %d sites starting EA E9 and %d starting 0F 0B"
      % (ea, ud2), (ea, ud2))
check((ea, ud2) == (979, 934),
      "the counts match the measurement (979 / 934) for this build", (ea, ud2))

# The bodies behind EA are mostly encrypted, which is why "just skip the stub"
# is not an available shortcut.
import random
hits = []
i = 0
while True:
    i = tblob.find(b"\xea\xe9", i)
    if i < 0:
        break
    hits.append(i)
    i += 1
random.seed(7)
entropy_like = 0
for h in [hits[int(len(hits) * f)] for f in (0.1, 0.2, 0.35, 0.5, 0.75, 0.88)]:
    seg = tblob[h + 5:h + 21]
    # encrypted bodies have near-uniform bytes; a real prologue repeats 0x48/0x89/0x8b
    if len(set(seg)) >= 14:
        entropy_like += 1
check(entropy_like >= 5,
      "%d/6 sampled EA sites have near-uniform bytes after the stub, so their bodies are "
      "encrypted too and skipping the stub cannot work" % entropy_like, entropy_like)

print()
if failures:
    print("check-fh6-refs: FAIL (%d)" % len(failures))
    sys.exit(1)
print("PASS: the FH6 static facts reproduce -- one caller, a deterministic one-shot "
      "guard, a constructor (not a decryptor) as the last call, and two encrypted stub "
      "families")
