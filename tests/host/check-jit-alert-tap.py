#!/usr/bin/env python3
"""The StikDebug JIT alert is tapped at the MEASURED CENTRE of its button, promptly.

Why this file exists. The alert was driven by two scripts holding two different
coordinates. fh6-worldload.sh had the verified centre (863,2430) and a comment saying
the alert button never moves. dev-run-madeira.sh -- the script that actually launches
the game -- tapped (605,2401), which is the OCR box's top-left corner and one pixel
ABOVE its top edge, then broke out of its loop regardless of whether the tap landed.
A miss left the alert up, and the caller then waited 45 s for a library that could not
be drawn, so "JIT is slow" was really "the script tapped the wrong pixel and never
checked". Doing it by hand works first time.

Part A is behavioural: the shared loop is run against a fake device that records every
tap, so the checks assert what WOULD be tapped and how many `see` calls were spent.
Part B is source-level: neither script may reintroduce its own copy or hardcoded point.
"""
from pathlib import Path
import re
import subprocess
import tempfile

root = Path(__file__).resolve().parents[2]
helper = (root / "tools/local/jit-alert.sh").read_text()
launcher = (root / "tools/local/dev-run-madeira.sh").read_text()
worldload = (root / "tools/local/fh6-worldload.sh").read_text()
fails = []


def check(name, ok, detail=""):
    if ok:
        print(f"ok   {name}")
    else:
        fails.append(name)
        print(f"FAIL {name}" + (f"  [{detail}]" if detail else ""))


ALERT = "  603,  2402  [ 521x 57]  Enable and Run Script"
LIBRARY = "  52,   98  [ 190x 49]  Search your library__NL__   221,  541  [ 111x 22]  FORZA"
BLANK = "  52,   98  [ 190x 49]  10:55"

# ---- Part A: run the loop against a fake device -------------------------------
#
# The fake device serves a scripted list of screens: the Nth `see` returns
# screens[N] (the last one repeats). `ps` is driven by a file the harness writes, so a
# test can say "StikDebug is up" or "not up" per poll without pretending to be iOS.
HARNESS = """
set -u
. "$HELPER"
iosdev() {
  case "$1" in
    ps)   n=$(cat "$PSCALL"); n=$((n+1)); echo "$n" > "$PSCALL"
          [ -s "$PSUP" ] && echo "$(cat "$PSUP")" ;;
    see)  n=$(cat "$SEECALL"); n=$((n+1)); echo "$n" > "$SEECALL"
          i=$((n-1))
          total=$(wc -l < "$SCREENS" | tr -d ' ')
          [ "$i" -ge "$total" ] && i=$((total-1))
          sed -n "$((i+1))p" "$SCREENS" | sed 's/\\\\n/\\n/g; s/__NL__/\\n/g' ;;
    tap)  echo "$2 $3" >> "$TAPS" ;;
  esac
}
press_enable_and_run "${DEADLINE:-12}"
echo "RC=$?"
"""


def run_case(screens, stik_up=True, deadline=12):
    d = Path(tempfile.mkdtemp())
    (d / "screens").write_text("\n".join(s.replace("\n", "__NL__").strip() for s in screens) + "\n")
    for name, val in (("psup", "1" if stik_up else ""), ("pscall", "0"),
                      ("seecall", "0"), ("taps", "")):
        (d / name).write_text(val)
    env = {"HELPER": str(root / "tools/local/jit-alert.sh"),
           "SCREENS": str(d / "screens"), "PSUP": str(d / "psup"), "PSCALL": str(d / "pscall"),
           "SEECALL": str(d / "seecall"), "TAPS": str(d / "taps"), "DEADLINE": str(deadline),
           "JIT_BTN_FILE": str(d / "btn"), "PATH": "/usr/bin:/bin"}
    sh = subprocess.run(["bash", "-c", HARNESS], capture_output=True, text=True, env=env, timeout=90)
    taps = [l.strip() for l in (d / "taps").read_text().splitlines() if l.strip()]
    rc = re.search(r"RC=(\d+)", sh.stdout)
    sees = int((d / "seecall").read_text().strip() or 0)
    return (int(rc.group(1)) if rc else None), taps, sees, sh.stdout + sh.stderr


