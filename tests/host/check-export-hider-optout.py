#!/usr/bin/env python3
"""The export rename is off by default, and turning it on must be visible.

Background. `tools/wcp/hide-wine-exports.py` renames two kernel32 exports that
Windows does not have:

    wine_get_unix_file_name -> xine_get_unix_file_name
    wine_get_dos_file_name  -> xine_get_dos_file_name

It was applied by every packaging and push path, so no shipped kernel32 exported
the real names. The rationale was a hash probe: the protector looks for
0xb2dc38a8e4baecd (FNV-1a of `wine_get_unix_file_name`) across module export
tables and branches at image+0x53caedb.

A device A/B on 2026-11-21 00:30 measured what that rename actually does, with
nothing else changed:

    hidden    [veh-add] zero lines for the whole session; [veh-chain] EMPTY;
              the only installed filter is the MSVC CRT's own C++ filter
    visible   [veh-add] enter #1 func=00000001453CD858 module=forzahorizon6.exe
              via=EC, and the chain holds that handler

So hiding the marker suppressed the protector's handler installation entirely --
it did not make the decryptor decline, it made it never exist. Both working
references (CrossOver 26.3 x86-64, DroidDeck) run real Wine and report the name
present, so keeping it is also the fidelity-correct choice: it makes this port
look like the stack it actually is.

This test pins, in order:

  * the DEFAULT keeps the real names (the rename is now opt-in);
  * MADEIRA_HIDE_WINE_EXPORTS=1 really renames, verified by running the tool
    rather than by grepping it, and says so, because a silently different export
    table is how a pushed component looks like it failed;
  * only an explicit truthy value enables the rename -- unset/0/false/no/off all
    keep the names, because a half-parsed switch is how a change that is
    "off" ships anyway;
  * the switch is interpreted in exactly one place;
  * every packaging and push path still calls the tool, so the revert stays one
    variable away and the tool cannot silently stop being wired in;
  * the push path does not discard the tool's stderr, which is the only record
    that a pushed DLL differs from a stock build.
"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HIDER = ROOT / "tools/wcp/hide-wine-exports.py"
PUSH = ROOT / "tools/wcp/push-wine-to-device.sh"
PACKAGE = ROOT / "tools/build/package-ipa.sh"
RUNTIME = ROOT / "tools/build/build-runtime-component.sh"

failures = []


def check(cond, msg):
    if not cond:
        failures.append(msg)


NEEDLES = b"wine_get_unix_file_name\0wine_get_dos_file_name\0"
SWITCH = "MADEIRA_HIDE_WINE_EXPORTS"


def run_hider(path: Path, env_extra: dict) -> tuple[int, str]:
    env = {k: v for k, v in os.environ.items() if k != SWITCH}
    env.update(env_extra)
    p = subprocess.run([sys.executable, str(HIDER), str(path)],
                       capture_output=True, text=True, env=env)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def make_dll(dir: Path, name: str) -> Path:
    p = dir / name
    p.write_bytes(b"MZ" + b"\0" * 64 + NEEDLES + b"\0" * 64)
    return p


# 1. Default: the real names survive. This is the behaviour the device A/B
#    showed is required for handler registration to happen at all.
with tempfile.TemporaryDirectory() as td:
    f = make_dll(Path(td), "kernel32.dll")
    rc, out = run_hider(f, {})
    body = f.read_bytes()
    check(rc == 0, "the tool must exit 0 by default")
    check(b"wine_get_unix_file_name" in body,
          "by default wine_get_unix_file_name must stay exported: hiding it "
          "suppressed [veh-add] entirely (device A/B 2026-11-21 00:30)")
    check(b"wine_get_dos_file_name" in body, "by default the dos sibling must stay too")
    check(b"xine_get_unix_file_name" not in body, "the default must not rename")
    check(SWITCH in out,
          "the default run must name the switch that restores the old rename")

# 2. The opt-in still renames, and says so.
with tempfile.TemporaryDirectory() as td:
    f = make_dll(Path(td), "kernel32.dll")
    rc, out = run_hider(f, {SWITCH: "1"})
    body = f.read_bytes()
    check(rc == 0, "the opt-in must exit 0")
    check(b"xine_get_unix_file_name" in body and b"wine_get_unix_file_name" not in body,
          "%s=1 must still rename, so the old behaviour is one variable away" % SWITCH)
    check(b"xine_get_dos_file_name" in body, "%s=1 must rename the dos sibling too" % SWITCH)

# 3. Falsy spellings must not rename.
for falsy in ("0", "false", "no", "off", ""):
    with tempfile.TemporaryDirectory() as td:
        f = make_dll(Path(td), "kernel32.dll")
        run_hider(f, {SWITCH: falsy})
        check(b"wine_get_unix_file_name" in f.read_bytes(),
              "%s=%r must keep the names (only 1/true/yes renames)" % (SWITCH, falsy))

# 4. One definition: no caller reads the variable itself. Naming it in a comment
#    is documentation and is expected; *parsing* it in a second place is what
#    makes two paths disagree.
READS = (
    "${MADEIRA_HIDE_WINE_EXPORTS",
    "$MADEIRA_HIDE_WINE_EXPORTS",
    "os.environ.get('MADEIRA_HIDE",
    'os.environ["MADEIRA_HIDE',
    "getenv('MADEIRA_HIDE",
    'getenv("MADEIRA_HIDE',
)
hider_src = HIDER.read_text(errors="replace")
check("def hide_requested" in hider_src,
      "the tool must own the env-var interpretation in hide_requested()")
for caller in (PUSH, PACKAGE, RUNTIME):
    if not caller.exists():
        continue
    src = caller.read_text(errors="replace")
    check(not any(r in src for r in READS),
          "%s must not read %s itself; the tool owns that so every path agrees"
          % (caller.name, SWITCH))

# 5. The wiring stays, so the behaviour is reachable from every channel.
for caller in (PUSH, PACKAGE, RUNTIME):
    if not caller.exists():
        continue
    check("hide-wine-exports.py" in caller.read_text(errors="replace"),
          "%s must keep calling hide-wine-exports.py" % caller.name)

# 6. The push path must not swallow the tool's explanation.
if PUSH.exists():
    push_src = PUSH.read_text(errors="replace")
    check('python3 "$HIDE" "$dll" >/dev/null 2>&1' not in push_src,
          "push-wine-to-device.sh must not discard the tool's stderr: that line "
          "is the only record of which export table was pushed")
    check('python3 "$HIDE" "$dll" >/dev/null' in push_src,
          "push-wine-to-device.sh must still invoke the tool")

if failures:
    print("check-export-hider-optout: FAIL")
    for f in failures:
        print("  -", f)
    sys.exit(1)

print("check-export-hider-optout: PASS")
