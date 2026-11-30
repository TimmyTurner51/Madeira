#!/usr/bin/env python3
"""Every [wmt] log line in winemetal_unix.c must be inside the shipped archive.

Why this file exists. On 2026-11-29 I added an instrument to
dxmt/src/winemetal/unix/winemetal_unix.c, rebuilt the app, got BUILD SUCCEEDED,
and the new line was not in the binary. The Xcode project does not compile that
source at all: it links a prebuilt static archive, app/Madeira/libdxmt_combined.a,
produced by tools/build/build-dxmt-ios.sh. Editing the .c and building the app is
a silent no-op -- the build reports success because nothing it owns changed.

That is the same failure shape as every other instrument bug found this week: an
edit that looks applied, a green build, and no evidence at the far end. A grep for
the string in the app binary caught it (0 occurrences); this check catches it
before the build, with no device and no Xcode involved.

What is asserted: for each fprintf(stderr, "[wmt] ...") in winemetal_unix.c, a
signature taken from the literal must appear in the archive's bytes. A literal is
split into fragments by C's own adjacent-literal concatenation and by escapes
("\\n" is a newline byte in the binary, not a backslash), so the signature is the
fragment up to the first backslash and must be long enough to be meaningful.

Not asserted: the reverse (archive has strings the source lacks). An archive may
legitimately be ahead of the working tree, and flagging that would make the check
fire on every checkout of an older branch.
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "dxmt/src/winemetal/unix/winemetal_unix.c"
ARCHIVE = ROOT / "app/Madeira/libdxmt_combined.a"

fails = []


def check(ok, label, detail=""):
    print(("ok    " if ok else "FAIL  ") + label + (f"  [{detail}]" if detail and not ok else ""))
    if not ok:
        fails.append(label)


if not SRC.exists():
    print(f"FAIL  source missing: {SRC}")
    sys.exit(1)
if not ARCHIVE.exists():
    print(f"FAIL  archive missing: {ARCHIVE} (run tools/build/build-dxmt-ios.sh)")
    sys.exit(1)

src = SRC.read_text()
blob = ARCHIVE.read_bytes()

# --- collect the named instruments (mlNNN tags) from the fprintf calls --------
# A regex over quoted spans was too loose: it matched from a quote inside a
# comment to a quote much later and called that a literal. Scan the calls
# properly -- walk each fprintf(stderr, ...) to its statement end, tracking
# string state and paren depth, and keep the literals that carry an instrument
# tag.
sigs = []


def literals_in_call(text, start):
    """String literals belonging to the call beginning at `start`."""
    out, i, depth, in_str, buf = [], start, 0, False, []
    while i < len(text):
        c = text[i]
        if in_str:
            if c == "\\":
                buf.append(c)
                if i + 1 < len(text):
                    buf.append(text[i + 1])
                i += 2
                continue
            if c == '"':
                in_str = False
                out.append("".join(buf))
                buf = []
            else:
                buf.append(c)
        else:
            if c == '"':
                in_str = True
                buf = []
            elif c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
            elif c == ";" and depth <= 0:
                break
        i += 1
    return out


for m in re.finditer(r"fprintf\(\s*stderr\s*,", src):
    for lit in literals_in_call(src, m.start()):
        cut = lit.split("\\", 1)[0]
        if len(cut) >= 12 and ("[wmt]" in cut or "[madeira" in cut) and cut not in sigs:
            sigs.append(cut)

check(len(sigs) >= 4, f"found the tagged instruments ({len(sigs)})", str(len(sigs)))

missing = [s for s in sigs if s.encode() not in blob]
check(not missing, "every tagged instrument in the source is present in the archive",
      "; ".join(repr(s[:60]) for s in missing[:3]))

# The specific line that motivated this check, so a regression is named.
if "ml1453" in src:
    check(b"ml1453 OVER BUDGET" in blob,
          "the ml1453 over-budget instrument is in the archive",
          "source has ml1453 but the archive does not -- rebuild libdxmt_combined.a")

# A staleness hint for the whole archive: the newest .c in dxmt/src should not be
# newer than the archive. This is best-effort (a git checkout does not preserve
# mtimes) so it warns rather than fails.
try:
    newest = max((p.stat().st_mtime, p.name)
                 for p in (ROOT / "dxmt/src").rglob("*.c"))
    if newest[0] > ARCHIVE.stat().st_mtime:
        print(f"note  {newest[1]} is newer than the archive -- if its instruments "
              f"are missing above, rebuild with tools/build/build-dxmt-ios.sh")
except (ValueError, OSError):
    pass

print()
if fails:
    print(f"{len(fails)} check(s) failed: " + ", ".join(fails))
    sys.exit(1)
print("all checks passed")
