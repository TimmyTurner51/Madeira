#!/usr/bin/env bash
# Package a host dylib the app loads as a .wcp -- no app rebuild, no reinstall.
#
#   tools/wcp/make-library-wcp.sh <version-name> <env-var> <dylib> [description]
#   -> dist/<version-name>-library.wcp
#
# Why this exists. Every library the app loads used to be reachable only through
# the bundle: `d3d12/libmetalirconverter.dylib`, `gl/libMoltenVK.dylib`,
# `gl/libOSMesa.dylib`, `gl/libvulkan_kosmickrisp.dylib`. Changing any of them
# meant rebuilding and reinstalling the whole app, and the bundle is read-only at
# runtime, so shipping a new one over the device was not even possible.
#
# Now a package can carry one. The importer infers Kind.library from the .dylib,
# links nothing into the prefix, and keeps the payload in the component's own
# folder; this script's `environment` entry points the loader at it:
#
#   MADEIRA_D3D12_CONVERTER = ${component}/files/lib/libmetalirconverter.dylib
#
# `${component}` is resolved at launch (WCPLaunchEnvironmentStore
# .resolveComponentToken), so the package works on any install and any data
# container. The env var is exported before the session starts (ml1214), which is
# what makes a push-and-relaunch loop possible at all.
#
# Currently honoured:
#   MADEIRA_D3D12_CONVERTER   the DXIL/DXBC -> Metal converter (madeira-d3d12)
#
# A library with no override site is not useful yet; adding one is a two-line
# change at the load site (see madeira_ir_unix.mm's ir_load_once).
set -euo pipefail

VERSION="${1:?usage: make-library-wcp.sh <version-name> <env-var> <dylib> [description]}"
ENVVAR="${2:?missing the environment variable that points at the library}"
LIB="${3:?missing the dylib}"
DESC="${4:-Host library pushed as a component.}"

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
[ -f "$LIB" ] || { echo "missing $LIB" >&2; exit 1; }
command -v zstd >/dev/null || { echo "zstd is required (brew install zstd)" >&2; exit 1; }

# The variable has to look like an environment name or the bridge drops it.
case "$ENVVAR" in
    [A-Za-z_]* ) ;;
    * ) echo "not an environment name: $ENVVAR" >&2; exit 1 ;;
esac
case "$ENVVAR" in
    *[!A-Za-z0-9_]* ) echo "not an environment name: $ENVVAR" >&2; exit 1 ;;
esac

BASE="$(basename "$LIB")"
OUT="$ROOT/dist"
mkdir -p "$OUT"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

mkdir -p "$WORK/files/lib"
cp "$LIB" "$WORK/files/lib/$BASE"

python3 - "$WORK/profile.json" "$VERSION" "$DESC" "$ENVVAR" "$BASE" <<'PY'
import json, sys
out_path, version, desc, envvar, base = sys.argv[1:6]
profile = {
    "type": "Library",
    "versionName": version,
    "versionCode": 1,
    "description": desc,
    "environment": {envvar: "${component}/files/lib/" + base},
    "files": [
        {
            "source": "files/lib/" + base,
            # No prefix destination: a library package links nothing into the
            # prefix. Recorded so the importer's file list is complete.
            "target": "files/lib/" + base,
        }
    ],
}
json.dump(profile, open(out_path, "w"), indent=2)
print("environment: %s=${component}/files/lib/%s" % (envvar, base))
PY

DEST="$OUT/$VERSION-library.wcp"
( cd "$WORK" && tar -cf - profile.json files ) | zstd -q -19 -o "$DEST"

echo "lib  $(shasum -a 256 "$LIB" | cut -c1-64)"
echo "wcp  $DEST ($(stat -f%z "$DEST") bytes)"
echo
echo "Install: push to the device and import it in Madeira > Components."
echo "Then relaunch and look for the loader's own line naming the path it took."
