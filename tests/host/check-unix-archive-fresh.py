#!/usr/bin/env python3
"""A rebuilt archive must not keep last build's objects.

`ar r` adds to an archive; it does not replace the archive. `build/win32u-unix/build.sh`
created its archive with `ar rcs` and then merged libfreetype.a into it with
`libtool -static -o <same path> <itself> <freetype>`. Every rebuild therefore
re-appended the freetype members that the previous rebuild had already merged,
and any .o dropped from the build stayed in the archive forever:

    before the fix: 1014 members, 24 MB, freetype objects duplicated 3x
    after the fix:    90 members, 3.9 MB, zero duplicates

This is not a size cosmetic. A stale object shadows the source you think you built
-- the exact failure mode this project keeps hitting ("the fix did not take"), with
no error anywhere. The archive is created from scratch now.

The iOS libs are checked in under app/Madeira, so this test also catches a
duplicate-laden archive that was committed.

Run: python3 tests/host/check-unix-archive-fresh.py
"""
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FAILS = []


def check(ok, msg):
    print(("ok   " if ok else "FAIL ") + msg)
    if not ok:
        FAILS.append(msg)


def members(path):
    out = subprocess.run(["ar", "t", str(path)], capture_output=True, text=True)
    if out.returncode != 0:
        return None
    return [m for m in out.stdout.split() if m]


# --- the rule that produces the bug is gone ---------------------------------
build = (ROOT / "build/win32u-unix/build.sh").read_text()
lines = build.splitlines()
ar_idx = next((i for i, l in enumerate(lines) if l.strip().startswith("ar rcs")), None)
check(ar_idx is not None, "build.sh still creates the archive with ar rcs")
if ar_idx is not None:
    rm_before = any(l.strip().startswith("rm -f") and "libwin32u_unix.a" in l
                    for l in lines[:ar_idx])
    check(rm_before, "build.sh removes the old archive BEFORE ar rcs (ar appends, never replaces)")

# the freetype merge must happen on a fresh archive, so it stays after the ar
if ar_idx is not None:
    merge_idx = next((i for i, l in enumerate(lines) if "libtool -static" in l), None)
    check(merge_idx is not None and merge_idx > ar_idx,
          "the freetype merge still runs after the archive is created")

# --- what is actually checked in --------------------------------------------
for name in ("libwin32u_unix.a", "libntdll_unix.a", "libwineserver.a"):
    path = ROOT / "app/Madeira" / name
    if not path.exists():
        print("skip %s (absent)" % name)
        continue
    ms = members(path)
    if ms is None:
        check(False, "%s is a readable archive" % name)
        continue
    dups = [m for m, n in Counter(ms).items() if n > 1]
    check(not dups, "%s has no duplicate members (%d members, dup: %s)"
          % (name, len(ms), ", ".join(dups[:3]) if dups else "none"))
    check(len(ms) < 400, "%s member count is sane (%d)" % (name, len(ms)))

print()
if FAILS:
    print("%d failure(s)" % len(FAILS))
    sys.exit(1)
print("PASS: the unix archives are rebuilt from empty, so no stale object can")
print("      shadow the source that was actually compiled.")
