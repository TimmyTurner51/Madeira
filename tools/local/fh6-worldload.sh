#!/bin/bash
# Drive FH6 from Madeira's library screen through Start Game -> Main Menu -> World Load.
# Uses `iosdev see` + `iosdev tap-text` (OCR, zero image tokens) and `tools/local/afc-pull.py` (1.6s live log pull).
set -u
cd "$(dirname "$0")/../.." || exit 1

MON_SECS=200
OUT_LOG=/tmp/fh6-worldload.log
OUT_SHOT=/tmp/fh6-worldload.png
BOOT_MADEIRA=0
ALREADY_LAUNCHED=0
while [ $# -gt 0 ]; do
  case "$1" in
    --monitor-secs) MON_SECS="${2:-200}"; shift 2 ;;
    --out-log) OUT_LOG="${2:-/tmp/fh6-worldload.log}"; shift 2 ;;
    --out-shot) OUT_SHOT="${2:-/tmp/fh6-worldload.png}"; shift 2 ;;
    --boot-madeira) BOOT_MADEIRA=1; shift ;;
    --already-launched) ALREADY_LAUNCHED=1; shift ;;
    *) shift ;;
  esac
done

DEV=FF8A07FC-C3F5-5B9F-9EA6-B2CB521E6B25
LC_BUNDLE=com.kdt.livecontainer.4CDWTGR84Z
GUEST=Documents/Data/Application/EDAFB512-48D7-4839-98DA-E66816D6174E/Documents
PY="$HOME/Library/Application Support/pipx/venvs/pymobiledevice3/bin/python"

pull_log() { "$PY" tools/local/afc-pull.py "$GUEST/madeira-log.txt" "$1" >/dev/null 2>&1; }

# Convert landscape `iosdev see` OCR match (1206x555) to portrait HID (1206x2622, rot270) and tap
tap_ocr() {
  local pat="$1" dy="${2:-0}" line xl yl px py
  line=$(iosdev see 2>/dev/null | rg -i "$pat" | head -n 1 || true)
  [ -z "$line" ] && { echo "tap_ocr: '$pat' not found"; return 1; }
  xl=$(echo "$line" | awk -F'[, ]+' '{print $2}')
  yl=$(echo "$line" | awk -F'[, ]+' '{print $3}')
  yl=$((yl + dy))
  px=$(awk -v y="$yl" 'BEGIN{printf "%d", (1 - y/555.0)*1206}')
  py=$(awk -v x="$xl" 'BEGIN{printf "%d", (x/1206.0)*2622}')
  echo "tap_ocr '$pat': land=($xl,$yl) -> hid=($px,$py)"
  iosdev tap "$px" "$py" >/dev/null
}

# --- Honest screen classification ---------------------------------------------
# The loops below used to recognise only a handful of exact phrases and print
# "booting..." for anything else. On 2026-11-28 the game sat on FH6's health /
# seizure warning for 87+ s while the script happily logged "booting...": the
# game HAD booted. Classify the screen once, in one place, so the log says what
# is actually on the display.
#
# States: homescreen library details warning startgame cloudsync menu world unknown
screen_state() {   # $1 = OCR text
  local t="$1"
  echo "$t" | rg -qi 'Bedtime|FaceTime|Weather|Find My|GarageBand|TestFlight' && { echo homescreen; return; }
  echo "$t" | rg -qi 'Search your library' && { echo library; return; }
  echo "$t" | rg -qi 'Game details' && { echo details; return; }

  # FH6's save-slot chooser (Local Save / Cloud Save / Play Offline) also lists
  # save metadata, including "Horizon Festival Progress". Check it BEFORE world.
  if echo "$t" | rg -qi 'Local Save|Play Offline' && echo "$t" | rg -qi 'Cloud Save'; then
    echo saveselect; return
  fi

  # FH6's first screen: a page of health/legal text with a single START button.
  # It is static, so it also looks like a frozen frame -- the stall counter is
  # what separates "waiting for START" from "renderer wedged".
  if echo "$t" | rg -qi 'START' && echo "$t" | rg -qi 'seizur|seiur|epilep|eplepsy|photosens|Cultural Affairs'; then
    echo warning; return
  fi
  echo "$t" | rg -qi 'Start Game' && { echo startgame; return; }
  echo "$t" | rg -qi 'Stop Sync & Continue|Yes, Stop Sync' && { echo cloudsync; return; }
  echo "$t" | rg -qi 'Continue' && echo "$t" | rg -qi 'Options|Sign Out' && { echo menu; return; }

  # GAMEPLAY requires a real SPEED VALUE, not the word "Horizon".
  # 2026-11-28: the old test was 'KM/H|MPH|HORIZON OUTPOST|FREE ROAM|FESTIVAL',
  # which the save-select screen satisfied via "Horizon Festival Progress: 1,355".
  # The script then announced "LIVE 3D GAMEPLAY DETECTED" while the game sat on a
  # save chooser. Require digits glued to the unit.
  if echo "$t" | rg -qi '[0-9]{2,4} ?(km/h|kph|mph)'; then
    echo world; return
  fi
  echo unknown
}

