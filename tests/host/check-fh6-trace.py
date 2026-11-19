#!/usr/bin/env python3
"""tools/fh6-trace.sh edits madeira.cfg safely, and this proves it does.

The syscall-trace experiment depends on two lines being in the device's
madeira.cfg and nothing else changing. Three failure modes would each look like a
negative result on the device, so each is covered here:

  * the lines not actually landing (the run traces nothing),
  * MADEIRA_LOG_THROTTLE left at its default (the two or three calls that matter
    are the ones a per-name group drops first),
  * `off` deleting a WINEDEBUG the user had set, which silently changes every
    later run.

The script is exercised through its --file mode, which is the same transform()
that runs against the device, so this is not a reimplementation.
"""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
TOOL = ROOT / "tools/fh6-trace.sh"

failures = []
def check(cond, what, detail=""):
    print(('PASS: ' if cond else 'FAIL: ') + what)
    if not cond:
        failures.append(what)
        if detail:
            print(str(detail)[:800])

check(TOOL.exists(), 'tools/fh6-trace.sh exists')
if not TOOL.exists():
    sys.exit(1)

def run(cfg, mode):
    r = subprocess.run([str(TOOL), mode, '--file', str(cfg)], capture_output=True, text=True)
    return r

def keys(cfg):
    return {l.split('=', 1)[0].strip(): l.split('=', 1)[1].strip()
            for l in cfg.read_text().splitlines()
            if '=' in l and not l.strip().startswith('#')}

with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)

    # --- 1. on from a clean cfg writes exactly the two keys -------------------
    cfg = tmp / 'madeira.cfg'
    cfg.write_text("env.FEX_SMCCHECKS = full\n# a comment\nenv.OTHER = keep\n")
    r = run(cfg, 'on')
    check(r.returncode == 0, 'on succeeds', r.stderr)
    k = keys(cfg)
    check(k.get('env.WINEDEBUG') == '+syscall',
          'on sets env.WINEDEBUG = +syscall (the channel that traces ARM64EC syscalls)', k)
    check(k.get('env.MADEIRA_LOG_THROTTLE') == '0',
          'on sets MADEIRA_LOG_THROTTLE = 0, without which the calls that matter are '
          'the ones the log throttle drops', k)
    check(k.get('env.FEX_SMCCHECKS') == 'full' and k.get('env.OTHER') == 'keep',
          'other keys are untouched', k)
    check('# a comment' in cfg.read_text(), 'comments are preserved')

    # --- 2. idempotent -------------------------------------------------------
    run(cfg, 'on')
    text = cfg.read_text()
    check(text.count('env.WINEDEBUG') == 1 and text.count('env.MADEIRA_LOG_THROTTLE') == 1,
          'a second on does not duplicate either key', text)
    check(text.count('+syscall') == 1, 'and does not append a second value', text)

    # --- 3. off restores what the user had -----------------------------------
    cfg2 = tmp / 'user.cfg'
    cfg2.write_text("env.WINEDEBUG = err+all,fixme-d3dcompiler\nenv.KEEP = 1\n")
    run(cfg2, 'on')
    check(keys(cfg2).get('env.WINEDEBUG') == '+syscall',
          'on replaces the user value for the duration of the trace', keys(cfg2))
    r = run(cfg2, 'off')
    check(r.returncode == 0, 'off succeeds', r.stderr)
    k2 = keys(cfg2)
    check(k2.get('env.WINEDEBUG') == 'err+all,fixme-d3dcompiler',
          "off restores the user's own WINEDEBUG instead of deleting it", k2)
    check('env.MADEIRA_LOG_THROTTLE' not in k2,
          'off removes the throttle override so later runs get normal logging again', k2)
    check(k2.get('env.KEEP') == '1', 'off leaves unrelated keys alone', k2)

    # --- 4. off with no prior value leaves no trace residue ------------------
    cfg3 = tmp / 'plain.cfg'
    cfg3.write_text("env.X = 1\n")
    run(cfg3, 'on')
    run(cfg3, 'off')
    k3 = keys(cfg3)
    check('env.WINEDEBUG' not in k3 and 'env.MADEIRA_LOG_THROTTLE' not in k3,
          'on then off on a cfg that never had WINEDEBUG leaves neither key behind', k3)
    check(k3.get('env.X') == '1', 'and keeps the rest', k3)

    # --- 5. show reports without writing -------------------------------------
    cfg4 = tmp / 'show.cfg'
    cfg4.write_text("env.WINEDEBUG = err+all\n")
    before = cfg4.read_text()
    r = run(cfg4, 'show')
    check(r.returncode == 0, 'show succeeds', r.stderr)
    check('err+all' in r.stdout, 'show prints the current value', r.stdout)
    check(cfg4.read_text() == before, 'show does not modify the file')

    # --- 6. a similarly named key is not mistaken for the trace key ----------
    # env.WINEDEBUGLOG is a different variable; matching it would delete a key the
    # trace never set.
    cfg5 = tmp / 'prefix.cfg'
    cfg5.write_text("env.WINEDEBUGLOG = 1\n")
    run(cfg5, 'on')
    k5 = keys(cfg5)
    check(k5.get('env.WINEDEBUGLOG') == '1',
          'on does not treat env.WINEDEBUGLOG as env.WINEDEBUG', k5)
    run(cfg5, 'off')
    k5 = keys(cfg5)
    check(k5.get('env.WINEDEBUGLOG') == '1',
          'off does not remove env.WINEDEBUGLOG either', k5)

    # --- 7. bad usage is refused, not guessed --------------------------------
    r = subprocess.run([str(TOOL), 'trace', '--file', str(cfg)], capture_output=True, text=True)
    check(r.returncode != 0, 'an unknown mode exits non-zero rather than editing anything')

print()
if failures:
    print('check-fh6-trace: FAIL (%d)' % len(failures))
    sys.exit(1)
print('PASS: fh6-trace sets the two keys that make the syscall trace work, is idempotent, '
      'restores the user configuration on off, and does not touch similarly named keys')
