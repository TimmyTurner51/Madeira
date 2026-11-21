#!/usr/bin/env python3
"""A GDI syscall must reach win32u's unix side, or every GDI call silently fails.

Measured failure (local macOS engine, 2026-11-20, found by
tests/gdi-first-call + tools/local/repro-gdi-first.sh): a guest that creates a
bitmap as its very first GDI object got 0xc000001C back from
CreateBitmap/GetDC/CreateCompatibleDC -- which is STATUS_INVALID_SYSTEM_SERVICE,
a return value, not a crash -- and win32u allocated nothing at all (24 stock
objects from gdi_init(), zero for 201 CreateBitmap calls; handle_entry rejected
0xc000001c 205 times).

The chain that produces it:

  1. win32u's PE DllMain (wine/dlls/win32u/main.c) starts with

         if (__wine_syscall_dispatcher) break;   // "already set"

     and reaches __wine_init_unix_call() only when that is zero.
  2. __wine_init_unix_call() is the only route to load_builtin_unixlib() for
     this module, and load_builtin_unixlib() is the only caller of
     win32u_unix_lib_init() -- whose first statement is
     KeAddSystemServiceTable( ..., 1 ).
  3. ios_seed_syscall_stub_slots() must write that same variable (the pool
     copy's .text literals point at the pool copy of .data, so the value
     DllMain would store is the wrong address), which makes the guard in (1)
     read non-zero and skip everything in (2).

So seeding the slot is correct and necessary, and simultaneously disables the
registration. The fix is to register on demand, from the dispatch failure path,
where the only processes that reach it are the ones whose table really is
empty. That keeps a working configuration (notably the device, which does
register) byte-for-byte untouched, and the one-shot guard means a genuinely bad
syscall number still returns the error instead of looping.

Run: python3 tests/host/check-win32u-syscall-table.py
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FAILS = []


def check(ok, msg):
    print(("ok   " if ok else "FAIL ") + msg)
    if not ok:
        FAILS.append(msg)


sig = (ROOT / "build/ntdll-unix/signal_arm64_ios.c").read_text()
virt = (ROOT / "build/ntdll-unix/virtual_ios.c").read_text()
main_c = (ROOT / "wine/dlls/win32u/main.c").read_text()
wsys = (ROOT / "wine/dlls/win32u/syscall.c").read_text()
nsys = (ROOT / "wine/dlls/ntdll/unix/syscall.c").read_text()

# --- the premise: seeding is what suppresses the DllMain bootstrap -----------
check("void *__wine_syscall_dispatcher = NULL;" in main_c,
      "win32u defines its own __wine_syscall_dispatcher (so seeding it is what DllMain reads)")
check("if (__wine_syscall_dispatcher) break;" in main_c,
      "win32u DllMain still short-circuits when that variable is already set")
check(main_c.index("if (__wine_syscall_dispatcher) break;")
      < main_c.index("__wine_init_unix_call();"),
      "the short-circuit comes BEFORE __wine_init_unix_call()")
check("KeAddSystemServiceTable( syscalls, NULL, ARRAY_SIZE(syscalls), arguments, 1 );" in wsys,
      "win32u's unix lib init is still what fills syscall table 1")
check("static int ios_seed_syscall_stub_slots" in virt,
      "the pool-copy seeding sweep still exists (it is required, not the bug)")

# --- the fix: on-demand registration from the dispatch failure path ---------
check("int ios_win32u_ensure_syscall_table( uint64_t table_entry, uint64_t limit )" in sig,
      "ntdll exposes ios_win32u_ensure_syscall_table()")

fn = sig[sig.index("int ios_win32u_ensure_syscall_table( uint64_t table_entry, uint64_t limit )"):]
fn = fn[:fn.index("\n}\n") + 3]
check("if (limit) return 0;" in fn,
      "it does nothing when the table is already registered (device path untouched)")
check("if (__sync_lock_test_and_set( &tried, 1 )) return 0;" in fn,
      "it fires at most once, so a genuinely bad syscall number cannot loop")
check("win32u_unix_lib_init();" in fn, "it calls win32u_unix_lib_init()")
check("return now != 0;" in fn, "it reports success only if the limit actually changed")
check("MADEIRA_WIN32U" in fn,
      "it respects MADEIRA_WIN32U, the same switch the loader branch uses")

# --- and the dispatch failure path actually uses it, before giving up -------
bad = sig[sig.index('__ASM_LOCAL_LABEL("bad_syscall")'):]
bad = bad[:bad.index('__ASM_GLOBAL_FUNC( __wine_syscall_dispatcher_return')]
check('bl " __ASM_NAME("ios_win32u_ensure_syscall_table")' in bad,
      "bad_syscall calls the ensure helper")
check(bad.index("ios_win32u_ensure_syscall_table") < bad.index("ios_bad_syscall_report"),
      "it tries to register BEFORE reporting a bad syscall")
check('cbnz x0, " __ASM_LOCAL_LABEL("bad_syscall_retry")' in bad,
      "a successful registration retries the dispatch")
check('b " __ASM_LOCAL_LABEL("dispatch_retry")' in bad,
      "the retry re-enters the normal dispatch, not a copy of it")
check("0xc0000000" in bad and "0x001c" in bad,
      "the failure still returns STATUS_INVALID_SYSTEM_SERVICE")
# The retry target must be the real dispatch prologue, so x20/x21 are recomputed.
check('__ASM_LOCAL_LABEL("dispatch_retry") ":' in sig,
      "the dispatch has a named retry entry point")
retry_at = sig.index('__ASM_LOCAL_LABEL("dispatch_retry") ":')
check("and x20, x8, #0xfff" in sig[retry_at:retry_at + 120],
      "the retry recomputes the syscall number and table index from x8")
# Register preservation: the helper call must not clobber the guest's arguments.
check(bad.count("stp x0, x1, [sp, #-0xc0]!") == 1, "the frame is pushed exactly once")
check(bad.count("ldp x0, x1, [sp], #0xc0") == 2,
      "both exits (retry and failure) pop the same frame")

# --- registration is idempotent, so a double call is harmless ---------------
check("KeServiceDescriptorTable[index].ServiceLimit  = limit;" in nsys,
      "KeAddSystemServiceTable only stores the four table fields (idempotent)")

print()
if FAILS:
    print("%d failure(s)" % len(FAILS))
    sys.exit(1)
print("PASS: a win32u whose DllMain was suppressed by the dispatcher seed still")
print("      registers syscall table 1, on the first syscall that needs it.")