# Madeira's own overlay draws the seconds since the last presented frame as a
# bare "NNs". Empty when the overlay is not on screen.
hud_stall() { echo "$1" | rg -o '[0-9]{1,5}s$' | rg -o '[0-9]+' | sort -n | tail -n 1; }

# In-world speed, only when the value and unit are on the same OCR line.
hud_speed() { echo "$1" | rg -oi '[0-9]{2,4} ?(km/h|kph|mph)' | head -n 1; }

# Thermal / core-class state. THIS IS NOT OPTIONAL CONTEXT.
# 2026-11-29: the game dropped from 52 fps to 14 fps in the garage and every
# early reading blamed the software. The log said:
#     [thermal] fair -> serious at 60 FPS
# and from that instant [xp] lines went from "P=302 E=9 ... 3.60 GHz" (P-cores)
# to "P=0 E=829 ... 1.50 GHz" (E-cores only, 4341 later lines all P=0).
# iOS parks the P-cores at thermal pressure "serious"; the GPU slows ~7x too
# (gpu 3.6ms -> 25-34ms). So a sudden fps cliff with P=0 is the DEVICE, not us.
# Report it next to fps so a throttle is never mistaken for a regression.
THERMAL_FILE=/tmp/fh6-thermal.txt
thermal_state() {   # reads the newest thermal line from the pulled log
  rg -o '\[thermal\][^\]]*' "$1" 2>/dev/null | tail -n 1 | sed 's/^\[thermal\] //' || true
}
# P/E split from the newest [xp] line; echoes "P<n> E<n>" or empty.
core_split() {
  rg -o 'P=[0-9]+ E=[0-9]+ run=[0-9]+' "$1" 2>/dev/null | tail -n 1 || true
}

# --- On-screen controller -----------------------------------------------------
# FH6 in this session is bound to Madeira's ON-SCREEN TOUCH CONTROLLER, not to
# keyboard or to taps on the game's own text. Tapping a rendered label such as
# "Play Offline" does nothing: the game only accepts pad input, which the overlay
# synthesises from touches on its buttons. (Keyboard hints like "Enter Select"
# appear only because the last input was a key -- they do not mean keys work.)
#
# The overlay's layout is the source of truth and its controls are drawn as
# glyphs, so OCR cannot see them. Documents/madeira-controls.json has each
# control's normalised position; the builtin Xbox layout is 18 controls:
#   LS RS LT LB RB RT D up/left/right/down Y X B A View Menu L3 R3
#
# Orientation: the game runs landscape (rot270, logical 1206x555) while HID taps
# are portrait 1206x2622, so  px=(1-ny)*1206  and  py=nx*2622.
# Verified 2026-11-28 against OCR: SELECT->View, START->Menu, L3, R3, LT/LB/RT/RB
# all landed within 3 px of their drawn labels.
PAD_TABLE=/tmp/fh6-pad.txt
PAD_JSON=/tmp/fh6-controls.json

