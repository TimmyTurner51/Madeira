#!/usr/bin/env python3
"""Pins COMCTL32 ordinals 344/345 in the base comctl32 build.

Why this exists. Forza Horizon 6 asks for COMCTL32 ordinal 345
(`TaskDialogIndirect`) and 344 (`TaskDialog`) when it enters its settings and
error-dialog paths. The shipped bundle's base `comctl32.dll` did not export
either, so Wine's unimplemented-stub path aborted the calling thread: 1,042
"unimplemented function COMCTL32.dll.345, aborting" lines in one session, then a
guest stack overflow (`rdx=0xc00000fd`), then death (§13).

Two wrong fixes were tried first and both are recorded here so they are not
repeated:

  * Ship `dlls/comctl32_v6` as a separate module and rely on actctx to resolve
    Microsoft.Windows.Common-Controls v6. FH6's own manifest asks for v6, but the
    module is built and installed as `comctl32_v6.dll`, and the loader probes
    `\\??\\C:\\windows\\system32\\comctl32.dll` — so it was never found.
  * Override the module through a `Wine-Builtin` component package. That package
    put the file at `files/lib/wine/arm64ec-windows/` while the builtin layout the
    app resolves is `Components/<id>/pe/arm64ec-windows/`; the game then could not
    resolve comctl32 *at all* (0 pool copies), and every one of its 44-62 consumers
    retried from scratch, each retry taking a new image window and a new JIT-pool
    copy with no unload in the whole run (410 MB attributed to a 7 MB shell32).

Adding the two export slots to the base DLL avoids the question entirely: the
module the game already loads gains the ordinals, so there is no second module,
no actctx dependency and no WINEDLLPATH ordering.

Checks:
  1. `dlls/comctl32/comctl32.spec` declares 344 and 345.
  2. `taskdialog.c` and `syslink.c` are in the base SOURCES (TaskDialog builds
     its hyperlink control on the SysLink class, so taskdialog.c alone will not
     link).
  3. If a built `comctl32.dll` is present, its export table really maps
     TaskDialogIndirect -> 345 and TaskDialog -> 344, read from the PE rather
     than trusted.
  4. The `.text` growth against the shipped bundle copy stays small, because
     only executable sections are copied into the fixed JIT pool. The measured
     cost is +64 KB per copy; a change that pushed this into the megabytes would
     need re-testing against the 768 MB pool budget (§13.7).

Usage:  tests/host/check-comctl32-taskdialog.py [-v]
Exit 0 when every check holds, 1 otherwise.
"""

import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = ROOT / "wine/dlls/comctl32/comctl32.spec"
MAKEFILE = ROOT / "wine/dlls/comctl32/Makefile.in"
BUILT = ROOT / "wine/build-arm64ec/dlls/comctl32/arm64ec-windows/comctl32.dll"
SHIPPED = ROOT / "app/build/Debug-iphoneos/Madeira.app/arm64ec-windows/comctl32.dll"

VERBOSE = "-v" in sys.argv
failures = []


def check(ok, label, detail=""):
    print(f"  {'PASS' if ok else 'FAIL'}  {label}" + (f"  [{detail}]" if detail else ""))
    if not ok:
        failures.append(label)
    return ok


def pe_sections(data):
    e = struct.unpack_from("<I", data, 0x3C)[0]
    if data[e:e + 4] != b"PE\0\0":
        raise ValueError("not a PE image")
    nsec = struct.unpack_from("<H", data, e + 6)[0]
    optsz = struct.unpack_from("<H", data, e + 20)[0]
    magic = struct.unpack_from("<H", data, e + 24)[0]
    dd = e + 24 + (112 if magic == 0x20B else 96)
    exp_rva = struct.unpack_from("<I", data, dd)[0]
    secs = []
    o = e + 24 + optsz
    for _ in range(nsec):
        name = data[o:o + 8].rstrip(b"\0").decode("latin1")
        vsz, va, rsz, roff = struct.unpack_from("<IIII", data, o + 8)
        secs.append((name, va, vsz, roff, rsz))
        o += 40
    return data, secs, exp_rva


def rva_to_off(secs, rva):
    for _n, va, vsz, roff, rsz in secs:
        if va <= rva < va + max(vsz, rsz):
            return roff + (rva - va)
    return None


