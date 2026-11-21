#!/usr/bin/env python3
"""The ARM64EC ntdll must be overridable by a WCP component, like the session one.

Why this exists. The session's ntdll already honours an override: it is looked
up as <prefix>/drive_c/windows/system32/ntdll.dll, which WineProcessBridge links
to the bundle at every session start, so a package push can replace the bytes.
That path can only ever hold ONE machine though -- the session's own -- and on
this port the session is aarch64. An x64 child (the game) therefore always fell
through to the bundle's arm64ec-windows/ntdll.dll, and that is the copy the
exception machinery lives in: [veh-add], [veh-chain], [ud-decrypt].

So every experiment in the decryption path -- which is where the Forza boot
currently stops -- cost an app rebuild and reinstall, even though the same
override already existed one machine away.

MADEIRA_NTDLL_ARM64EC closes that gap, and the WCP library kind resolves
${component} for it, so the loop becomes a package push:

    MADEIRA_NTDLL_ARM64EC = ${component}/files/ntdll.dll

What this test pins, because each one is a way the override could silently turn
into a wrong-bytes-mapped bug:

  * it is checked BEFORE the prefix, or a prefix ntdll would shadow it;
  * it is only honoured for IMAGE_FILE_MACHINE_AMD64, so the variable cannot
    redirect the session (whose ntdll is a different machine);
  * the file's PE machine is verified, so a stale or wrong-arch file falls back
    to the bundle instead of being mapped into a child;
  * an unreadable or over-long path falls back rather than being used.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LOADER = ROOT / "build/ntdll-unix/loader_ios.c"

failures = []


def check(cond, msg):
    if not cond:
        failures.append(msg)


text = LOADER.read_text(errors="replace")

start = text.find("static const char *ios_prefix_ntdll(")
end = text.find("\n}", start)
body = text[start:end] if start != -1 and end != -1 else ""

check(start != -1, "loader_ios.c must still define ios_prefix_ntdll()")
check("MADEIRA_NTDLL_ARM64EC" in body,
      "ios_prefix_ntdll() must consult MADEIRA_NTDLL_ARM64EC")

# Ordering: the override is read and returned before the prefix route begins.
# (`WINEPREFIX` is declared at the top of the function for readability, so the
# comparison must be against where the prefix route starts, not the declaration.)
ov = body.find('getenv( "MADEIRA_NTDLL_ARM64EC" )')
prefix_route = body.find("if (build_dir) return NULL;")
check(ov != -1 and prefix_route != -1 and ov < prefix_route,
      "the ARM64EC override must be evaluated BEFORE the prefix route, "
      "or the prefix ntdll shadows it")

# Guarded to the cross-arch child machine only.
check("IMAGE_FILE_MACHINE_AMD64" in body,
      "the override must be limited to IMAGE_FILE_MACHINE_AMD64 so it cannot "
      "redirect the session's ntdll")

# Absolute path required (${component} resolves to one at launch).
check("override[0] == '/'" in body,
      "the override must require an absolute path; ${component} resolves to one")

# Machine verification with fallback.
check("ios_pe_machine( path )" in body,
      "the override must verify the file's PE machine before using it")

# Fallbacks must be visible in the log: a silent fallback is how a package push
# looks like it took effect when it did not.
check("is not readable -- bundle" in body,
      "an unreadable override must say so and fall back")
check("wanted 0x%x -- bundle" in body,
      "a wrong-machine override must say so and fall back")

if failures:
    print("check-wcp-ntdll-override: FAIL")
    for f in failures:
        print("  -", f)
    sys.exit(1)

print("check-wcp-ntdll-override: PASS")