pad_refresh() {   # pull the layout and build "NAME px py" lines
  "$PY" tools/local/afc-pull.py "$GUEST/madeira-controls.json" "$PAD_JSON" >/dev/null 2>&1 || return 1
  [ -s "$PAD_JSON" ] || return 1
  "$PY" - "$PAD_JSON" > "$PAD_TABLE" <<'PYEOF' || return 1
import json,sys
d=json.load(open(sys.argv[1]))
for c in d.get("controls",[]):
    nx,ny=c.get("nx"),c.get("ny")
    if nx is None or ny is None: continue
    pad=(c.get("action") or {}).get("pad") or {}
    name=pad.get("_0")
    if not name: continue
    name={"D\u2191":"UP","D\u2193":"DOWN","D\u2190":"LEFT","D\u2192":"RIGHT"}.get(name,name)
    print("%s %d %d" % (name, round((1-ny)*1206), round(nx*2622)))
PYEOF
  [ -s "$PAD_TABLE" ]
}

# pad NAME [NAME...] -- press on-screen controller buttons, one tap each.
pad() {
  local name line px py rc=0
  [ -s "$PAD_TABLE" ] || pad_refresh || { echo "pad: no layout available"; return 1; }
  for name in "$@"; do
    line=$(rg -i "^${name} " "$PAD_TABLE" | head -n 1 || true)
    if [ -z "$line" ]; then
      echo "pad: unknown control '$name' (have: $(awk '{printf "%s ",$1}' "$PAD_TABLE"))"
      rc=1; continue
    fi
    px=$(echo "$line" | awk '{print $2}'); py=$(echo "$line" | awk '{print $3}')
    echo "pad: tap $name at ($px,$py)"
    iosdev tap "$px" "$py" >/dev/null 2>&1 || rc=1
    sleep 0.5
  done
  return $rc
}

# Navigate a vertical menu with the pad, then confirm with A.
pad_menu() {   # $1 = number of DOWN presses, rest ignored
  local n="$1" i
  for i in $(seq 1 "$n"); do pad DOWN >/dev/null || return 1; done
  pad A
}

# FH6's save chooser offers Local Save / Cloud Save / Play Offline.
# Only "Play Offline" is non-destructive: it neither uploads the device save nor
# downloads the cloud one. NEVER auto-pick Local or Cloud Save -- either can
# overwrite the other copy. If Play Offline is not on screen, stop and say so.
dismiss_save_chooser() {
  local txt
  txt=$(iosdev see 2>/dev/null || true)
  if ! echo "$txt" | rg -qi 'Play Offline'; then
    echo "SAVE CHOOSER: 'Play Offline' not visible — refusing to auto-pick Local/Cloud Save (could overwrite a save). Stopping."
    return 1
  fi
  # The game's own hint on this screen is "(B) Play Offline", so B is the
  # non-destructive choice: it loads the local save and states "will not be
  # synced to the Cloud". Tapping the "Play Offline" TEXT does nothing -- the
  # game only takes pad input from the on-screen controller.
  echo "save chooser -> pad B (Play Offline: local save, no cloud sync)"
  pad B || return 1
  sleep 5
  # The chooser then shows a "Continuing With Local Save" confirmation.
  if iosdev see 2>/dev/null | rg -qi 'Continuing With Local Save'; then
    echo "save chooser -> pad A (Continue)"
    pad A || true
    sleep 6
  fi
  return 0
}

# --- StikDebug's "Enable and Run Script" alert ---------------------------------
# MEASURED COSTS ON THIS DEVICE (2026-11-28): `iosdev tap` 2.0 s, `iosdev see`
# 1.5 s, `iosdev ps` 0.85 s. The old code waited for the alert with
# `see` (1.5 s) inside a `sleep 3` loop and then called `tap-text`, which runs
# ANOTHER `see` before tapping: up to ~8 s between the alert appearing and the
# tap landing. That is the delay that made JIT feel broken -- while the alert is
# up the whole boot is frozen, and a miss costs a 40-92 s breakpoint stall.
#
# The alert is StikDebug's own, its button never moves, and StikDebug's process
# appearing is a cheap precise signal. So: poll `ps StikDebug` with no sleep, and
# blind-tap the button. No OCR on the fast path at all.
#
# Coordinates are PORTRAIT device pixels (1206x2622) as `iosdev see` reports
# them for a system alert -- do NOT pass these through tap_ocr, which rotates
# landscape in-game coordinates. Verified 2026-11-28: OCR box
# "603,2402 [521x57] Enable and Run Script" -> centre (863,2430); a single blind
# tap there dismissed the alert and brought up Madeira's library.
# Last measured button centre, reused so a retry costs one tap and no OCR.
JIT_BTN_CACHE=""
STIK_NAME=StikDebug

