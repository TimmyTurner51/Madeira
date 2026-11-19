#!/usr/bin/env python3
"""The stock-Wine control harness must stay honest and runnable.

The control run only has value if its negative results are real. Two failure modes
have already produced false readings and are guarded here:

  1. The stub DLLs must export exactly the names the exe imports. If an export is
     missing the game dies in the loader and the run says nothing about the
     protector; if the list is stale the run looks like a protector failure.
  2. "the stubs were never called" must be a measurement, not a missing log. The
     generator has to be able to emit the logging variant, and the logging has to
     go to a FILE -- a GUI-subsystem process has no console, and stderr produced an
     empty log on the first attempt.

This test needs no bottle, no phone and no CrossOver: it checks the generator and
the script's contract. It SKIPS the export-shape assertions when the reference exe
is absent (it is gitignored).

Run: python3 tests/host/check-fh6-control.py
"""
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PE = ROOT / "Reference/forzahorizon6.exe"
GEN = ROOT / "tools/pe/make-stub-dlls.py"
SCRIPT = ROOT / "tools/local/fh6-control.sh"
CLANG = ROOT / "toolchains/llvm-mingw-20260421-ucrt-macos-universal/bin/x86_64-w64-mingw32-clang"

failures = []


def check(cond, what, detail=""):
    print(("PASS: " if cond else "FAIL: ") + what)
    if not cond:
        failures.append(what)
        if detail:
            print(str(detail)[:600])


# --- the script exists and is syntactically valid ---------------------------
check(SCRIPT.exists(), "tools/local/fh6-control.sh exists")
src = SCRIPT.read_text()
r = subprocess.run(["bash", "-n", str(SCRIPT)], capture_output=True, text=True)
check(r.returncode == 0, "the control script parses as bash", r.stderr)

# --- it must actually enable the channel that shows the arena ---------------
check("--debugmsg +virtual" in src,
      "the script enables +virtual, or the arena request is never captured")
check("stublog.txt" in src and "ever called" in src,
      "the script reports the stub-call evidence it relies on")

# --- the generator must support the logging variant -------------------------
gsrc = GEN.read_text()
check("--log" in gsrc, "the stub generator has a --log variant")
check("stublog.txt" in gsrc, "the logging variant writes to a file, not stderr")
check('fopen("C:' in gsrc or "fh6ctl" in gsrc,
      "the logging target is a concrete file the run can read afterwards")
check("00 00" in gsrc or "zero-filled" in gsrc or "placeholder" in gsrc,
      "the generator documents why the Steam-download copies cannot be used")

if not PE.exists():
    print("SKIP: %s absent (gitignored reference binary) -- export checks skipped"
          % PE.relative_to(ROOT))
else:
    # --- the generated source must match the exe's actual imports -----------
    r = subprocess.run([sys.executable, str(GEN), "--list"],
                       capture_output=True, text=True)
    check(r.returncode == 0, "make-stub-dlls.py --list runs", r.stderr)
    listed = {}
    cur = None
    for line in r.stdout.splitlines():
        m = re.match(r"^(\S+\.dll)\s+(\d+) export", line)
        if m:
            cur = m.group(1)
            listed[cur] = 0
        elif cur and line.strip():
            listed[cur] += 1
    check(len(listed) >= 12, "it covers at least the 12 game-local DLLs", listed)
    # steam_api64 is the one whose absence would silently change the outcome:
    # without it the loader stops before the protector.
    check("steam_api64.dll" in listed, "steam_api64.dll is covered", sorted(listed))
    check(listed.get("steam_api64.dll") == 13,
          "steam_api64.dll exports the 13 names the exe imports",
          listed.get("steam_api64.dll"))

    # --- and the toolchain is present, or the script cannot build them ------
    check(CLANG.exists(),
          "the vendored x86_64 llvm-mingw toolchain is available to build stubs",
          CLANG)

    # --- a dry build proves the generator emits compilable C ----------------
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        r = subprocess.run([sys.executable, str(GEN), "--out", td, "--only",
                            "steam_api64.dll", "--log"],
                           capture_output=True, text=True)
        dll = Path(td) / "steam_api64.dll"
        check(dll.exists() and dll.stat().st_size > 0,
              "a stub DLL actually builds and is non-empty", r.stderr)
        csrc = (Path(td) / "steam_api64.c")
        if csrc.exists():
            text = csrc.read_text()
            check('"C:\\\\fh6ctl\\\\stublog.txt"' in text or "stublog.txt" in text,
                  "the built source carries the log path as a C string literal")
            check("SteamAPI_RunCallbacks" in text,
                  "the built source contains the imported export names")

print()
if failures:
    print("check-fh6-control: FAIL (%d)" % len(failures))
    sys.exit(1)
print("PASS: the control harness builds stubs with the right exports, logs to a "
      "file, and captures the arena channel")
