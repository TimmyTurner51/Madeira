#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 ft7t8drgwf-wq
# Madeira Converter Exception: see LICENSE-EXCEPTION.md
#
# Swap the code of the Madeira already installed in LiveContainer, without an
# IPA, without a reinstall, and without touching its data container.
#
#   tools/deploy-app-dylib.sh                 # deploy the current build
#   tools/deploy-app-dylib.sh --restore       # put the backup back
#   tools/deploy-app-dylib.sh --app <Madeira.app>
#
# Why this exists: a change to build/ntdll-unix/*.c lands in libntdll_unix.a,
# which is linked into the app, so a .wcp cannot carry it (push-wine-to-device.sh
# says the same thing at the top). The only alternatives used to be a full IPA
# build and a LiveContainer reinstall -- minutes of work and, worse, a reinstall
# that replaces every PE DLL in the bundle at once, which makes a one-line change
# impossible to isolate.
#
# A Debug build keeps almost all of its code in Madeira.debug.dylib (the
# `Madeira` executable in the bundle is a ~91 KB stub), and LiveContainer holds
# the installed bundle in its own container, so replacing that one file
# updates the code in place. LiveContainer launches the guest with a debugger
# attached (the session log shows cs-debugged=1, get-task-allow=1), which is why
# an ad-hoc-signed replacement loads.
#
# What this deliberately does NOT replace is any of the *-windows/*.dll. If the
# question is "did this unix-layer change matter", every PE file must stay
# exactly as the device has it, or the answer is confounded. Use
# push-wine-to-device.sh for DLLs, one component at a time.
#
# Backups land in .device-backup/<date>/ and --restore puts the newest one back.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BUNDLE_REMOTE="Documents/Applications/com.willfaust.madeora.app"
APP="$ROOT/app/DerivedData/Build/Products/Debug-iphoneos/Madeira.app"
MODE="deploy"

while [ $# -gt 0 ]; do
    case "$1" in
        --restore) MODE="restore"; shift ;;
        --app) APP="${2:?--app needs a path to Madeira.app}"; shift 2 ;;
        -h|--help) sed -n '2,32p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "unknown argument: $1" >&2; exit 1 ;;
    esac
done

command -v iosdev >/dev/null || PATH="$HOME/bin:$PATH"
command -v iosdev >/dev/null || { echo "iosdev is required (put it on PATH or in ~/bin)" >&2; exit 1; }

BACKUPS="$ROOT/.device-backup"

if [ "$MODE" = restore ]; then
    newest="$(ls -1d "$BACKUPS"/*/ 2>/dev/null | sort | tail -1)"
    [ -n "$newest" ] || { echo "no backup under $BACKUPS -- nothing to restore" >&2; exit 1; }
    echo "restoring from $newest"
    iosdev app-put "${newest}Madeira.debug.dylib" "$BUNDLE_REMOTE/Madeira.debug.dylib"
    iosdev app-put "${newest}Info.plist" "$BUNDLE_REMOTE/Info.plist"
    echo "restored. Relaunch Madeira; the [build] line should show the old number."
    exit 0
fi

DYLIB="$APP/Madeira.debug.dylib"
PLIST="$APP/Info.plist"
[ -f "$DYLIB" ] || { echo "missing $DYLIB -- build first (tools/build/package-ipa.sh)" >&2; exit 1; }
[ -f "$PLIST" ] || { echo "missing $PLIST" >&2; exit 1; }

stamp="$(date +%Y%m%d-%H%M%S)"
dir="$BACKUPS/$stamp"
mkdir -p "$dir"

echo "==> backing up the installed payload to $dir"
iosdev app-get "$BUNDLE_REMOTE/Madeira.debug.dylib" "$dir/Madeira.debug.dylib"
iosdev app-get "$BUNDLE_REMOTE/Info.plist" "$dir/Info.plist"

if [ "${MADEIRA_ALLOW_DYLIB_SWAP:-}" != "1" ]; then
    cat >&2 <<'EOF'
REFUSING: a dylib swap does not work on this install and will break the launch.

LiveContainer re-signs the app at install, nested code included, so the installed
Madeira.debug.dylib carries LiveContainer's own signature:

    Identifier     = com.kdt.livecontainer.4CDWTGR84Z
    TeamIdentifier = 4CDWTGR84Z

Overwriting that file destroys the signature, and nothing the Mac can produce is
accepted in its place. Measured on 2026-11-19, all three refused by StikDebug:

    unsigned (raw build product)  -> "missing code signature in <EA90142C-...>"
    codesign -f -s - (ad-hoc)     -> "code signature invalid in <EA90142C-...>"
    ldid -S (ad-hoc)              -> "code signature invalid in <EA90142C-...>"

ldid cannot override Identifier/TeamIdentifier: both derive from LiveContainer's
provisioning profile. CS_DEBUGGED does not rescue it either (the app reports
cs-debugged=1 and the unsigned copy is still refused).

Use instead (same effect, keeps the signature, replaces in place):

    tools/local/dev-install-ipa.sh --from-app     # current build product, ~1 min
    tools/build/package-ipa.sh && tools/local/dev-install-ipa.sh   # verified IPA

Set MADEIRA_ALLOW_DYLIB_SWAP=1 only to reproduce the failure on purpose.
EOF
    exit 1
fi

old_ver="$(plutil -extract CFBundleVersion raw "$dir/Info.plist" 2>/dev/null || echo '?')"
new_ver="$(plutil -extract CFBundleVersion raw "$PLIST" 2>/dev/null || echo '?')"
echo "    installed: build $old_ver ($(stat -f %z "$dir/Madeira.debug.dylib") bytes)"
echo "    deploying: build $new_ver ($(stat -f %z "$DYLIB") bytes)"
if [ "$old_ver" = "$new_ver" ]; then
    echo "    WARNING: both say build $old_ver, so the log cannot tell them apart." >&2
    echo "             Bump CURRENT_PROJECT_VERSION before relying on this run." >&2
fi

echo "==> pushing the code"
iosdev app-put "$DYLIB" "$BUNDLE_REMOTE/Madeira.debug.dylib"
iosdev app-put "$PLIST" "$BUNDLE_REMOTE/Info.plist"

cat <<EOF

Deployed. The data container -- and therefore the prefix with the game -- is
untouched; only the bundle's code and Info.plist changed.

Next: relaunch Madeira from LiveContainer and check the very first log line pair

    [build] v0.2.0 ($new_ver)
    [device] address-map=...

If it does not launch, put the previous payload back with

    tools/deploy-app-dylib.sh --restore

(previous build was $old_ver, backed up in $dir).
EOF