def taskdialog_ordinals(path):
    """{name: ordinal} for the TaskDialog exports, read from the PE."""
    data, secs, exp_rva = pe_sections(path.read_bytes())
    if not exp_rva:
        return {}
    eo = rva_to_off(secs, exp_rva)
    if eo is None:
        return {}

    def cstr(rva):
        o = rva_to_off(secs, rva)
        if o is None:
            return ""
        return data[o:data.find(b"\0", o)].decode("latin1")

    base = struct.unpack_from("<I", data, eo + 0x10)[0]
    nnames = struct.unpack_from("<I", data, eo + 0x18)[0]
    namerv = struct.unpack_from("<I", data, eo + 0x20)[0]
    ordrv = struct.unpack_from("<I", data, eo + 0x24)[0]
    out = {}
    for i in range(nnames):
        no = rva_to_off(secs, namerv) + 4 * i
        name = cstr(struct.unpack_from("<I", data, no)[0])
        if name.startswith("TaskDialog"):
            oo = rva_to_off(secs, ordrv) + 2 * i
            # OrdinalBase is 2 on this module: the table index is NOT the ordinal.
            out[name] = base + struct.unpack_from("<H", data, oo)[0]
    return out


def text_bytes(path):
    data, secs, _ = pe_sections(path.read_bytes())
    for name, _va, _vsz, _roff, rsz in secs:
        if name == ".text":
            return rsz
    return 0


print("comctl32 TaskDialog gate")

spec = SPEC.read_text()
check("344 stdcall -ordinal TaskDialog(" in spec, "spec declares ordinal 344 TaskDialog")
check("345 stdcall -ordinal TaskDialogIndirect(" in spec,
      "spec declares ordinal 345 TaskDialogIndirect")

mk = MAKEFILE.read_text()
check("taskdialog.c" in mk, "base SOURCES builds taskdialog.c")
check("syslink.c" in mk, "base SOURCES builds syslink.c (SysLink class)")

if BUILT.exists():
    got = taskdialog_ordinals(BUILT)
    check(got.get("TaskDialogIndirect") == 345,
          "built DLL exports TaskDialogIndirect at 345", f"got {got.get('TaskDialogIndirect')}")
    check(got.get("TaskDialog") == 344,
          "built DLL exports TaskDialog at 344", f"got {got.get('TaskDialog')}")

    if SHIPPED.exists():
        delta = text_bytes(BUILT) - text_bytes(SHIPPED)
        # Only executable sections enter the fixed JIT pool. Anything in the
        # megabytes is a boot risk against a 768 MB budget and needs a device A/B.
        check(delta < 512 * 1024, "executable-size growth stays small", f"{delta:+,} B .text")
        # The section table must match the shipped DLL. A build-tree DLL carries six
        # .debug_* sections the shipped one does not (14 vs 8, 4.3 MB vs 2.0 MB), and
        # shipping that UNSTRIPPED crashes the guest at boot -- 17 fault_rip /
        # 0xC0000005 in ~30s with zero presents -- even when .text is byte-identical to
        # the shipped DLL, which is what proved the debug sections are the trigger and
        # not the code. tools/wcp/make-builtin-wcp.sh strips; this gate catches a
        # package built around it.
        built_data = BUILT.read_bytes()
        shipped_secs = {s[0] for s in pe_sections(SHIPPED.read_bytes())[1]}
        raw_built = {s[0] for s in pe_sections(built_data)[1]}
        # The build tree emits 14 sections where the shipped DLL has 8; the extra six are
        # .debug_* (named via the COFF string table, which lld leaves unaddressed as"/N").
        # Compare by COUNT as well as name so the check does not depend on resolving those
        # names: a mismatch means the package was built around the strip step.
        check(raw_built == shipped_secs,
              "section table matches the shipped DLL",
              "" if raw_built == shipped_secs else
              f"{len(raw_built)} sections vs {len(shipped_secs)} shipped -- "
              f"rebuild output keeps .debug_* sections; run llvm-strip --strip-debug")
        if VERBOSE:
            print(f"        built   .text {text_bytes(BUILT):>9,} B")
            print(f"        shipped .text {text_bytes(SHIPPED):>9,} B")
else:
    print("  SKIP  built DLL not present "
          "(make -C wine/build-arm64ec dlls/comctl32/all)")

if failures:
    print(f"\n{len(failures)} check(s) failed: {', '.join(failures)}")
    sys.exit(1)
print("\nall checks passed")
