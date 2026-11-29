#!/usr/bin/env python3
"""dev-run-fh6.sh launches FH6 with PINNED taps, never by searching the library.

Why this file exists. The run script once located the FH6 row by OCR and, when the
exact string "Forza Horizon 6" was not on screen, swiped down before swiping back up.
On 2026-11-29 that fired on a perfectly good library -- the OCR carried the "FORZA"
wordmark but not the title line -- so it scrolled twice into the store and then
aborted with "no FH6 row on screen" while the cell was visible. fh6-worldload.sh
already pins the verified coordinates and says not to modify them; the run script had
grown its own moving locator beside that rule.

The checks are source-level and behavioural:
  A. the two scripts agree on the pinned coordinates;
  B. no swipe/scroll of the library survives in dev-run-fh6.sh;
  C. the guard block, extracted from the script, refuses to tap on screens that are
     not the library, and accepts the library screen the device actually produces.
"""
from pathlib import Path
import re
import subprocess
import tempfile

root = Path(__file__).resolve().parents[2]
run = (root / "tools/local/dev-run-fh6.sh").read_text()
world = (root / "tools/local/fh6-worldload.sh").read_text()
fails = []


def check(name, ok, detail=""):
    if ok:
        print(f"ok   {name}")
    else:
        fails.append(name)
        print(f"FAIL {name}" + (f"  [{detail}]" if detail else ""))


# ---- A. one pair of coordinates, shared with the script that verified them
# `[ \t]*` rather than `\s*`: \s already matches the newline, and `\s*\n` then
# demands a second one, which silently finds nothing.
cell = re.search(r'Tapping verified FH6 cell at \((\d+),(\d+)\)"[ \t]*\n[ \t]*iosdev tap', world)
play = re.search(r'Tapping verified FH6 Play control at \((\d+),(\d+)\)"[ \t]*\n[ \t]*iosdev tap', world)
check("worldload pins a cell tap", cell is not None)
check("worldload pins a play tap", play is not None)
check("run script declares FH6_CELL_X/Y", "FH6_CELL_X=" in run and "FH6_CELL_Y=" in run)
if cell:
    check("cell coordinates match fh6-worldload.sh",
          f"FH6_CELL_X={cell.group(1)} FH6_CELL_Y={cell.group(2)}" in run,
          f"worldload taps {cell.group(1)},{cell.group(2)}")
if play:
    check("play coordinates match fh6-worldload.sh",
          f"FH6_PLAY_X={play.group(1)} FH6_PLAY_Y={play.group(2)}" in run,
          f"worldload taps {play.group(1)},{play.group(2)}")

# ---- B. the locator that destroys what it looks for is gone
for gone in ["scroll_down", "scroll_up", "try_find", "tap_ocr", "_is_landscape"]:
    check(f"no {gone}() left in the run script", gone not in run)
check("no iosdev swipe in the run script", "iosdev swipe" not in run.split("# Tap the A button")[0],
      "a swipe before the A-button helper means the library is being scrolled")
# The pinned block must sit before the waiting step, i.e. it is still the launch path.
check("pinned block precedes the wait", run.index("FH6_CELL_X=") < run.index('echo "== waiting'))

# ---- C. behaviour: run the extracted guard against synthetic screens
#
# The slice starts at the coordinate assignments, not at the echo: starting at the
# echo left FH6_CELL_X empty and made every tap land on nothing, which looked like a
# guard failure when it was a check failure.
guard_start = run.index("FH6_CELL_X=")
guard_end = run.index("# Tap the A button")
guard = run[guard_start:guard_end]

LIBRARY = """  Search your library
   221,  541  [ 111x 22]  FORZA
"""
# What the device actually showed on 2026-11-29 while the title line was missing.
STORE = """  1044,   66  [  27x 24]  =
   476,  545  [ 108x 12]  REMASTEREO
  1035,  408  [ 129x 21]  \u2022 Workshop
"""
DETAILS = """  Game details
   280,  610  [  90x 30]  play
   120,   80  [ 300x 24]  Forza Horizon 6
"""
NOJIT = "This run started without a debugger attached\n  179,  408  [ 147x 30]  Steam 2\n"