# +---------------------------------------------------------------+
# | b  o x:  x 603..1124, y 2402..2459  -> centre (863, 2430)      |
# +---------------------------------------------------------------+
centre = (863, 2430)

rc, taps, sees, out = run_case([ALERT, LIBRARY])
check("alert is tapped", len(taps) >= 1, f"taps={taps}")
check("tap lands on the button CENTRE, not its corner",
      taps[:1] == [f"{centre[0]} {centre[1]}"], f"tapped {taps[:1]}")
check("the old corner point is not used", "605 2401" not in " ".join(taps), f"{taps}")
check("dismissal returns 0", rc == 0, f"rc={rc}")
check("one tap is enough when it lands", len(taps) == 1, f"taps={taps}")

# The alert is on screen but StikDebug does not appear in ps (name mismatch, or the
# attach is late). The loop must not spin forever without ever looking.
rc, taps, sees, out = run_case([ALERT, LIBRARY], stik_up=False)
check("a missing `ps` name still results in a tap on the alert", len(taps) >= 1,
      f"taps={taps}, sees={sees}")

# A missed first tap: the alert is still up on the next look, so a second tap must
# follow -- the old loop tapped once, broke, and left the alert up forever.
rc, taps, sees, out = run_case([ALERT, ALERT, LIBRARY])
check("a missed tap is retried", len(taps) >= 2, f"taps={taps}")
check("the retry still uses the centre", all(t == f"{centre[0]} {centre[1]}" for t in taps),
      f"{taps}")

# Madeira came up with no alert at all: JIT was not engaged, and that is exit 3 --
# distinct from "timed out", because the two need different words to the operator.
rc, taps, sees, out = run_case([LIBRARY])
check("library with no alert returns 3 (JIT not engaged)", rc == 3, f"rc={rc}")
check("...and taps nothing", taps == [], f"tapped {taps}")

# A blank screen never becomes an alert: time out, do not tap.
rc, taps, sees, out = run_case([BLANK], deadline=3)
check("a screen with no alert times out", rc == 1, f"rc={rc}")
check("...without tapping anything", taps == [], f"tapped {taps}")

# Cost bound. The old launch path spent a 1.5 s `see` per iteration and then up to 20
# more. The fast path must spend at most a couple of looks on a normal launch.
rc, taps, sees, out = run_case([ALERT, LIBRARY])
check("a normal launch costs at most 2 looks", sees <= 2, f"{sees} sees")

# ---- Part B: no second implementation, no hardcoded point ---------------------
for name, text in (("dev-run-madeira.sh", launcher), ("fh6-worldload.sh", worldload)):
    check(f"{name} uses the shared helper", "jit-alert.sh" in text)
    check(f"{name} calls press_enable_and_run", "press_enable_and_run" in text)
    own = re.findall(r"^\s*([a-z_]*enable[a-z_]*)\s*\(\)", text, re.M)
    check(f"{name} defines no second alert loop", not own, f"{own}")
    hard = re.findall(r"iosdev tap (\d{3,4}) (\d{3,4})", text)
    bad = [t for t in hard if t == ("605", "2401")]
    check(f"{name} does not contain the corner point", not bad, f"{bad}")

check("the centre is the helper's documented default",
      "863 2430" in helper, "JIT_BTN_DEFAULT")
check("the helper measures the box before tapping",
      "mad_ocr_centre" in helper and "Enable and Run Script" in helper)

print()
if fails:
    print(f"{len(fails)} failed: " + ", ".join(fails))
    raise SystemExit(1)
print("all JIT-alert checks passed")