# NOTE: `iosdev ps` matches the PROCESS NAME only -- passing the bundle id
# (com.stik.stikdebug.4CDWTGR84Z) always matches nothing. Found the hard way
# 2026-11-28: the fast path below silently never fired and every boot fell back
# to the slow OCR tap.
stik_up() { [ -n "$(iosdev ps "$STIK_NAME" 2>/dev/null | tr -d '[:space:]')" ]; }

# Centre of an `iosdev see` line, in tap coordinates. Echoes "px py".
#
# The alert is a SYSTEM alert, so it is drawn in whatever orientation the device
# is in: `iosdev see` reports portrait (up to 1206x2622) when upright, and the
# landscape 1206x555 grid after a game/dock session leaves it sideways. Those
# need different maps. A single hardcoded portrait point is NOT safe -- measured
# 2026-11-28: two blind taps at the portrait centre were absorbed, and only the
# measured tap landed. So the point is measured, then reused for retries.
mad_ocr_centre() {
  local xl yl box w h px py
  xl=$(echo "$1" | awk '{print $1}' | tr -d ',')
  yl=$(echo "$1" | awk '{print $2}' | tr -d ',')
  # `iosdev see` prints the box as "[ 521x 57]" -- with spaces. A regex without
  # \s* silently yields w=h=0 and the tap lands on the box's top-left corner.
  box=$(echo "$1" | rg -o '\[\s*[0-9]+\s*x\s*[0-9]+\s*\]' || true)
  w=$(echo "$box" | rg -o '[0-9]+' | head -n 1); w=${w:-0}
  h=$(echo "$box" | rg -o '[0-9]+' | tail -n 1); h=${h:-0}
  if [ "${yl:-9999}" -le 600 ] 2>/dev/null; then
    # landscape 1206x555 -> portrait HID 1206x2622, rot270 (same map as tap_ocr)
    px=$(awk -v y="$((yl + h/2))" 'BEGIN{printf "%d", (1 - y/555.0)*1206}')
    py=$(awk -v x="$((xl + w/2))" 'BEGIN{printf "%d", (x/1206.0)*2622}')
  else
    px=$((xl + w/2)); py=$((yl + h/2))
  fi
  echo "$px $py"
}

# Where the last good button point is kept, so the NEXT boot can tap blind and
# skip the 1.5 s locate pass entirely.
JIT_BTN_FILE=/tmp/fh6-jit-button.txt
[ -z "$JIT_BTN_CACHE" ] && [ -f "$JIT_BTN_FILE" ] && JIT_BTN_CACHE=$(cat "$JIT_BTN_FILE" 2>/dev/null || true)

# Returns 0 once the alert is gone. Absence of the alert in the OCR text AFTER a
# tap is success -- requiring the library to be drawn instead wasted ~20 s of
# "not drawn yet" retries on a tap that had actually landed (2026-11-28).
press_enable_and_run() {
  local i txt line
  txt=$(iosdev see 2>/dev/null || true)
  for i in 1 2 3; do
    line=$(echo "$txt" | rg -i 'Enable and Run Script' | head -n 1 || true)
    if [ -z "$line" ]; then
      echo "StikDebug alert gone"
      return 0
    fi
    if [ -z "$JIT_BTN_CACHE" ]; then
      JIT_BTN_CACHE=$(mad_ocr_centre "$line")
      echo "StikDebug alert located -> tap point ($JIT_BTN_CACHE)"
    fi
    echo "StikDebug alert -> tap Enable and Run Script at ($JIT_BTN_CACHE) [try $i]"
    # shellcheck disable=SC2086
    iosdev tap $JIT_BTN_CACHE >/dev/null 2>&1 || true
    txt=$(iosdev see 2>/dev/null || true)
    if echo "$txt" | rg -qi 'Enable and Run Script'; then
      # Missed: drop the cached point and re-measure, the layout may differ.
      JIT_BTN_CACHE=$(mad_ocr_centre "$(echo "$txt" | rg -i 'Enable and Run Script' | head -n 1)")
    else
      echo "$JIT_BTN_CACHE" > "$JIT_BTN_FILE" 2>/dev/null || true
      echo "StikDebug alert dismissed"
      return 0
    fi
  done
  return 1
}

