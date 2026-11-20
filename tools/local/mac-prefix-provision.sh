#!/bin/bash
# Provision a Wine prefix for the macOS arm64 engine from one of the bundle's PE
# farms. This is the missing piece between "the engine links and starts" and "a
# guest runs": on iOS the app does this linking itself (WineProcessBridge.m
# madeira_link_farm/...), and the macOS launcher does not.
#
# Two farm choices, and the machine word decides which:
#
#   arm64ec-windows   PE Machine 0x8664  -- ARM64EC. The hybrid Wine DLLs plus FEX
#                     (xtajit64.dll) translate an x86-64 guest. This is the path a
#                     real game takes, so it is the one worth proving.
#   aarch64-windows   PE Machine 0xaa64  -- native ARM64 Wine, runs aarch64 guests
#                     like cmd.exe. Only useful as a control.
#
# The farm is symlinked, not copied, so a rebuilt DLL is picked up on the next
# launch without re-provisioning.
#
#   tools/local/mac-prefix-provision.sh                 # arm64ec into /tmp/madeira-mac-prefix
#   tools/local/mac-prefix-provision.sh aarch64-windows # the native control
set -u
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
FARM="${1:-arm64ec-windows}"
PREFIX="${WINEPREFIX:-/tmp/madeira-mac-prefix}"
SRC="$ROOT/app/Madeira/$FARM"

[ -d "$SRC" ] || { echo "ERROR: no farm at $SRC" >&2; exit 2; }

# An ARM64EC session presents the farm as BOTH the 32-bit-named system32 and the
# x64 system directory, which is what WineProcessBridge does on iOS
# (madeira_link_d3d9_wined3d links sysx64 out of the same arm64ec farm).
case "$FARM" in
    arm64ec-windows) DIRS="system32 sysx64" ;;
    aarch64-windows) DIRS="system32" ;;
    *) echo "ERROR: unknown farm $FARM" >&2; exit 2 ;;
esac

WIN="$PREFIX/drive_c/windows"
mkdir -p "$PREFIX/drive_c/test"

echo "== farm $FARM -> $PREFIX"
for d in $DIRS; do
    mkdir -p "$WIN/$d"
    # Clear only our own links; a real file in the prefix is not ours to delete.
    find "$WIN/$d" -maxdepth 1 -type l -delete
    n=0
    for f in "$SRC"/*; do
        b=$(basename "$f")
        ln -sfn "$f" "$WIN/$d/$b" && n=$((n + 1))
    done
    echo "   $d: $n entries"
done

# Test guests live in the farm itself; copy them to C:\test so an absolute path
# resolves. Symlinks are wrong here: the loader maps the file it opens, and a
# test needs a real, stable path.
for e in "$SRC"/*.exe; do
    [ -e "$e" ] || continue
    cp -f "$e" "$PREFIX/drive_c/test/"
done

# xtajit64 is resolved as C:\windows\system32\xtajit64.dll (loader.c
# load_arm64ec_module) unless the registry names another path, so its presence in
# system32 is what selects FEX.
if [ -e "$WIN/system32/xtajit64.dll" ]; then
    echo "   xtajit64: present (FEX will translate x86-64 code)"
else
    echo "   xtajit64: ABSENT -- an x86-64 guest will not translate" >&2
fi

echo "== ready"
echo "   x86-64 test : WINEPREFIX=$PREFIX build/macos-link/madeira-macos 'C:\\test\\hello-x64.exe'"
