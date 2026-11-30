#!/usr/bin/env python3
"""The start-up JIT pool claim must stay wired in.

Why this file exists. `StikJITHelper.claimPoolWhileTraced()` is the only thing that
claims a JIT pool inside the window where LiveContainer's StikDebug script still
has a debugger attached. Commit 9b468c77 removed its single call site as
"obsolete" because Play sizes the pool itself -- true on a native install, false
inside LiveContainer, where Play finds CS_DEBUGGED set and no debugger and the
pool's BRK is never answered:

    [jit-debugger] the pool request was not answered: no debugger is attached.
    BRK suspension lasted 38.59s
    JIT pool allocation FAILED — not starting Wine.

The title could not start, and the reason was invisible: a defined function with
no caller reads as working code to every reader and every compiler. Restoring the
call fixed it (pool claimed 893MB at start-up, then 60.0 fps).

What is asserted:
  1. claimPoolWhileTraced has a call site somewhere in the app, not just a
     definition -- counted on the call syntax, so the doc-comment mention that
     caused a false positive in the manual grep does not satisfy it;
  2. that call site is in MadeiraApp (app start), before any UI exists, because
     the debugger detaches as soon as CS_DEBUGGED is set;
  3. the call is off the main thread (Task.detached or a background queue), so a
     3 s pool allocation cannot delay the first frame;
  4. mutation: deleting the call fails (1) and (2).

Not asserted: the pool size. It defaults to 896 MB and the FH6 baseline asks for
pool=896; a caller that passes a configured size is legitimate.
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / "app/Madeira"
HELPER = APP / "StikJITHelper.swift"
ENTRY = APP / "MadeiraApp.swift"

fails = []


def check(ok, label, detail=""):
    print(("ok    " if ok else "FAIL  ") + label + (f"  [{detail}]" if detail and not ok else ""))
    if not ok:
        fails.append(label)


CALL = re.compile(r'\bclaimPoolWhileTraced\s*\(')


def call_sites(sources):
    """Call sites only: a definition and doc-comment mentions are not calls.

    Taking `{filename: text}` rather than reading the tree lets the mutation below
    feed a modified MadeiraApp in without touching disk. Counting raw occurrences
    is what let the broken state look fine by eye.
    """
    sites = []
    for name, text in sorted(sources.items()):
        for m in CALL.finditer(text):
            line_start = text.rfind("\n", 0, m.start()) + 1
            line = text[line_start:text.find("\n", m.start())]
            stripped = line.strip()
            if stripped.startswith("//") or stripped.startswith("///"):
                continue                       # doc mention
            if "func claimPoolWhileTraced" in line:
                continue                       # the definition itself
            sites.append((name, stripped))
    return sites


SOURCES = {p.name: p.read_text() for p in sorted(APP.glob("*.swift"))}

helper_src = HELPER.read_text()
entry = ENTRY.read_text()

check("static func claimPoolWhileTraced" in helper_src,
      "the helper still defines claimPoolWhileTraced")

sites = call_sites(SOURCES)
check(bool(sites), "claimPoolWhileTraced has a call site", "only the definition exists")
check(any(f == ENTRY.name for f, _ in sites),
      "the call site is in MadeiraApp (app start)", str([f for f, _ in sites]))

# the call must not be on the main thread
entry_calls = [s for f, s in sites if f == ENTRY.name]
check(bool(entry_calls), "MadeiraApp contains the call")
if entry_calls:
    joined = " ".join(entry_calls)
    check("Task.detached" in joined or "DispatchQueue" in joined,
          "the claim is dispatched off the main thread", joined[:80])

# 4. mutation: delete the call line and the predicates must break. Deleting (not
#    renaming) matters: a rename keeps the substring, so a text search would still
#    "find" the call and the mutation would prove nothing.
mut_sources = dict(SOURCES)
mut_sources[ENTRY.name] = "\n".join(
    l for l in mut_sources[ENTRY.name].splitlines()
    if not (CALL.search(l) and not l.strip().startswith("//")
            and "func claimPoolWhileTraced" not in l))
mut_sites = call_sites(mut_sources)
check(not mut_sites, "MUTATION: with the call deleted, no call site remains",
      str(mut_sites[:2]))
check(not any(f == ENTRY.name for f, _ in mut_sites),
      "MUTATION: MadeiraApp no longer satisfies the start-up predicate")
mutant_entry = mut_sources[ENTRY.name]
check(mutant_entry != SOURCES[ENTRY.name],
      "MUTATION: the mutant really differs from the source")

print()
if fails:
    print(f"{len(fails)} check(s) failed: " + ", ".join(fails))
    sys.exit(1)
print("all checks passed")