# 0. Optionally boot LiveContainer -> Madeira + verify JIT pool >= 700 MB
if [ "$BOOT_MADEIRA" -eq 1 ]; then
  echo "=== 0. Boot LiveContainer -> Madeira + StikDebug JIT ==="
  for attempt in 1 2 3; do
    if ! iosdev ps LiveContainer 2>/dev/null | rg -q '[0-9]'; then
      iosdev launch "$LC_BUNDLE" >/dev/null 2>&1 &
      LPID=$!
      sleep 6
      kill -0 "$LPID" 2>/dev/null && kill -9 "$LPID" 2>/dev/null || true
    fi
    STIK_WAS_UP=0
    RAN=0
    for w in $(seq 1 12); do
      # Only ONE thing is worth reacting to at a time. Interleaving the cheap
      # `ps` (0.85 s) with a 1.5 s OCR meant the alert could sit on screen for a
      # whole OCR pass before anyone looked at it -- that is the lag the user was
      # hitting. So: get Run tapped, then poll `ps` and nothing else.
      if stik_up && [ "$STIK_WAS_UP" -eq 0 ]; then
        STIK_WAS_UP=1
        if press_enable_and_run; then
          echo "JIT requested; letting Madeira come up"
          sleep 3
        else
          echo "StikDebug alert did not dismiss after 3 tries; retrying on the next pass"
        fi
        continue
      fi
      stik_up || STIK_WAS_UP=0
      if [ "$RAN" -eq 1 ]; then
        # Run has been tapped: poll the cheap signal until StikDebug shows up.
        # No OCR here at all -- that is the whole point.
        sleep 0.2
        continue
      fi
      TXT=$(iosdev see 2>/dev/null || true)
      if echo "$TXT" | rg -qi 'FORZA|Game details|Library'; then
        echo "Madeira UI ready (attempt $attempt)"
        break
      fi
      if echo "$TXT" | rg -qi 'My Apps'; then
        MLINE=$(echo "$TXT" | rg '  Madeira$' | head -n 1 || true)
        if [ -z "$MLINE" ]; then
          echo "LiveContainer My Apps -> scrolling for Madeira"
          iosdev swipe 600 2000 600 600 >/dev/null 2>&1 || true
          sleep 1
          continue
        fi
        MY=$(echo "$MLINE" | awk -F'[, ]+' '{print $3}')
        echo "LiveContainer found Madeira at y=$MY -> tapping Run at (1006,$((MY+40)))"
        iosdev tap 1006 $((MY + 40)) >/dev/null 2>&1 || true
        RAN=1
        continue
      fi
      sleep 1
    done
    TXT=$(iosdev see 2>/dev/null || true)
    if echo "$TXT" | rg -qi 'FORZA|Game details|Library'; then
      pull_log /tmp/fh6-boot-check.log
      POOL_LINE=$(rg 'pool-split|Allocating [0-9]+MB JIT pool|jit-debugger\] attached|JIT pool =' /tmp/fh6-boot-check.log | tail -n 3 || true)
      echo "$POOL_LINE"
      # The log says "Allocating 896MB JIT pool ..." and "[pool-split] ... requested 896MB budget".
      # The older "one 759MB span" wording is gone; matching only that printed
      # "JIT pool OK ( MB)" with an empty size on every boot (2026-11-28).
      POOL_MB=$(echo "$POOL_LINE" | rg -o 'Allocating [0-9]+MB JIT pool|requested [0-9]+MB budget|one [0-9]+MB|[0-9]+MB span' | rg -o '[0-9]+' | tail -n 1 || true)
      if [ -z "$POOL_MB" ]; then
        # The AFC pull can miss the log entirely (Madeira rewrites it on start),
        # which used to print a blank size and, worse, silently fall through to
        # a bogus 800 MB default. Report the gap instead of inventing a number.
        # The AFC pull can miss the log entirely (Madeira rewrites it on start).
        # Never invent a number, and never restart on this alone: the pull is the
        # unreliable part, not the JIT. Re-pull a couple of times; if it is still
        # missing, proceed and let the FH6 launch be the judge, because that path
        # already hard-aborts with "JIT is unavailable" rather than running slow.
        for repull in 1 2; do
          sleep 2
          pull_log /tmp/fh6-boot-check.log
          POOL_LINE=$(rg 'pool-split|Allocating [0-9]+MB JIT pool|jit-debugger\] attached|JIT pool =' /tmp/fh6-boot-check.log | tail -n 3 || true)
          POOL_MB=$(echo "$POOL_LINE" | rg -o 'Allocating [0-9]+MB JIT pool|requested [0-9]+MB budget|one [0-9]+MB|[0-9]+MB span' | rg -o '[0-9]+' | tail -n 1 || true)
          [ -n "$POOL_MB" ] && break
        done
        if [ -z "$POOL_MB" ]; then
          echo "JIT pool: size still unknown after 3 pulls — proceeding; the FH6 launch checks JIT itself"
          break
        fi
      fi
      if [ "$POOL_MB" -ge 750 ]; then
        echo "JIT pool OK (${POOL_MB} MB)"
        break
      fi
      echo "JIT pool too small (${POOL_MB} MB < 750 MB) -> killing & retrying for split pool..."
    else
      echo "Attempt $attempt did not reach Madeira library; retrying..."
    fi
    # Kill BOTH. Killing only LiveContainer leaves StikDebug attached to a dead
    # session, so its "Enable JIT" alert never reappears on the next pass and
    # the game launches with JIT unavailable (seen repeatedly 2026-11-29).
    iosdev kill-bundle LiveContainer >/dev/null 2>&1 || true
    iosdev kill-bundle StikDebug >/dev/null 2>&1 || true
    sleep 4
  done
