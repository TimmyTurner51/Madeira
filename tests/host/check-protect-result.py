#!/usr/bin/env python3
"""FEXCore::Allocator::VirtualProtect must report success as success; no runs.

The 2026-11-29 campaign found that FEX's code-buffer guard pages appeared never
to arm on iOS, because every code-buffer creation logged

    Failed to mprotect last page of code buffer.

That reading was backwards. The helper has two definitions whose result
conventions differ, and the Windows one compared against the wrong value:

    Windows: return ::VirtualProtect(...) == 0;   // nonzero means success
    POSIX:   return ::mprotect(...)     == 0;   // 0 means success

So `true` meant success on POSIX and failure on Windows, while both callers
read `true` as success and logged on `false`. Every armed guard page reported a
failure, and a genuine failure would have been silent. The protection change
itself always happened, so no memory was ever mis-protected -- the damage was
confined to diagnostics, and it was inverted in both directions.

This check pins four things that a plausible "cleanup" could undo:

1. the Windows comparison is `!= 0`, so success reads as success;
2. the POSIX comparison is still `== 0`. This is the trap: the two lines look
   inconsistent, and making them *match* is the exact edit that reintroduces
   the bug in the other module. They are supposed to differ, because the two
   APIs disagree about what a zero return means;
3. every caller treats a non-zero result as success. If any call site were
   written `if (Allocator::VirtualProtect(...)) { log failure }`, flipping the
   comparison would turn a quiet diagnostic into a false alarm on every code
   buffer -- so the direction of the fix is only sound together with the
   callers' convention;
4. the patch that carries the fix actually removes `== 0`, so it cannot degrade
   into a comment-only no-op that reads like a fix.

The fix reaches the tree as build/fex-patches/0003, applied by apply.sh at
build time. This validates the effective state either way: the applied header
when the patch is in the checkout, otherwise the patch's own post-image.
"""
import re
from pathlib import Path

root = Path(__file__).resolve().parents[2]
HEADER = root / 'FEX/FEXCore/include/FEXCore/Utils/AllocatorHooks.h'
PATCH = root / 'build/fex-patches/0003-windows-protect-result-not-inverted.patch'
CALLERS = [
    root / 'FEX/FEXCore/Source/Interface/Core/CPUBackend.cpp',
    root / 'FEX/FEXCore/include/FEXCore/Utils/ThreadPoolAllocator.h',
    root / 'FEX/FEXCore/Source/Interface/Core/Core.cpp',
]

failures = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + (f" -- {detail}" if detail and not ok else ""))
    if not ok:
        failures.append(name)


def operator_of(text, call):
    """The `== 0` / `!= 0` operator a `call(...)` result is compared against."""
    m = re.search(re.escape(call) + r'[^;]*?\)\s*(==|!=)\s*0', text, re.S)
    return m.group(1) if m else None


if not HEADER.exists():
    print(f"no FEX checkout at {HEADER}; cannot verify")
    raise SystemExit(1)
if not PATCH.exists():
    print(f"no patch at {PATCH}; cannot verify")
    raise SystemExit(1)

header = HEADER.read_text()
patch = PATCH.read_text()

# Only the '+' side of the patch: the code it actually introduces.
added = "\n".join(
    line[1:] for line in patch.splitlines()
    if line.startswith('+') and not line.startswith('+++')
)
removed = "\n".join(
    line[1:] for line in patch.splitlines()
    if line.startswith('-') and not line.startswith('---')
)

# --- the two definitions must exist and be found unambiguously -----------
WIN_TARGET = re.escape('::VirtualProtect(')
POSIX_TARGET = re.escape('::mprotect(')
check("the helper has exactly one Windows ::VirtualProtect comparison",
      len(re.findall(WIN_TARGET, header)) == 1,
      f"found {len(re.findall(WIN_TARGET, header))} occurrences")
check("the helper has exactly one POSIX ::mprotect comparison",
      len(re.findall(POSIX_TARGET, header)) == 1,
      f"found {len(re.findall(POSIX_TARGET, header))} occurrences")

win_header = operator_of(header, '::VirtualProtect(')
posix_header = operator_of(header, '::mprotect(')

# --- 1. the Windows result reports success ------------------------------
# Effective state: the header already fixed, or the patch fixes it.
win_patch = operator_of(added, '::VirtualProtect(')
win_effective = '!=' if win_header == '!=' or win_patch == '!=' else win_header
check("the Windows helper reports success as true",
      win_effective == '!=',
      f"header {win_header!r}, patch {win_patch!r}; both read == 0, so every armed "
      "guard page logs a failure and a real failure is silent")

# --- 2. the POSIX result is NOT changed to match ------------------------
check("the POSIX helper still compares mprotect against 0",
      posix_header == '==',
      f"found {posix_header!r}; mprotect returns 0 on success, so making the two "
      "lines consistent in this direction breaks the POSIX module")
check("the two definitions keep opposite conventions, because the APIs do",
      win_effective != posix_header,
      "both now compare the same way, which cannot be right for both APIs")

# --- the patch removes something, and it is the inverted comparison -----
check("the patch removes the inverted comparison",
      '::VirtualProtect(' in removed and operator_of(removed, '::VirtualProtect(') == '==',
      f"removed side: {removed.strip()[:120]!r}")
check("the patch does not touch the POSIX comparison",
      '::mprotect(' not in added and '::mprotect(' not in removed,
      "the patch rewrites the POSIX helper too, which is not the bug")

# --- 3. callers treat non-zero as success -------------------------------
sites = 0
for path in CALLERS:
    if not path.exists():
        check(f"caller present: {path.name}", False, f"missing {path}")
        continue
    text = path.read_text()
    body = re.sub(r'\s+', ' ', text)
    here = len(re.findall(r'Allocator::VirtualProtect\(', text))
    sites += here
    check(f"no caller treats a true result as failure ({path.name})",
          re.search(r'if\s*\(\s*FEXCore::Allocator::VirtualProtect\(', body) is None,
          "a positive test would log on success, so the comparison must not be flipped here")
check("the call sites are the two logging callers plus the deleting one",
      sites == 3, f"found {sites} call sites; a new one needs its convention reviewed")

# The logging callers must still log on the negated result.
for path in CALLERS[:2]:
    if path.exists():
        text = re.sub(r'\s+', ' ', path.read_text())
        check(f"the guard failure is reported on a false result ({path.name})",
              re.search(r'if\s*\(\s*!\s*FEXCore::Allocator::VirtualProtect\(', text) is not None,
              "the log line no longer hangs off the negated result")

# --- 4. the message this campaign misread is still the one in use -------
check("the diagnostic text is unchanged, so existing log parsers still match",
      any('Failed to mprotect last page of code buffer.' in p.read_text()
          for p in CALLERS if p.exists()),
      "the string moved; the campaign's history keys off it")

if failures:
    print(f"\n{len(failures)} check(s) failed")
    raise SystemExit(1)
print("\nall checks passed")
