#!/usr/bin/env python3
"""gdi32's client-side handle table must be reachable in EVERY pseudo-process.

Measured failure (device, build 41, iPhone 17 Pro): the launch host died with
0xC0000005 four seconds in, inside gdi32's own handle validation:

    gdi32.dll+0x335ac   ldrb w10,[x9,#0xe]
    x9 = handle_index(0x1c) * 0x18 + gdi_shared = 0x2a0,  fault addr 0x2ae
    [ec-fault-regs] ... teb=0x71fffe0000 peb=0x71ffff0000
    and no [gdi-shared] line anywhere in the session

x9 is `handle_index * sizeof(GDI_HANDLE_ENTRY) + PEB->GdiSharedHandleTable`, and
the fault address is exactly the offset, so the table pointer was 0.

Two facts combine to cause it, and both are iOS-specific:

  1. One win32u.so serves every pseudo-process, so init_user() -- and with it
     gdi_init() -- runs ONCE PER SESSION (pthread_once, class.c), not once per
     process as on a normal Wine host. Only the PEB of whichever pseudo-process
     happened to initialise user32 first ever gets GdiSharedHandleTable.
  2. gdi32 validates handles on the CLIENT side, before any NtGdi call can run
     win32u_gdi_check_publish() to repair the field.

So the weld has to come from ntdll, which owns PEB creation. This test pins that
it does, and pins the two ways it can silently go wrong:

  * the reference to win32u must be WEAK, or every binary that links
    libntdll_unix without libwin32u_unix (wineserver, the link probes) stops
    linking;
  * the [gdi-weld] repair must be tried BEFORE [x18-offset-repair]. Both match a
    small fault address with a small base register, but build 41 shows the x18
    one wins and lands the read in the TEB ("-> teb+0x2a0 ... retrying"), after
    which the thread faults again at a different offset. Ordering is the fix.

Run: python3 tests/host/check-gdi-shared-weld.py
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


gdiobj = (ROOT / "wine/dlls/win32u/gdiobj.c").read_text()
virt = (ROOT / "build/ntdll-unix/virtual_ios.c").read_text()
sig = (ROOT / "build/ntdll-unix/signal_arm64_ios.c").read_text()
loader = (ROOT / "build/ntdll-unix/loader_ios.c").read_text()
gdi32 = (ROOT / "wine/dlls/gdi32/objects.c").read_text()

# --- the mechanism that makes this necessary is still what we think ----------
check("pthread_once( &init_once, init_user )" in (ROOT / "wine/dlls/win32u/class.c").read_text()
      or "pthread_once( &init_once, init_user );" in (ROOT / "wine/dlls/win32u/class.c").read_text(),
      "init_user() still runs under pthread_once (once per win32u, i.e. per session)")
check("gdi_init();" in (ROOT / "wine/dlls/win32u/class.c").read_text(),
      "init_user() is still what calls gdi_init()")
check("NtCurrentTeb()->Peb->GdiSharedHandleTable" in gdi32,
      "gdi32 objects.c still reads the PEB field directly (client-side, no NtGdi call)")

# --- win32u publishes the address -------------------------------------------
check("void *win32u_ios_gdi_shared_table(void)" in gdiobj,
      "win32u exposes win32u_ios_gdi_shared_table()")
check("void *win32u_ios_gdi_ensure_table(void)" in gdiobj,
      "win32u exposes win32u_ios_gdi_ensure_table() (can force gdi_init)")
check(re.search(r"win32u_ios_gdi_ensure_table\(void\)\s*\{\s*static int busy;", gdiobj) is not None,
      "the forcing accessor is re-entrancy guarded")
check("    gdi_init();\n    busy = 0;" in gdiobj,
      "it actually calls gdi_init() (not just returns)")

# --- ntdll holds them weakly ------------------------------------------------
for sym in ("win32u_ios_gdi_shared_table", "win32u_ios_gdi_ensure_table"):
    check(re.search(r"extern void \*%s\(void\) __attribute__\(\(weak\)\);" % sym, virt) is not None,
          "%s is declared __attribute__((weak))" % sym)
check("if (!win32u_ios_gdi_shared_table) return NULL;" in virt,
      "the weld tests the weak pointer before calling it")

# --- the weld is gated so it can't hijack a real bad-pointer fault ----------
weld = virt[virt.index("void *ios_weld_gdi_shared( PEB *peb, int ensure )"):]
weld = weld[:weld.index("\n}\n") + 3]
check("if (!peb || peb->GdiSharedHandleTable) return NULL;" in weld,
      "the weld declines when the PEB already has a table (a genuine bad handle)")
check("if (!table && ensure && win32u_ios_gdi_ensure_table)" in weld,
      "only the ensure-capable caller may force gdi_init()")

# --- both call sites exist, with the right `ensure` ------------------------
check("ios_weld_gdi_shared( child_peb, 0 )" in loader,
      "the child loader welds opportunistically (ensure=0, normal thread context)")
check("ios_weld_gdi_shared( (PEB *)(uintptr_t)w_peb_addr, 1 )" in sig,
      "the fault handler welds with ensure=1 (the alternative there is dying)")

# --- the SAFE hook: publish per process when user32 initialises -------------
# The handler path can force gdi_init(), but that calls NtCreateSection and takes
# the GDI lock from inside a SEGV handler. Every process that loads user32 passes
# through NtUserInitializeClientPfnArrays on a normal thread, so publishing there
# keeps the forcing path as a genuine last resort rather than the normal one.
cls = (ROOT / "wine/dlls/win32u/class.c").read_text()
check("win32u_gdi_check_publish();" in cls,
      "NtUserInitializeClientPfnArrays publishes the table per process")
once_at = cls.find("pthread_once( &init_once, init_user );")
pub_at = cls.find("win32u_gdi_check_publish();")
check(once_at != -1 and pub_at != -1 and pub_at > once_at,
      "the publish comes AFTER pthread_once(init_user), so gdi_init has run")
check(pub_at != -1 and cls[pub_at:pub_at + 200].find("#endif") != -1,
      "it sits inside the WINE_IOS block (the shared macOS/Linux path is untouched)")

# --- ORDERING: gdi-weld must be tried before x18-offset-repair --------------
i_gdi = sig.find('[gdi-weld]')
i_x18 = sig.find('[x18-offset-repair] The last-resort case')
check(i_gdi != -1, "[gdi-weld] repair exists in signal_arm64_ios.c")
check(i_x18 != -1, "[x18-offset-repair] repair still exists")
check(i_gdi != -1 and i_x18 != -1 and i_gdi < i_x18,
      "[gdi-weld] is placed BEFORE [x18-offset-repair] (build 41 mis-welded the TEB)")

# --- and it repairs by ADDING to the base register, not replacing the pc ----
block = sig[i_gdi:i_x18] if i_gdi != -1 and i_x18 != -1 else ""
check("REGn_sig( w_rn, context ) = (uint64_t)(uintptr_t)w_table + w_xrn;" in block,
      "the repair adds the table to the bare offset in the base register")
check("PC_sig(" not in block,
      "it re-executes the same instruction rather than skipping it")
check("w_addr < 0x10000" in block and "w_xrn < 0x10000" in block,
      "gated to a small fault address AND a small base value")
check("w_rn != 18" in block, "gated off x18 (that case belongs to x18-offset-repair)")
# The pool test is load-bearing: the same NULL gdi_shared also faults inside our
# own win32u (alloc_gdi_handle+0x104, `str x19,[x8]`, x8 = 0), where the base
# register is a handle pointer, not a table offset. Adding the table there would
# silently corrupt the handle table, so host-unix pcs must be excluded.
check("ios_jit_reverse_translate( (uint64_t)pc, &w_mod )" in block,
      "the backstop only repairs pcs in a JIT-pool (PE) copy, never host unix code")

# --- and the SOURCE fix for the host-unix half ------------------------------
# A process can reach a GDI entry before user32 (and therefore gdi_init) ever
# ran, leaving gdi_shared AND next_unused NULL; alloc_gdi_handle then computes
# `entry = next_unused++` = 0 and stores through it.
pub = gdiobj[gdiobj.index("void win32u_gdi_publish_shared(void)"):]
pub = pub[:pub.index("\n}\n") + 3]
check("win32u_ios_gdi_ensure_table();" in pub,
      "publish_shared initialises GDI lazily when this process has no table")
check("if (!gdi_shared) return;" in pub,
      "it still gives up cleanly if the lazy init fails")
check(pub.index("win32u_ios_gdi_ensure_table();")
      < pub.index("GdiSharedHandleTable = view;"),
      "the lazy init runs before the table is published to the PEB")
check("win32u_gdi_check_publish();" in gdiobj[gdiobj.index("HGDIOBJ alloc_gdi_handle"):][:400],
      "alloc_gdi_handle still calls check_publish() before touching gdi_shared/next_unused")

# --- the store can never target a NULL entry -------------------------------
# Build 43 still died in alloc_gdi_handle+0x104 (`str x19,[x8]`, x8 = 0) even
# with the lazy init above, because the lazy init is allowed to fail: gdi_init
# prefers a NAMED SECTION, which needs the wineserver, and the launch host
# creates its first GDI object before that is up. The device log proves it: the
# '[gdi-shared] session table' line appears only AFTER the two faults.
alloc = gdiobj[gdiobj.index("HGDIOBJ alloc_gdi_handle"):]
alloc = alloc[:alloc.index("\n}\n") + 3]
check("if (gdi_shared && !next_unused) next_unused = gdi_shared->Handles + FIRST_GDI_HANDLE;" in alloc,
      "alloc_gdi_handle recovers the cursor when the table exists but gdi_init never ran")
check("if (!gdi_shared)" in alloc,
      "alloc_gdi_handle refuses to allocate without a table")
check("else if (next_unused && next_unused < gdi_shared->Handles + GDI_MAX_HANDLE_COUNT)" in alloc,
      "the capacity test requires next_unused, so NULL can never compare as 'room left'")
# The guard must run before the store. A future edit that moves the store up
# would re-open the wild write, so pin the ORDER, not just the presence.
i_guard = alloc.find("if (!gdi_shared)")
i_store = alloc.find("entry->Object  = (UINT_PTR)obj;")
check(i_guard != -1 and i_store != -1 and i_guard < i_store,
      "the no-table guard is placed BEFORE entry->Object is written")
check(alloc.count("entry->Object  = (UINT_PTR)obj;") == 1,
      "there is exactly one entry->Object store (no second, unguarded path)")

# --- and the lazy init can always produce a table --------------------------
ens = gdiobj[gdiobj.index("void *win32u_ios_gdi_ensure_table(void)"):]
ens = ens[:ens.index("\n}\n") + 3]
check("gdi_init();" in ens, "ensure_table still prefers gdi_init()")
check("NtAllocateVirtualMemory( GetCurrentProcess(), (void **)&gdi_shared, 0, &size," in ens,
      "it falls back to a private table when the section route is unavailable")
check("next_unused = gdi_shared->Handles + FIRST_GDI_HANDLE;" in ens,
      "the fallback sets the allocation cursor (otherwise the first object faults)")
check(ens.index("gdi_init();") < ens.index("NtAllocateVirtualMemory("),
      "the fallback only runs after gdi_init() has had its chance")
check("static int busy;" in ens and "if (busy) return NULL;" in ens,
      "the fallback stays re-entrancy guarded")

# --- every handle LOOKUP survives a missing table --------------------------
# Build 43 carried a second fault of exactly the same class, one frame after the
# allocator one, in the reader this time:
#
#   get_any_obj_ptr+0xa8   ldrb w9,[x8,#0xe]   x8 = 0x78,  fault addr 0x86
#
# 0x78 is handle_index(5) * sizeof(GDI_HANDLE_ENTRY) with a NULL table. Note
# get_any_obj_ptr DOES call win32u_gdi_check_publish() first, so this proves the
# lazy init can FAIL on device (it wants a named section and the wineserver),
# which is precisely why the lookup needs its own guard.
#
# Both copies of the lookup are pinned: win32u's (every NtGdi path) and gdi32's
# (client-side validation, the build-41 gdi32+0x335ac fault). The client copy
# matters because it runs before any NtGdi call could reach check_publish().
def guarded(text, start, label):
    body = text[text.index(start):]
    body = body[:body.index("\n}\n") + 3]
    guard = body.find("if (!gdi_shared) return NULL;")
    deref = body.find("Handles[idx].Type")
    check(guard != -1, f"{label} handle_entry refuses to index a NULL table")
    check(guard != -1 and deref != -1 and guard < deref,
          f"{label} the guard runs before the table is read")

guarded(gdiobj, "static inline GDI_HANDLE_ENTRY *handle_entry( HGDIOBJ handle )", "win32u's")
guarded(gdi32, "static inline GDI_HANDLE_ENTRY *handle_entry( HGDIOBJ handle )", "gdi32's")
check("if (!gdi_shared) return NULL;" in gdi32,
      "gdi32's lookup is guarded too (client-side validation runs first on device)")
# dump_gdi_objects walks the table through next_unused; it is diagnostic-only
# but reachable from the TRACE_ON path on an out-of-handles error, so it must
# not turn a diagnostic into a crash.
dump = gdiobj[gdiobj.index("static void dump_gdi_objects( void )"):]
dump = dump[:dump.index("\n}\n") + 3]
check("if (!gdi_shared) return;" in dump,
      "dump_gdi_objects does not walk a NULL table")

print()
if FAILS:
    print("%d failure(s)" % len(FAILS))
    sys.exit(1)
print("PASS: every PEB can be welded to the session GDI handle table, from the")
print("      loader when it already exists and from the fault handler when it does not,")
print("      and no allocation can ever write through a NULL handle entry.")