fi

# 1. Tap the verified FH6 cell and Play locations on this device.
# IMPORTANT FOR AGENTS: DO NOT MODIFY THESE TAP COORDINATES WHEN LANDSCAPE
# ORIENTATION IS SET. They were verified end-to-end using physical iosdev taps;
# do not apply OCR coordinate rotation or substitute accessibility automation.
# Check each screen before and after tapping; never send these coordinates to another UI.
if [ "$ALREADY_LAUNCHED" -eq 0 ]; then
  echo "=== 1. Launch FH6 from Madeira ==="
  TXT=$(iosdev see 2>/dev/null || true)
  if echo "$TXT" | rg -qi 'This run started without a debugger|JIT could not be set up'; then
    echo "ABORT: Madeira reports JIT is unavailable. Relaunch via LiveContainer and StikDebug."
    exit 3
  fi
  if ! echo "$TXT" | rg -qi 'Game details'; then
    if ! echo "$TXT" | rg -qi 'Search your library' || ! echo "$TXT" | rg -q '  FORZA$'; then
      echo "ABORT: Madeira library with visible FORZA tile not confirmed; no tap sent."
      exit 2
    fi
    echo "Tapping verified FH6 cell at (221,500)"
    iosdev tap 221 500 || exit 2
    sleep 2
    TXT=$(iosdev see 2>/dev/null || true)
  fi
  # `  play$` is case-INSENSITIVE on purpose: the OCR renders the button as
  # "play" here, and a case-sensitive guard aborted a perfectly good Game details
  # screen without ever sending the Play tap (2026-11-28).
  if ! echo "$TXT" | rg -qi 'Game details' || ! echo "$TXT" | rg -qi 'Forza Horizon 6' || ! echo "$TXT" | rg -qi '  play$'; then
    echo "ABORT: FH6 details and exact Play control not confirmed; no Play tap sent."
    echo "$TXT" | head -n 15
    exit 2
  fi
  echo "Tapping verified FH6 Play control at (280,610)"
  iosdev tap 280 610 || exit 2
  sleep 3
  TXT=$(iosdev see 2>/dev/null || true)
  if echo "$TXT" | rg -qi 'This run started without a debugger|JIT could not be set up'; then
    echo "ABORT: Madeira reports JIT is unavailable. Relaunch via LiveContainer and StikDebug."
    exit 3
  fi
  if echo "$TXT" | rg -qi 'Game details'; then
    echo "ABORT: FH6 details still visible after Play tap."
    exit 2
  fi
fi

