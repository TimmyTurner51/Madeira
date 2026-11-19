#!/usr/bin/env python3
"""The ml1210 MBI probe must be in the source AND in the built archive.

The probe exists to answer one question with one device run: is the
MEMORY_BASIC_INFORMATION we return for the game image the same one Windows
returns? The protector derives its 16 MB + 64 KB arena hint from exactly that
structure (see check-fh6-arena-hunt.py), and the hints actually seen on iOS sit
in the host region, which an image-derived start cannot produce.

A probe that is edited into virtual_ios.c but never rebuilt is worse than no
probe, because the run then looks like "the MBI is fine, nothing printed". So
this checks the static archive too, not just the source.

Run: python3 tests/host/check-fh6-mbi-probe.py
"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "build/ntdll-unix/virtual_ios.c"
LIB = ROOT / "app/Madeira/libntdll_unix.a"
DOC = ROOT / "docs/compatibility/forza-horizon-6-ios.md"

TAG = "ml1210: MBI"
failures = []


def check(cond, what, detail=""):
    print(("PASS: " if cond else "FAIL: ") + what)
    if not cond:
        failures.append(what)
        if detail:
            print("        " + str(detail)[:400])


if not SRC.exists():
    print("SKIP: %s absent" % SRC.relative_to(ROOT))
    sys.exit(0)

src = SRC.read_text()

# --- source -----------------------------------------------------------------
check(TAG in src, "the probe prints the ml1210 tag")
check("static void ios_trace_mbi" in src, "the probe is a static helper")
check("MADEIRA_NO_TRACE_MBI" in src, "the probe has a kill switch")
check("base + 0x2000 + size" in src or "0x2000 + mbi.RegionSize" in src
      or "BaseAddress + 0x2000" in src,
      "the probe explains which arithmetic it is there to unblock")
check("check-fh6-arena-hunt.py" in src,
      "the probe names the test that pins the arithmetic it serves")

# The window is deliberately narrow so a boot stays readable.
check("IOS_TRACE_MBI_LO" in src and "IOS_TRACE_MBI_HI" in src,
      "the probe is bounded to the image window")
check("shown >= 24" in src, "the probe is capped, so it cannot flood a log")

# --- wiring: the MemoryBasicInformation path must call it -------------------
case = src.find("case MemoryBasicInformation:")
check(case > 0, "the MemoryBasicInformation case exists")
if case > 0:
    window = src[case:case + 420]
    check("get_basic_memory_info" in window and "ios_trace_mbi" in window,
          "the MemoryBasicInformation case traces the result it returns",
          window[:300])
    check("#ifdef WINE_IOS" in window, "the call site is iOS-only")

# --- built artifact --------------------------------------------------------
if not LIB.exists():
    check(False, "app/Madeira/libntdll_unix.a exists (probe cannot ship otherwise)")
else:
    nm = subprocess.run(["nm", LIB], capture_output=True, text=True).stdout
    check("_ios_trace_mbi" in nm,
          "the built archive contains ios_trace_mbi (it was rebuilt, not just edited)")
    strings = subprocess.run(["strings", LIB], capture_output=True, text=True).stdout
    check(TAG in strings,
          "the built archive contains the probe's format string")
    check("MADEIRA_NO_TRACE_MBI" in strings,
          "the built archive contains the kill switch name")

# --- documentation ---------------------------------------------------------
if DOC.exists():
    doc = DOC.read_text()
    check("ml1210" in doc, "the doc records ml1210 so no session repeats the question")

print()
if failures:
    print("check-fh6-mbi-probe: FAIL (%d)" % len(failures))
    sys.exit(1)
print("PASS: the MBI probe is documented, wired, and present in the built ntdll")
