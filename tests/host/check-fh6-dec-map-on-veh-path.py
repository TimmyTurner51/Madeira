#!/usr/bin/env python3
"""The decrypt-map dump must run on the VEH path, which is the path that happens.

Background. `ios_probe_denuvo_map` and its `[dec-map]` dump were written against
`pWow64PrepareForException`, on the theory that the protector stores its decrypt
gadget in ntdll's `.data`. The 2026-11-21 device run showed that pointer is NULL
for this title:

    [ki-path] code=c000001d ... -> direct dispatch (patched=0 wow64=0000000000000000)

so that dump printed nothing, and the map/flag state at the fault was unmeasured
even after the handler registration started working. ml1308 calls the same
read-only, bounded, fault-guarded probe from `call_vectored_handlers`, before and
after each handler, which is the path that does run. It is what produced:

    [dec-map] pre  wine-flag value=01
    [dec-map] obj/root: isnil=01   RIP not registered
    [dec-map] container KEY=0000000000000000 dir4 ... nonzero=0/64

-- i.e. the handler declines because the container published no directories.

This test pins, statically:

  * the probe is defined in the EC copy (signal_arm64ec.c) and declared in the
    file that calls it (exception.c), under __arm64ec__ in both places, because
    the aarch64 ntdll cannot build the Rip/Rsp half of this file;
  * it is called from the per-handler loop in exception.c BOTH before and after
    the handler runs, so "did the handler insert anything" is answerable;
  * it reads the two `.data` cells that only `f1` writes (KEY at +0xab88550 and
    the 0x200-byte dir-4 copy at +0xab88150), so the container question cannot
    be answered from a cell that something else also touches;
  * the calls are gated on STATUS_ILLEGAL_INSTRUCTION, so an unrelated fault does
    not walk the tree.

A future session that deletes the exception.c half "because the dump already
exists elsewhere" would silently restore the unmeasured state this cost a run to
find.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SIGNAL = ROOT / "wine/dlls/ntdll/signal_arm64ec.c"
EXCEPTION = ROOT / "wine/dlls/ntdll/exception.c"

failures = []


def check(cond, msg):
    if not cond:
        failures.append(msg)


for p in (SIGNAL, EXCEPTION):
    if not p.exists():
        print("check-fh6-dec-map-on-veh-path: SKIP (wine submodule not checked out)")
        sys.exit(0)

signal_src = SIGNAL.read_text(errors="replace")
exception_src = EXCEPTION.read_text(errors="replace")

# 1. One definition, in the EC copy.
check("void arm64ec_probe_denuvo_at_veh( const char *stage, ULONG_PTR rip )" in signal_src,
      "signal_arm64ec.c must define arm64ec_probe_denuvo_at_veh: it is the only "
      "place the .data cells can be read with the guest image mapped")

# 2. Declared by the caller, and only for the EC copy (the aarch64 ntdll links
#    without it).
check("extern void arm64ec_probe_denuvo_at_veh(" in exception_src,
      "exception.c must declare the probe it calls")

decl = exception_src.find("extern void arm64ec_probe_denuvo_at_veh(")
if decl >= 0:
    head = exception_src.rfind("__arm64ec__", 0, decl)
    check(head >= 0 and decl - head < 400,
          "the declaration must sit inside __arm64ec__: the definition lives in "
          "signal_arm64ec.c, so the aarch64 ntdll would fail to link")

# 3. Called from the per-handler loop, before and after.
pre = exception_src.find('arm64ec_probe_denuvo_at_veh( "pre"')
post = exception_src.find('arm64ec_probe_denuvo_at_veh( "post"')
call = exception_src.find("ret = func( &except_ptrs );")
check(pre >= 0, 'the handler loop must dump the state the handler is about to see ("pre")')
check(post >= 0, 'the handler loop must dump it again afterwards ("post"), so a '
                 'handler that inserted a record before declining is visible')
if pre >= 0 and call >= 0:
    check(pre < call, '"pre" must run before the handler is called')
if post >= 0 and call >= 0:
    check(post > call, '"post" must run after the handler returns')

# 4. Both dumps are #UD-only, inside the loop, and capped: an unbounded walk over
#    a guest tree on every fault is how a logging probe turns into a hang.
gates = exception_src.count("rec->ExceptionCode == STATUS_ILLEGAL_INSTRUCTION")
check(gates >= 2,
      "the pre/post dumps must be gated on STATUS_ILLEGAL_INSTRUCTION")

# 5. The container cells. These two are written by f1 and by nothing else, which
#    is what makes them evidence rather than a coincidence.
for rva, what in (("0xab88550", "KEY (lookup(obj,2))"),
                  ("0xab88150", "the 0x200-byte dir-4 payload (lookup(obj,4))")):
    check(rva in signal_src,
          "the probe must read %s at image+%s: %s is the split between "
          "'the file never arrived' and 'the decoder rejected it'"
          % (what, rva, what))

check("nonzero=" in signal_src,
      "the dir-4 copy must be counted, not just sampled: all 0x200 bytes were "
      "zero on the device, and one qword of them proves less")

if failures:
    print("check-fh6-dec-map-on-veh-path: FAIL")
    for f in failures:
        print("  -", f)
    sys.exit(1)

print("check-fh6-dec-map-on-veh-path: PASS")
