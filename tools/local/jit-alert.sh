#!/bin/bash
# StikDebug's "Enable and Run Script" alert: ONE implementation, ONE coordinate.
#
# Why this file exists. Two scripts drove this alert with two different numbers, and
# the one in the launch path was wrong: it tapped (605,2401). The button's OCR box is
# "603,2402 [521x57]", so that point is one pixel ABOVE the button's top edge, at its
# left corner. A missed tap is not a visible failure -- the alert simply stays up while
# the caller waits for a library that will never be drawn, which is why JIT felt like
# the script taking forever and why doing it by hand "just worked".
#
# MEASURED COSTS ON THIS DEVICE (2026-11-28): iosdev tap 2.0 s, iosdev see 1.5 s,
# iosdev ps 0.85 s. So the loop below polls the CHEAP signal (ps) and spends a `see`
# only when it has a reason to, taps the measured centre, and then VERIFIES the alert
# is gone -- a retry costs one tap, not a 45-second library wait.
#
# The alert is a SYSTEM alert, so `iosdev see` reports it in whatever orientation the
# device is in: portrait up to 1206x2622 when upright, the landscape 1206x555 grid
# after a game/dock session leaves it sideways. Those need different maps, so the point
# is measured from the box the first time and then reused for retries and later boots.

STIK_NAME=${STIK_NAME:-StikDebug}
JIT_BTN_FILE=${JIT_BTN_FILE:-/tmp/fh6-jit-button.txt}

# Measured centre for the portrait case (see above). Used when no measured point has
# ever been cached, and NOT as a substitute for measuring an unusual orientation.
JIT_BTN_DEFAULT="863 2430"

# `iosdev ps` matches the PROCESS NAME only. Passing the bundle id
# (com.stik.stikdebug.4CDWTGR84Z) always matches nothing, which is how the original
# fast path silently never fired and every boot fell back to the slow OCR tap.
stik_up() { [ -n "$(iosdev ps "$STIK_NAME" 2>/dev/null | tr -d '[:space:]')" ]; }

jit_btn_point() {
    local p=""
    [ -f "$JIT_BTN_FILE" ] && p=$(cat "$JIT_BTN_FILE" 2>/dev/null)
    printf '%s\n' "${p:-$JIT_BTN_DEFAULT}"
}

# Centre of an `iosdev see` line, in tap coordinates. Echoes "px py".
# `iosdev see` prints the box as "[ 521x 57]" -- WITH SPACES. A regex without \s*
# silently yields w=h=0 and the tap lands on the box's top-left corner, which is
# exactly the bug this file exists to stop.
mad_ocr_centre() {
    local xl yl box w h px py
    xl=$(printf '%s\n' "$1" | awk '{print $1}' | tr -d ',')
    yl=$(printf '%s\n' "$1" | awk '{print $2}' | tr -d ',')
    box=$(printf '%s\n' "$1" | grep -oE '\[[[:space:]]*[0-9]+[[:space:]]*x[[:space:]]*[0-9]+[[:space:]]*\]' || true)
    w=$(printf '%s\n' "$box" | grep -oE '[0-9]+' | head -n 1); w=${w:-0}
    h=$(printf '%s\n' "$box" | grep -oE '[0-9]+' | tail -n 1); h=${h:-0}
    if [ "${yl:-9999}" -le 600 ] 2>/dev/null; then
        # landscape 1206x555 -> portrait HID 1206x2622, rot270
        px=$(awk -v y="$((yl + h/2))" 'BEGIN{printf "%d", (1 - y/555.0)*1206}')
        py=$(awk -v x="$((xl + w/2))" 'BEGIN{printf "%d", (x/1206.0)*2622}')
    else
        px=$((xl + w/2)); py=$((yl + h/2))
    fi
    printf '%s %s\n' "$px" "$py"
}

jit_alert_line() {
    printf '%s\n' "$1" | grep -i 'Enable and Run Script' | head -n 1
}

# press_enable_and_run [timeout_s]
#
# Returns 0 when the alert was dismissed, 3 when Madeira reached its library WITHOUT
# the alert (JIT not engaged), 1 on timeout.
#
# Two things here are deliberate:
#
#  * The tap is verified, and a miss is RETRIED. The old code tapped once, broke out of
#    its loop regardless, and left the alert sitting there while the caller waited for
#    a library that could never be drawn -- the whole "JIT is slow" symptom.
#  * `iosdev ps` is only an optimisation, never the sole way to find the alert. It costs
#    0.85 s against 1.5 s for `see`, so it drives the fast path; but if the process name
#    does not match (it has changed before), a periodic look still finds the alert.
press_enable_and_run() {
    local deadline=${1:-20} start seen_alert=0 point txt line last_see=0 now
    point=$(jit_btn_point)
    start=$(date +%s)

    while :; do
        # NOT `$(now=$(date +%s))`: a command substitution is a subshell, so the
        # assignment never reaches this shell and the arithmetic sees an empty value
        # -- the deadline test then compares against 0-start and never expires.
        now=$(date +%s)
        [ $((now - start)) -ge "$deadline" ] && return 1

        if stik_up; then
            txt=$(iosdev see 2>/dev/null || true)
            last_see=$now
        else
            # Cheap path. Look at the screen only occasionally, so a rename cannot
            # hide the alert from us entirely.
            if [ $((now - last_see)) -lt 3 ]; then
                sleep 0.2
                continue
            fi
            txt=$(iosdev see 2>/dev/null || true)
            last_see=$now
        fi

        line=$(jit_alert_line "$txt")
        if [ -z "$line" ]; then
            if [ "$seen_alert" -eq 1 ]; then
                return 0                      # our tap dismissed it
            fi
            if printf '%s\n' "$txt" | grep -qi 'Search your library'; then
                return 3                      # app came up without the alert
            fi
            continue                          # alert lags the process; keep polling
        fi

        seen_alert=1

        # Press until it goes away, re-measuring between attempts.
        while [ $(( $(date +%s) - start )) -lt "$deadline" ]; do
            point=$(mad_ocr_centre "$line")
            printf '%s\n' "$point" > "$JIT_BTN_FILE" 2>/dev/null || true
            # shellcheck disable=SC2086
            iosdev tap $point >/dev/null 2>&1 || true

            txt=$(iosdev see 2>/dev/null || true)
            line=$(jit_alert_line "$txt")
            [ -z "$line" ] && return 0
        done
        return 1
    done
    return 1
}


