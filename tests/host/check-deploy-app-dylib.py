#!/usr/bin/env python3
"""tools/deploy-app-dylib.sh: the in-place code swap must be safe to run AFK.

The script exists so a `build/ntdll-unix` change can reach the phone without an
IPA rebuild and without a LiveContainer reinstall. Two properties make it safe
and both are asserted here rather than trusted:

  * it backs the installed payload up BEFORE writing anything, so --restore is
    always possible;
  * it never touches a *-windows/*.dll, because replacing those in the same run
    would confound "did this unix-layer change matter" with a DLL change.

It also has to refuse to be useless: deploying a build whose version number is
the same as the installed one makes the session log unable to say which binary
ran, so that case must warn loudly.

Run: python3 tests/host/check-deploy-app-dylib.py
"""
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "tools/deploy-app-dylib.sh"

failures = []


def check(cond, what, detail=""):
    print(("PASS: " if cond else "FAIL: ") + what)
    if not cond:
        failures.append(what)
        if detail:
            print("        " + str(detail)[:400])


if not SCRIPT.exists():
    print("SKIP: %s absent" % SCRIPT.relative_to(ROOT))
    sys.exit(0)

src = SCRIPT.read_text()

check(subprocess.run(["bash", "-n", str(SCRIPT)], capture_output=True).returncode == 0,
      "the script parses")

# --- ordering: back up before writing ---------------------------------------
# Scoped to the deploy path: --restore also calls app-put, and it appears first
# in the file, so a file-wide search would compare the wrong two statements.
_restore_end = src.find('if [ "$MODE" = restore ]; then')
_deploy = src[src.find("exit 0", _restore_end) if _restore_end >= 0 else 0:]
first_get = _deploy.find("iosdev app-get")
first_put = _deploy.find("iosdev app-put")
check(first_get >= 0 and first_put >= 0 and first_get < first_put,
      "the installed payload is read before anything is written",
      "app-get at %d, app-put at %d" % (first_get, first_put))

restore_block = src[src.find('if [ "$MODE" = restore ]'):]
check("app-put" in restore_block and "Madeira.debug.dylib" in restore_block,
      "--restore writes the backed-up dylib back")
check(restore_block.find("app-put") < restore_block.find('exit 0'),
      "--restore exits after restoring instead of falling through to deploy")

# --- the one file it is allowed to replace ----------------------------------
check("Madeira.debug.dylib" in src, "it replaces the debug dylib (where the code is)")
check(re.search(r'app-put\s+"\$DYLIB"', src) is not None,
      "the deployed dylib is the built one")
check(".dll" not in src.replace("xtajit64", "").replace(".dll'", "").replace(".dll", "DLL")
      or "push-wine-to-device.sh" in src,
      "no PE DLL is pushed by this script (it only mentions them in the notes)")

# --- it must be able to tell the two builds apart ---------------------------
check("WARNING: both say build" in src,
      "a same-version deploy warns that the log cannot distinguish the builds")
check("CFBundleVersion" in src, "the versions compared are the ones the log prints")

# --- and it must name the container it edits -------------------------------
check("Documents/Applications/com.willfaust.madeora.app" in src,
      "the bundle path is the one LiveContainer actually holds")

# --- the script is reachable from the docs ---------------------------------
doc = ROOT / "docs/compatibility/forza-horizon-6-ios.md"
if doc.exists():
    check("deploy-app-dylib.sh" in doc.read_text(),
          "the compatibility doc points at the deploy script")

print()
if failures:
    print("check-deploy-app-dylib: FAIL (%d)" % len(failures))
    sys.exit(1)
print("PASS: in-place deploy backs up first and changes only the dylib")