def run_guard(screen, after=None):
    """Run the guard with `screen` up, and `after` once a tap has been sent.

    `see` is a counter: the first look sees the launch screen, later looks see what
    that launch produced. Without this the guard would re-read the library after the
    cell tap and abort, which is not what the device does.
    """
    files = []
    for body_text in (screen, after if after is not None else screen):
        f = tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False)
        f.write(body_text)
        f.close()
        files.append(f.name)
    # the counter lives in a FILE because `s=$(see)` runs in a subshell and an
    # in-shell counter would reset to 1 on every look
    count = tempfile.NamedTemporaryFile("w", suffix=".n", delete=False).name
    looks = ('_n=0\n'
             'see() { local n; n=$(cat "$COUNT" 2>/dev/null || echo 0); n=$((n+1)); '
             'echo "$n" > "$COUNT"; '
             'if [ "$n" -ge 2 ]; then cat "$SCREEN2"; else cat "$SCREEN"; fi; }\n')
    # `iosdev tap` becomes a recorder so the check observes what WOULD have been tapped.
    h = looks + guard.replace("iosdev tap ", "echo TAP ").replace("sleep 3", ":")
    sh = subprocess.run(["bash", "-c", h + "\necho EXIT 0\n"], capture_output=True, text=True,
                        env={"SCREEN": files[0], "SCREEN2": files[1], "COUNT": count,
                             "PATH": "/usr/bin:/bin:/usr/sbin:/sbin"}, timeout=60)
    for p in files + [count]:
        Path(p).unlink(missing_ok=True)
    taps = [(int(a), int(b)) for a, b in re.findall(r"^TAP (\d+) (\d+)$", sh.stdout, re.M)]
    return taps, sh.returncode, sh.stdout + sh.stderr


taps, rc, out = run_guard(LIBRARY, DETAILS)
check("library screen taps the pinned cell", taps[:1] == [(221, 500)], f"tapped {taps}")
check("...then the pinned Play", taps[1:2] == [(280, 610)], f"tapped {taps}")
check("...and nothing else", len(taps) == 2, f"tapped {taps}")
check("library screen succeeds", rc == 0, f"exit {rc}")

taps, rc, out = run_guard(STORE)
check("store screen sends NO tap", taps == [], f"tapped {taps}")
check("store screen exits 2", rc == 2, f"exit {rc}")
check("store screen names the missing evidence", "FORZA tile not confirmed" in out)

# The library header WITHOUT the tile: a library that is still loading, or a search
# result page. Only the FORZA clause rejects this one, so it is the screen that pins
# that clause -- without it a tap lands on blank space.
taps, rc, out = run_guard("  Search your library\n  120,  300  [ 900x 60]  \n")
check("library header without the FORZA tile sends NO tap", taps == [], f"tapped {taps}")
check("library header without the tile exits 2", rc == 2, f"exit {rc}")

taps, rc, out = run_guard(DETAILS)
check("details screen goes straight to Play", taps == [(280, 610)], f"tapped {taps}")
check("details screen never re-taps the cell", (221, 500) not in taps)

taps, rc, out = run_guard(NOJIT)
check("JIT-unavailable screen sends NO tap", taps == [], f"tapped {taps}")
check("JIT-unavailable screen exits 3", rc == 3, f"exit {rc}")

# A details sheet with no Play control must not be tapped either.
taps, rc, out = run_guard(DETAILS.replace("  play\n", ""))
check("details sheet without Play sends NO tap", taps == [], f"tapped {taps}")
check("details sheet without Play exits 2", rc == 2, f"exit {rc}")

print()
if fails:
    print(f"{len(fails)} failed: " + ", ".join(fails))
    raise SystemExit(1)
print("all pinned-tap checks passed")
