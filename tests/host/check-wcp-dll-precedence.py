#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Madeira Converter Exception: see LICENSE-EXCEPTION.md
"""A .wcp component must beat the signed app bundle for every DLL name it ships.

The whole point of the component loop is that changing a shipped DLL is one package push
instead of an app rebuild and reinstall. That only holds if Wine resolves a componentized
name to the component payload. It did not: WINEDLLPATH named the bundle alone, so the
bundle copy always won, and on 2026-11-15 five FEX pushes in a row ran the old DLL with a
byte-identical crash. The workaround was writing over the bundle copy inside the app's own
container, which is fragile and cannot be undone without a reinstall.

Three static anchors, all in app/Madeira/WineProcessBridge.m:

  1. WINEDLLPATH lists the prefix's drive_c/windows/system32 BEFORE the bundle path.
  2. madeira_apply_wcp_components re-points an existing link (remove, then create), so a
     component replaces the bundle symlink rather than being skipped because the name
     already resolves.
  3. The component pass still runs AFTER the bundle symlink pass, so a component's link is
     the last writer for its name. If the order ever flips, the bundle silently wins again.

Nothing here reads a device; it pins the ordering that a device run depends on.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / 'app/Madeira/WineProcessBridge.m'
src = SRC.read_text(encoding='utf-8', errors='replace')
failures = 0


def check(cond, text):
    global failures
    print(('PASS: ' if cond else 'FAIL: ') + text)
    if not cond:
        failures += 1


# 1. WINEDLLPATH order: prefix system32 first, bundle second.
i = src.find('setenv("WINEDLLPATH"')
check(i > 0, 'WINEDLLPATH is set in WineProcessBridge.m')
if i > 0:
    window = src[max(0, i - 2200):i + 200]
    check('drive_c/windows/system32' in window,
          'WINEDLLPATH includes the prefix drive_c/windows/system32')
    check('prefixSys32' in window,
          'the prefix path is built into a variable for the search list')
    # The documented order is "prefix first, bundle second".
    check('stringWithFormat:@"%@:%@", prefixSys32, bundlePath' in src,
          'WINEDLLPATH lists the prefix before the bundle (prefix=%@"%@" sep, bundle last)')
    check('setenv("WINEDLLPATH", bundlePath.UTF8String, 1)' not in src,
          'the bundle-only WINEDLLPATH that shadowed pushes is gone')

# 2. A component replaces an existing link instead of deferring to it.
j = src.find('static void madeira_apply_wcp_components')
check(j > 0, 'madeira_apply_wcp_components exists')
if j > 0:
    body = src[j:j + 9000]
    check('[fm removeItemAtPath:target error:nil]' in body,
          'the component pass removes the existing target before linking')
    check('createSymbolicLinkAtPath:target withDestinationPath:file' in body,
          'the component pass links the target at the component payload')

# 3. Component pass runs after the bundle symlink pass.
k = src.find('Symlinked %d DLLs from %{public}s to %{public}s')
m = src.find('madeira_apply_wcp_components(fm, prefix, use_arm64ec)')
check(k > 0, 'the bundle symlink pass is present')
check(m > 0, 'the component pass is called in the session start path')
check(0 < k < m, 'the component pass runs after the bundle symlinks (last writer wins)')

print()
if failures:
    print(f'{failures} check(s) failed')
    sys.exit(1)
print('all checks passed')