# 2. Advance from game launch to the main menu, reporting the REAL screen.
#    FH6 opens on a static health/seizure warning with one START button. It has
#    to be dismissed before Start Game exists, and because the screen is static
#    it is indistinguishable from a wedged renderer by looks alone -- so the
#    overlay's stall counter decides which it is. On 2026-11-28 this loop logged
#    "booting..." for 87+ s over that exact screen.
STARTED=0
START_TAPS=0
for i in $(seq 1 24); do          # 24 * 8s = 192s
  sleep 8
  TXT=$(iosdev see 2>/dev/null || true)
  STATE=$(screen_state "$TXT")
  STALL=$(hud_stall "$TXT")
  T=t+$((i*8))s
  case "$STATE" in
    homescreen)
      echo "$T: ABORT — ON HOMESCREEN (LiveContainer exited during startup)"
      pull_log "$OUT_LOG"
      rg -n 'Assertion failed|ml325 BAD BLIT|BREAKPOINT #1|UNHANDLED #1|fatal' "$OUT_LOG" | tail -n 10 || true
      exit 1 ;;
    warning)
      if [ -n "$STALL" ] && [ "$STALL" -ge 20 ] 2>/dev/null; then
        # Do not keep tapping: the game is not consuming input, so the taps are
        # being dropped and the screen will not change. Say so.
        echo "$T: FH6 health warning — STALLED ${STALL}s, game is NOT processing input"
      else
        echo "$T: FH6 health warning (START button)${STALL:+, overlay stall ${STALL}s}"
        if [ "$START_TAPS" -lt 2 ]; then
          START_TAPS=$((START_TAPS+1))
          echo "$T: dismissing warning -> tap START"
          tap_ocr 'START' >/dev/null 2>&1 || true
        fi
      fi ;;
    startgame)
      echo "$T: Reached Start Game -> pad A"
      pad A >/dev/null 2>&1 || iosdev key enter >/dev/null
      STARTED=1; break ;;
    menu)
      echo "$T: Already at Main Menu!"
      STARTED=1; break ;;
    world)
      echo "$T: already in gameplay"
      STARTED=1; break ;;
    saveselect)
      echo "$T: FH6 save chooser (Local/Cloud/Play Offline)"
      dismiss_save_chooser || { echo "$T: ABORT — needs a human save choice"; exit 4; }
      continue ;;
    *)
      echo "$T: screen=$STATE${STALL:+ overlay-stall=${STALL}s}" ;;
  esac
done
if [ "$STARTED" -eq 0 ]; then
  echo "ABORT: Did not reach Start Game within 192s (last screen: $STATE)"
  pull_log "$OUT_LOG"
  iosdev shot "$OUT_SHOT" >/dev/null
  exit 1
fi

# 3. Navigate Cloud Sync / Main Menu -> Continue (poll OCR every 8s up to 96s)
IN_WORLD=0
for i in $(seq 1 12); do
  sleep 8
  TXT=$(iosdev see 2>/dev/null || true)
  STATE=$(screen_state "$TXT")
  STALL=$(hud_stall "$TXT")
  if [ "$STATE" = homescreen ]; then
    echo "menu+$((i*8))s: ABORT — ON HOMESCREEN (LiveContainer exited during menu)"
    pull_log "$OUT_LOG"
    exit 1
  fi
  if [ -n "$STALL" ] && [ "$STALL" -ge 20 ] 2>/dev/null; then
    echo "menu+$((i*8))s: STALLED ${STALL}s (screen=$STATE) — no frames presented"
  fi
  if [ "$STATE" = saveselect ]; then
    echo "menu+$((i*8))s: FH6 save chooser (Local/Cloud/Play Offline)"
    dismiss_save_chooser || { echo "menu+$((i*8))s: ABORT — needs a human save choice"; exit 4; }
    continue
  fi
  if echo "$TXT" | rg -qi 'Stop Sync & Continue'; then
    echo "menu+$((i*8))s: Cloud sync dialog -> Stop Sync & Continue"
    iosdev key down >/dev/null; sleep 1; iosdev key enter >/dev/null
    sleep 3
    iosdev key enter >/dev/null
    continue
  fi
  if echo "$TXT" | rg -qi 'Yes, Stop Sync'; then
    echo "menu+$((i*8))s: Confirm Yes, Stop Sync"
    iosdev key enter >/dev/null
    continue
  fi
  if echo "$TXT" | rg -qi 'Continue' && echo "$TXT" | rg -qi 'Options|Sign Out'; then
    echo "menu+$((i*8))s: Reached Main Menu (Continue) -> pad UP + A to load world"
    pad UP A >/dev/null 2>&1 || iosdev key enter >/dev/null
    IN_WORLD=1
    break
  fi
