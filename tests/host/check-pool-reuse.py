#!/usr/bin/env python3
"""A second session in one app run must get the JIT pool without a debugger.

Measured failure (device, 2026-11-14, recorded in ContentView's early-detach
comment): session 1 attaches=1 at the pool request, session 2 attached=0 and
the request is never answered. The launch is then held at "Enable JIT" even
though CS_DEBUGGED is still set, which is exactly what "a game exits and JIT
state is lost" looks like from the player's side.

The cause is structural, not a bug in one line:

  * the pool is granted by a BRK that only an attached debugger answers;
  * Madeira detaches once the pool is up, on purpose (early-detach: an attached
    debugger costs ~2x and iOS 27 will not reliably present frames until it
    leaves the process);
  * so the second request has nobody to answer it.

The pool memory itself survives -- it is ordinary process memory and nothing
unmaps it -- so the fix is to HAND IT BACK rather than ask for another one.
That works only if the state the finished session left on top of it is
released first. One FH6 session leaves 717 of 832 MB used, so skipping the
allocation alone would report EXHAUSTED immediately.

This test pins both halves:

  1. ntdll exports ios_jit_pool_new_session() and the app calls it, and
  2. that function resets every cursor that the next session depends on, so a
     later edit cannot quietly drop one and turn "reuse" into "wrong block
     handed to two owners".
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VIRTUAL = ROOT / "build/ntdll-unix/virtual_ios.c"
JITA = ROOT / "app/Madeira/JITAllocator.h"
HELPER = ROOT / "app/Madeira/StikJITHelper.swift"

failures = []


def check(cond, msg):
    if not cond:
        failures.append(msg)


def text(p):
    return p.read_text(errors="replace")


virtual = text(VIRTUAL)
header = text(JITA)
helper = text(HELPER)

# --- 1. the hook exists and is reachable -------------------------------------

check("int ios_jit_pool_new_session( void )" in virtual,
      "virtual_ios.c must define ios_jit_pool_new_session()")
check("int ios_jit_pool_new_session(void);" in header,
      "JITAllocator.h must declare ios_jit_pool_new_session() for the app")
check("ios_jit_pool_new_session()" in helper,
      "StikJITHelper must call ios_jit_pool_new_session() when reusing the pool")

# It must live OUTSIDE the `#ifndef _WIN64` WOW64 section. Putting it there was
# the first mistake: that block is compiled only for a 32-bit build, so the
# function vanished from a 64-bit archive and the app failed to link. Anchor the
# check to the WOW64 section itself rather than to "some guard", because the file
# has several `#ifndef _WIN64` regions and only this one excluded it.
fn = virtual.find("int ios_jit_pool_new_session( void )")
wow_section = virtual.find("\n#ifndef _WIN64\n\n/***********************************************************************\n *             NtWow64AllocateVirtualMemory64")
check(fn != -1, "virtual_ios.c must define ios_jit_pool_new_session()")
check(wow_section != -1 and fn < wow_section,
      "ios_jit_pool_new_session() must be defined BEFORE the `#ifndef _WIN64` WOW64 "
      "section: that block is 32-bit only, and inside it the symbol does not exist in "
      "the 64-bit archive the app links")

# --- 2. the reset is complete ------------------------------------------------

body_start = virtual.find("int ios_jit_pool_new_session( void )")
body_end = virtual.find("\n}", body_start)
body = virtual[body_start:body_end] if body_start != -1 and body_end != -1 else ""

required = {
    "jit_pool_offset": "the head bump (a relaunch that kept it reports EXHAUSTED)",
    "ios_jit_mapping_count": "the per-image ledger",
    "ios_jit_mappings": "the mapping table itself, not just its count",
    "ios_pool_free_count": "the freed-block count",
    "ios_pool_freelist": "the freed blocks themselves",
    "ios_jit_tail_reserved": "the FEX code-buffer tail carve",
    "ios_jit_hole_off_eff": "the allocator hole start (rewritten by the big-slot pass)",
    "ios_jit_hole_end_eff": "the allocator hole end",
}
for sym, why in required.items():
    check(sym in body, f"ios_jit_pool_new_session() must reset {sym}: {why}")

# The hole bounds must be restored from captured pristine values, not recomputed
# from whatever the previous session left them as.
check("ios_jit_hole_off_pristine" in virtual and "ios_jit_hole_end_pristine" in virtual,
      "the pristine hole bounds must be captured and restored, not read back from _eff")
pristine_capture = virtual.find("ios_jit_hole_off_pristine = ios_jit_hole_off_eff;")
done_marker = virtual.find("jit_pool_init_done = 1;")
check(pristine_capture != -1 and done_marker != -1 and pristine_capture < done_marker,
      "the pristine hole bounds must be captured before jit_pool_init_done is set")

# Deliberately NOT reset: the pool's identity must not be re-read or changed.
check("jit_pool_init_done = 0" not in body,
      "ios_jit_pool_new_session() must NOT clear jit_pool_init_done: the pool's "
      "identity must stay as mapped, not be re-read from the environment")

# --- 3. the caller caches one pool per app run -------------------------------

check("private static var reusedPool" in helper,
      "StikJITHelper must keep the granted pool for the rest of the app run")
check("let fresh = allocatePoolFresh(" in helper,
      "allocatePool must delegate to allocatePoolFresh so the cache is the only entry point")

if failures:
    print("check-pool-reuse: FAIL")
    for f in failures:
        print("  -", f)
    sys.exit(1)

print("check-pool-reuse: PASS")
