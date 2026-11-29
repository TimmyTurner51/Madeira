#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 125hz
# Madeira Converter Exception: see LICENSE-EXCEPTION.md
"""Run every tests/host/check-*.py and report what failed, with the reason category.

Written because a bare loop over the suite is easy to get wrong in two ways that
both produce a wall of red that means nothing, and both happened here:

  1. The wrong clang. Several checks compile C against the host SDK. If the
     cross toolchain is first on PATH (e.g. llvm-mingw under toolchains/), every
     one of them dies with `'stdio.h' file not found` -- which looks exactly like
     a broken tree. This runner puts /usr/bin first so the Apple toolchain wins.
  2. `timeout`. It does not exist on macOS (it is `gtimeout`), so a loop using it
     reports EVERY check as failed in under two seconds. Timeouts here are
     enforced per-check in Python instead, so a missing binary cannot masquerade
     as mass failure.

Known-acceptable failures are listed with a reason. Anything else is real and the
exit status is non-zero, so CI and a human both see the difference.

KNOWN_OK below is deliberately NOT shipped as a shared allowlist: it describes
this checkout's state (which submodules are patched, which Python is installed),
and an allowlist in a shared repo would silently absorb a real regression later.
Treat it as local, and add an entry only with a reason that would still be true
if someone else read it.

Usage: tests/host/run-all.py [-v] [--list-ok]
"""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HOST = ROOT / 'tests/host'
PER_CHECK_TIMEOUT = 300

# Failures that are environmental, not regressions. Each entry documents WHY, so
# that "we always ignore these" cannot hide a real break later.
KNOWN_OK = {
    'check-steam-library.py':
        "imports the stdlib 'compression' module (Python 3.14+). It passes under "
        "sys.executable on a current Python and fails under Apple's /usr/bin/python3, "
        "so it depends on the interpreter, not on the tree",
    'check-wcp-native-overrides.py':
        "asserts winemetal_unix.c carries the IR override; the dxmt submodule is "
        "not patched in every checkout and build/dxmt-patches/0002 is not applied",
}

# Compilers must come from /usr/bin (the Apple toolchain has the SDK headers the
# cross toolchain lacks). Python must NOT: each check is launched with
# sys.executable, i.e. the interpreter running this file, so a modern Python is
# used for the checks while /usr/bin only satisfies their C compilation. Getting
# this backwards is what produced a false wall of 'stdio.h not found'.
ENV = dict(os.environ)
ENV['PATH'] = '/usr/bin:/bin:/usr/sbin:/sbin:' + ENV.get('PATH', '')

verbose = '-v' in sys.argv
checks = sorted(HOST.glob('check-*.py'))
if not checks:
    sys.exit(f'no checks found under {HOST}')

failed, known = [], []
for path in checks:
    try:
        r = subprocess.run([sys.executable, str(path)], capture_output=True,
                           text=True, env=ENV, timeout=PER_CHECK_TIMEOUT)
        ok, out = r.returncode == 0, (r.stdout + r.stderr)
    except subprocess.TimeoutExpired:
        ok, out = False, f'TIMEOUT after {PER_CHECK_TIMEOUT}s'
    if ok:
        if verbose:
            print(f'ok    {path.name}')
        continue
    (known if path.name in KNOWN_OK else failed).append(path.name)
    print(f'FAIL  {path.name}')
    if path.name in KNOWN_OK:
        print(f'      known: {KNOWN_OK[path.name]}')
    for line in out.splitlines():
        if line.startswith(('FAIL', 'FAILED', 'Traceback', 'ModuleNotFound',
                            'AssertionError', 'TIMEOUT', '  File')):
            print(f'      {line[:150]}')

if '--list-ok' in sys.argv:
    for name, why in KNOWN_OK.items():
        print(f'{name}: {why}')

print(f'\n{len(checks)} checks: {len(checks) - len(failed) - len(known)} passed, '
      f'{len(known)} known-environmental, {len(failed)} failed')
if failed:
    print('REGRESSIONS: ' + ', '.join(failed))
sys.exit(1 if failed else 0)
