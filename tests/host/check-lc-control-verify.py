#!/usr/bin/env python3
"""Gate: lc-control.sh must never report "not running" when it cannot tell.

Why this exists (2026-11-30, user-reported): a whole A/B was run against a device that
was never cooled, because nothing stopped Forza Horizon 6 and nothing complained. The
tool-level reason is in `lc_pid`:

  * `IOSDEV_PMD3` names the venv INTERPRETER in tools/local/fh6-steam-overlay.sh and
    the pymobiledevice3 EXECUTABLE here and in dev-install-ipa.sh. Calling
    `"$IOSDEV_PMD3" developer dvt ...` with the interpreter runs
    `python3 developer dvt ...`, which exits non-zero.
  * `lc_pid` discarded that with `2>/dev/null` and piped the empty output through
    `tr -dc '0-9'`, so a BROKEN TOOL was indistinguishable from a DEAD APP.
  * `release_livecontainer` then returned 0 having killed nothing, and every caller
    believed the title was down.

So there is nothing to "just check" by reading the output: the output was the problem.
These assertions are structural, and each one fails on the original file.

    tests/host/check-lc-control-verify.py            # prints PASS/FAIL
    tests/host/check-lc-control-verify.py -v         # show each assertion
"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(ROOT, "tools", "local", "lc-control.sh")

TEXT = open(SRC, encoding="utf-8").read()


def body(name):
    """The brace-balanced body of a shell function, or '' if absent."""
    m = re.search(r"^" + name + r"\(\)\s*\{", TEXT, re.M)
    if not m:
        return ""
    i = m.end()
    depth = 1
    while i < len(TEXT) and depth:
        if TEXT[i] == "{":
            depth += 1
        elif TEXT[i] == "}":
            depth -= 1
        i += 1
    return TEXT[m.end():i]


CHECKS = []


def check(desc, ok, detail=""):
    CHECKS.append((desc, ok, detail))


# 1. Every developer command goes through pmd3(), which knows both spellings of
#    IOSDEV_PMD3. A raw "$IOSDEV_PMD3" here is the original bug.
lc = body("lc_pid")
rel = body("release_livecontainer")
launch = body("launch_livecontainer")
raw_calls = [n for n, b in (("lc_pid", lc), ("release_livecontainer", rel),
                            ("launch_livecontainer", launch))
             if '"$IOSDEV_PMD3"' in b]
check("developer commands use pmd3(), not raw $IOSDEV_PMD3", not raw_calls,
      f"raw call in: {', '.join(raw_calls)}" if raw_calls else "")

check("pmd3() handles the venv-interpreter spelling",
      re.search(r"IOSDEV_PMD3##\*/python", TEXT) is not None
      and '-m pymobiledevice3' in TEXT)

# 2. A failed query must be reported as an unknown, never as "dead".
check("lc_pid rejects a failed call with a distinct status",
      re.search(r"return\s+3", lc) is not None)
check("release_livecontainer propagates that unknown",
      re.search(r"lc_pid\)\s*\|\|\s*return\s+3", rel) is not None
      or re.search(r"lc_pid\s*\|\|\s*return", rel) is not None)

# 3. stderr must not be folded into the pid. It carries timestamped log lines, and
#    `2>&1` made lc_pid answer 20261130194207383221730 instead of a pid.
check("lc_pid keeps stderr out of the pid text",
      "2>&1" not in lc,
      "lc_pid merges stderr -- a log line's digits become the pid")

# 4. The original swallowed the error outright. Assert on the QUERY itself, not on the
#    whole body: `head -n 2 "$ef" 2>/dev/null` is a legitimate way to read the file we
#    just redirected into, and a blunt "no 2>/dev/null anywhere" flags it.
query = re.search(r"^\s*out=\$\(pmd3 developer dvt process-id-for-bundle-id.*$", lc, re.M)
check("lc_pid's own query captures stderr instead of discarding it",
      query is not None and "2>/dev/null" not in query.group(0),
      "the pid query still discards stderr with 2>/dev/null")

# 5. It must admit failure rather than return 0 after a kill loop that never cleared.
check("release_livecontainer does not return 0 unconditionally",
      not re.search(r"done\s*\n\s*return 0\s*\n\s*\}", rel))


def main():
    verbose = "-v" in sys.argv
    bad = 0
    for desc, ok, detail in CHECKS:
        if verbose or not ok:
            note = f"  [{detail}]" if (detail and not ok) else ""
            print(f"  {'PASS' if ok else 'FAIL'}  {desc}" + note)
        if not ok:
            bad += 1
    if bad:
        print(f"FAIL: {bad} of {len(CHECKS)} assertions failed "
              f"(lc-control must not report 'stopped' when it cannot tell)")
        return 1
    print(f"PASS: {len(CHECKS)} assertions (lc-control distinguishes unknown from stopped)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