done
if [ "$IN_WORLD" -eq 0 ]; then
  echo "WARN: Did not see Main Menu Continue within 96s; continuing to monitor"
fi

# 4. Monitor world load every 20s via OCR (zero memory pressure on afcd; zero image tokens)
STEPS=$((MON_SECS / 20))
# The prefix was hard-coded "world", so every tick claimed gameplay even while
# the game was still streaming the world in -- measured 2026-11-29, the log said
# "world+40s | screen=unknown" during loading, and that reading was taken as a
# gameplay result. PHASE stays "loading" until screen_state actually reports
# world; anything else is reported as what it is.
PHASE=loading
for i in $(seq 1 "$STEPS"); do
  sleep 20
  TXT=$(iosdev see 2>/dev/null || true)
  if echo "$TXT" | rg -qi 'Bedtime|FaceTime|Weather|Find My|GarageBand|TestFlight'; then
    echo "$PHASE+$((i*20))s: ON HOMESCREEN (LiveContainer exited / jetsam)"
    break
  fi
  STATE=$(screen_state "$TXT")
  [ "$STATE" = world ] && PHASE=world
  STALL=$(hud_stall "$TXT")
  SPEED=$(hud_speed "$TXT")
  # The previous HUD grep matched the overlay's own labels ("FPS", "MS", "GPU MS",
  # "MB"), so every tick printed a meaningless "FPS MS GPU MS MB MB MB".
  # Report only values that are actually there.
  HUD=""
  [ -n "$SPEED" ] && HUD="speed=$SPEED"
  if [ -n "$STALL" ] && [ "$STALL" -ge 5 ] 2>/dev/null; then
    echo "$PHASE+$((i*20))s | screen=$STATE STALLED ${STALL}s${HUD:+ $HUD}"
  else
    echo "$PHASE+$((i*20))s | screen=$STATE${HUD:+ $HUD}${THERM:+ thermal=$THERM}${CORES:+ cores=$CORES}"
  fi
  # Pull the log every tick: fps, thermal and core class are all in there and
  # they are the only way to tell a slow frame from a throttled device.
  pull_log /tmp/fh6-mon.log >/dev/null 2>&1 || true
  THERM=$(thermal_state /tmp/fh6-mon.log)
  CORES=$(core_split /tmp/fh6-mon.log)
  case "$THERM" in
    *serious*|*critical*)
      echo "$PHASE+$((i*20))s: WARNING thermal=$THERM — iOS parks the P-cores, fps here is DEVICE-LIMITED, not a software regression" ;;
  esac
  if echo "$TXT" | rg -qi 'FHE21|unexpected error'; then
    echo "$PHASE+$((i*20))s: HIT FHE21!"
    break
  fi
  if [ "$STATE" = world ] && ! { [ -n "$STALL" ] && [ "$STALL" -ge 10 ] 2>/dev/null; }; then
    echo "$PHASE+$((i*20))s: LIVE GAMEPLAY CONFIRMED (speed on screen, no stall) — screenshot + hold 30s"
    iosdev shot "${OUT_SHOT%.png}-live.png" >/dev/null || true
    sleep 30
    break
  fi
done

pull_log "$OUT_LOG" || true
echo "=== Summary ==="
if [ -s "$OUT_LOG" ]; then
  rg -n 'ml325-wmt|ml325 BAD BLIT|Assertion failed|ml324 F_PUNCHHOLE|ml1150 Metal|\[perf\] ml1108|\[perf\] ml1119|\[perf\] ml1109|pso-lazy-libs|pso-parallel' "$OUT_LOG" | tail -n 25
fi
iosdev shot "$OUT_SHOT" >/dev/null
echo "FINAL_SHOT=$OUT_SHOT FINAL_LOG=$OUT_LOG"
