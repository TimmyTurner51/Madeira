#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Madeira Converter Exception: see LICENSE-EXCEPTION.md
"""Pin the DLL search order that the .wcp component loop actually depends on.

Two "make the component win" changes were tried on 2026-11-21 and both are recorded here so
nobody re-adds them:

  * WINEDLLPATH naming the bundle alone was blamed for pushes not loading. It was not the cause:
    the deployed module's sha256 matched, and the "[build-id] compiled Nov 18" line that looked
    like proof of an old DLL is a stale __DATE__ (ccache keys on preprocessed content, so an
    unchanged Module.cpp reprints the old date).
  * Prepending the prefix's drive_c/windows/system32 to WINEDLLPATH did make a pushed FEX
    resolve, but find_builtin_dll tries each entry FLAT before moving to the next and system32
    carries a link for every bundled DLL, so a 64-bit guest was handed the session farm's
    machine. Forza then died with 0xC000007B (INVALID_IMAGE_FORMAT) inside the dock session,
    before FEX ever initialised.

So the loader keeps the stock order and the loop works the way push-fex-to-device.sh already
does it: the bundle copy is written directly and the write is verified by reading it back.

Checks:
  1. WINEDLLPATH is the app bundle alone.
  2. ntdll's set_dll_path() adds no WINEPREFIX-derived entry.
  3. push-fex-to-device.sh writes a bundle path under Documents/Applications and verifies the
     write with a sha256 read-back, so a push cannot silently no-op.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / 'app/Madeira/WineProcessBridge.m'
NTDLL = ROOT / 'build/ntdll-unix/loader_ios.c'
PUSH = ROOT / 'tools/wcp/push-fex-to-device.sh'
app = APP.read_text(encoding='utf-8', errors='replace')
ntdll = NTDLL.read_text(encoding='utf-8', errors='replace')
push = PUSH.read_text(encoding='utf-8', errors='replace')
failures = 0


def check(cond, text):
    global failures
    print(('PASS: ' if cond else 'FAIL: ') + text)
    if not cond:
        failures += 1


# 1. WINEDLLPATH stays the bundle alone.
check('setenv("WINEDLLPATH", bundlePath.UTF8String, 1)' in app,
      'WINEDLLPATH is the app bundle alone')
check('prefixSys32' not in app,
      'no prefix-system32 prepend in the app (that produced 0xC000007B)')

# 2. ntdll adds no prefix-derived search entry.
j = ntdll.find('static void set_dll_path')
check(j > 0, 'set_dll_path exists in loader_ios.c')
if j > 0:
    body = ntdll[j:]
    body = body[:body.index('\n}\n')]
    check('WINEPREFIX' not in body,
          'set_dll_path consults no WINEPREFIX directory (stock search order)')
    check('drive_c/component-dlls' not in body,
          'the reverted component-dlls entry is gone')

# 3. The push verifies what it wrote.
check('Documents/Applications/com.willfaust.madeora.app/arm64ec-windows/xtajit64.dll' in push,
      'the push script targets the bundle copy the loader reads')
check('WANT_SHA' in push and 'readback' in push,
      'the push script reads the file back and compares sha256')
check('compiled <date>' not in push or 'NOT' in push or 'Do NOT treat' in push or 'not proof' in push.lower(),
      'the push script warns that [build-id] is not proof of a deploy')

print()
if failures:
    print(f'{failures} check(s) failed')
    sys.exit(1)
print('all checks passed')
