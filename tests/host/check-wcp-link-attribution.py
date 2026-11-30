#!/usr/bin/env python3
"""The [wcp] link summary must name which package failed, not just how many.

Why this file exists. On device 2026-11-29 a run printed

    [wcp] 9 enabled package(s): 8 links, 2 failed, 0 environment entries

and that line could not be acted on. Every failure site inside
`madeira_apply_wcp_components` already dprintf's its own reason -- ml1432 added
that after "4 links, 1 failed" was reported for weeks -- and yet this run
reported two failures with no reason line anywhere in a 4.8 MB log. So the count
and the reasons could disagree and nothing in the log would say so.

That is the same shape as the two silent-instrument bugs it was hiding behind: a
summary reporting a number nothing can be checked against. The report is what a
person reads, so the report is what this check pins.

Asserted: the summary carries the failed ids (1), each package's failures are
attributed by snapshotting the counter before its layout loop (2), and a mutation
that drops the attribution fails the same predicates (3) -- so this is not a
format-string grep that a dead variable would still satisfy.
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "app/Madeira/WineProcessBridge.m"

fails = []


def check(ok, label, detail=""):
    print(("ok    " if ok else "FAIL  ") + label + (f"  [{detail}]" if detail and not ok else ""))
    if not ok:
        fails.append(label)


def body(text):
    start = text.index("static void madeira_apply_wcp_components(")
    open_at = text.index("{", start)
    depth = 0
    for i in range(open_at, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return text[open_at:i + 1]
    raise AssertionError("unbalanced braces in madeira_apply_wcp_components")


def call_at(fn, needle):
    """The whole dprintf(...) call containing `needle`, brace-matched."""
    i = fn.index(needle)
    start = fn.rindex("dprintf", 0, i)
    depth = 0
    for j in range(start, len(fn)):
        if fn[j] == "(":
            depth += 1
        elif fn[j] == ")":
            depth -= 1
            if depth == 0:
                return fn[start:j + 1]
    raise AssertionError(f"unbalanced dprintf around {needle!r}")


# --- the invariants, as one predicate set so the mutation reuses them ---------
def append_line(fn):
    """The appendFormat line that records a failing package, or None."""
    for line in fn.splitlines():
        if "failedIDs appendFormat:" in line:
            return line
    return None


def violations(text):
    """Every way the attribution can be missing. Empty list means it is intact."""
    fn = body(text)
    args = call_at(fn, "enabled package(s)")
    out = []

    # (1) the summary prints the ids
    if "failedIDs.UTF8String" not in args:
        out.append("summary does not print failedIDs")
    # ...it must follow the count: "%d failed%s%s"
    if not re.search(r'%d failed%s%s', fn):
        out.append("summary format does not place %s%s after the failed count")
    # ...and be introduced only when non-empty
    if 'failedIDs.length ? " -- " : ""' not in args:
        out.append("summary does not prefix the id list only when non-empty")

    # (2) per-package attribution, snapshot before the layout loop
    if "int failedBefore = failed;" not in fn:
        out.append("no per-package failure snapshot")
    else:
        if fn.index("int failedBefore = failed;") > fn.index("for (NSDictionary *item in layout)"):
            out.append("snapshot is taken after the layout loop")
    ap = append_line(fn)
    if ap is None:
        out.append("no append of the failing identifier")
    else:
        # the appended value must be the component id, not e.g. a loop index
        if "identifier" not in ap:
            out.append("appended value is not the component identifier")
    if not re.search(r'if \(failed > failedBefore\)', fn):
        out.append("the append is not guarded by an increase in the counter")
    return out


src = SRC.read_text()
found = violations(src)
check(not found, "summary attributes failures to the package that failed", "; ".join(found))

# (3) mutation: remove the append and the predicates must break
ap = append_line(body(src))
mutant = src.replace(ap, ";") if ap else src
mut_found = violations(mutant)
check(bool(mut_found), "MUTATION dropped append is caught", "mutation survived")
check(any("append" in v or "guarded" in v for v in mut_found),
      "MUTATION is caught by the attribution predicate, not incidentally",
      "; ".join(mut_found))

# a second mutation: the summary stops printing the list
mutant2 = src.replace("failedIDs.length ? failedIDs.UTF8String : \"\",", "\"\",")
mut2 = violations(mutant2)
check(any("does not print failedIDs" in v for v in mut2),
      "MUTATION dropped id print is caught", "; ".join(mut2))

print()
if fails:
    print(f"{len(fails)} check(s) failed: " + ", ".join(fails))
    sys.exit(1)
print("all checks passed")
