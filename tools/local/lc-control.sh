#!/usr/bin/env bash
# Start and stop LiveContainer deterministically. Sourced by the install and run
# scripts so both agree on what "released" means.
#
# Why this is not a one-line `iosdev launch`:
#
#   * `iosdev launch` on a running LiveContainer only foregrounds it. LiveContainer
#     resumes wherever it was left, so if Madeira was in the foreground the session
#     comes back INSIDE MADEIRA. A caller that then taps an import menu taps into the
#     game launcher instead, and fails with a dialog that has nothing to do with the
#     real problem.
#   * `iosdev kill-bundle` cannot see LiveContainer: its process channel omits the
#     app, so it answers "no matching process" and exits 0 while the app keeps
#     running. The DVT process list does show it, so killing goes through DVT.
#   * `process-id-for-bundle-id` prints `0` for a bundle that is not running. Treating
#     empty output as "dead" therefore never sees a death and spins a full timeout on
#     every run. `lc_pid` normalises `0` to empty for this reason.
#
# Madeira runs as a guest inside LiveContainer, so releasing the host releases the game
# too; there is no separate Madeira process to kill.
#
# Requires the caller to have set LC_BUNDLE (and optionally DEVID, IOSDEV_PMD3) and to
# have iosdev on PATH.

: "${LC_BUNDLE:?lc-control.sh needs LC_BUNDLE}"
DEVID="${DEVID:-${IOSDEV_UDID:-00008150-001564AE3407801C}}"
IOSDEV_PMD3="${IOSDEV_PMD3:-$HOME/.local/bin/pymobiledevice3}"

# Two ways to name pymobiledevice3 are in use in this tree and both are legitimate:
# tools/local/fh6-steam-overlay.sh exports the venv INTERPRETER, while this file and
# dev-install-ipa.sh export the pymobiledevice3 EXECUTABLE. Accepting only one of them
# is not a style question -- passing the interpreter where an executable is expected
# makes `"$IOSDEV_PMD3" developer dvt ...` run `python3 developer dvt ...`, which exits
# non-zero, and lc_pid() below discarded that with 2>/dev/null. So lc_pid reported
# "not running" while the title was on screen, release_livecontainer() returned 0
# having killed nothing, and every caller believed the app was down. That is how a
# "cooldown" left Forza Horizon 6 running at 17 fps for a whole A/B (docs sec.27.4).
if [ -n "${IOSDEV_PMD3##*/python*}" ]; then
    pmd3() { "$IOSDEV_PMD3" "$@"; }
else
    pmd3() { "$IOSDEV_PMD3" -m pymobiledevice3 "$@"; }
fi

# pid of LiveContainer, or empty when it is not running.
#
# 0 and empty both mean "not running". A FAILED CALL is neither: it is an unknown.
# Keep the two apart, or a broken tool path reads as a dead app (see above).
lc_pid() {
    local out err ef rc
    ef=$(mktemp)
    out=$(pmd3 developer dvt process-id-for-bundle-id --udid "$DEVID" "$LC_BUNDLE" 2>"$ef")
    rc=$?
    err=$(head -n 2 "$ef" 2>/dev/null)
    rm -f "$ef"
    if [ $rc -ne 0 ]; then
        echo "lc-control: lc_pid FAILED (rc=$rc) -- cannot tell whether LiveContainer is running:" >&2
        echo "  $err" >&2
        return 3
    fi
    # STDOUT ONLY: it is "0" or the pid. stderr carries timestamped log lines, and
    # merging the two (a tempting simplification) made lc_pid answer with a
    # concatenated timestamp like 20261130194207383221730 instead of a pid.
    printf '%s' "$out" | tr -dc '0-9' | sed 's/^0*$//'
}

# Stop LiveContainer and wait until it is really gone.
#
# Returns non-zero if it could not CONFIRM the app is down. Callers that treat this as
# best-effort must still check, because a hot device with the title running makes the
# measurement that follows meaningless.
release_livecontainer() {
    local i pid
    pid=$(lc_pid) || return 3          # lc_pid failed: unknown state, not "dead"
    if [ -n "$pid" ]; then
        pmd3 developer dvt kill --udid "$DEVID" "$pid" >/dev/null 2>&1
    fi
    # Some builds answer the kill by relaunching, so keep killing what is left.
    for i in $(seq 1 20); do
        pid=$(lc_pid) || return 3
        [ -z "$pid" ] && return 0
        pmd3 developer dvt kill --udid "$DEVID" "$pid" >/dev/null 2>&1
        sleep 1
    done
    echo "lc-control: LiveContainer is STILL RUNNING (pid $pid) after 20 kills" >&2
    return 1
}

# Launch LiveContainer through DVT, which (unlike `iosdev launch`) reports a pid.
launch_livecontainer() {
    pmd3 developer dvt launch --udid "$DEVID" "$LC_BUNDLE" >/dev/null 2>&1 \
        || iosdev launch "$LC_BUNDLE" >/dev/null 2>&1
}

# True when the screen is Madeira's library rather than LiveContainer's list.
# Madeira has a "Search your library" field; the list does not.
inside_madeira() {
    iosdev see 2>/dev/null | grep -qi 'Search your library'
}

# Release and launch, retrying while the session keeps resuming inside Madeira.
# Returns non-zero if Madeira is still on screen, which means the caller cannot use
# the app list and should say so rather than tapping blindly.
open_livecontainer_list() {
    local attempt
    release_livecontainer
    launch_livecontainer
    sleep 7
    for attempt in 1 2 3 4 5; do
        inside_madeira || return 0
        echo "==> LiveContainer resumed inside Madeira; releasing it again" >&2
        release_livecontainer
        launch_livecontainer
        sleep 7
    done
    inside_madeira && return 1
    return 0
}
