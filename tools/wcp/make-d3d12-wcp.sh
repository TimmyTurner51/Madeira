#!/usr/bin/env bash
# Package Madeira's D3D12 PE DLLs and Metal Shader Converter IR native dylib as
# independently selectable .wcp components:
#
#   tools/wcp/make-d3d12-wcp.sh [version-name]
#   -> dist/<version-name>-pe.wcp           (d3d12.dll + d3d12core.dll + madeira_d3d12.dll)
#   -> dist/<version-name>-dxil-native.wcp  (libmadeira_ir_unix.dylib, signed)
#
# Keeping D3D12 PE and DXIL native converter as dedicated selectable packages lets
# users toggle or update the D3D12/DXIL graphics stack inside Madeira without
# coupling it to game-specific Wine/FEX/UnixHalf packages or rebuilding the app.
set -euo pipefail

VERSION="${1:-Madeira-D3D12-v1}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PE_DIR="$ROOT/build/madeira-d3d12/out-pe"
IR_DYLIB="$ROOT/build/dxmt-ios/libmadeira_ir_unix.dylib"
OUT="$ROOT/dist"

for req in "$PE_DIR/d3d12.dll" "$PE_DIR/d3d12core.dll" "$PE_DIR/madeira_d3d12.dll" "$IR_DYLIB"; do
    [ -f "$req" ] || { echo "missing required build artifact: $req" >&2; exit 1; }
done
command -v zstd >/dev/null || { echo "zstd is required (brew install zstd)" >&2; exit 1; }

IDENTITY="${MADEIRA_SIGN_IDENTITY:-Apple Development: austinturner859@gmail.com (46R7UQ723P)}"
if ! security find-identity -v -p codesigning 2>/dev/null | grep -qF "$IDENTITY"; then
    echo "signing identity not found: $IDENTITY (set MADEIRA_SIGN_IDENTITY to override)" >&2
    exit 1
fi

mkdir -p "$OUT"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

# Both profile.json files are produced by Python, never by a shell heredoc.
#
# A heredoc is the wrong tool for prose and this shipped broken twice on
# 2026-11-29:
#   * an UNQUOTED heredoc runs backticks as command substitution, so a
#     description containing `if (!g_perf_t0) return` had that phrase silently
#     deleted from the JSON;
#   * an unescaped double quote in prose produced a package whose profile.json
#     would not parse, and every install then failed with JSONDecodeError at the
#     exact character of the quote -- while the device-side state was fine.
# json.dump() escapes quotes, backticks, dollars and braces correctly, so the
# description text no longer has to be written defensively.
#
# validate_profile() runs before every tar so a malformed manifest can never
# reach dist/.
validate_profile() {
  python3 - "$1" <<'PYCHK'
import json, sys
path = sys.argv[1]
try:
    d = json.load(open(path))
except json.JSONDecodeError as e:
    sys.exit(f"profile.json is not valid JSON ({e}); fix the description text")
if not d.get("files"):
    sys.exit("profile.json has no files[]")
for f in d["files"]:
    if not f.get("source") or not f.get("target"):
        sys.exit(f"profile.json entry missing source/target: {f}")
print(f"profile.json valid ({len(d['files'])} files)")
PYCHK
}

# 1. D3D12 PE package
#
# The component carries madeira_d3d12.dll as well as d3d12.dll and
# d3d12core.dll: d3d12.dll is a byte-identical build of the same layer, but the
# recorded layout lists all three, so packaging only two would silently leave a
# mixed set behind from a previous install.
PE_WORK="$WORK/pe"
mkdir -p "$PE_WORK/files/lib/wine/arm64ec-windows"
cp "$PE_DIR/d3d12.dll"          "$PE_WORK/files/lib/wine/arm64ec-windows/d3d12.dll"
cp "$PE_DIR/d3d12core.dll"      "$PE_WORK/files/lib/wine/arm64ec-windows/d3d12core.dll"
cp "$PE_DIR/madeira_d3d12.dll"  "$PE_WORK/files/lib/wine/arm64ec-windows/madeira_d3d12.dll"

PE_DESC='Madeira D3D12 PE override (d3d12.dll + d3d12core.dll + madeira_d3d12.dll).
ml1430: the perf report window has its own clock (g_perf_win_t0, decoupled from
g_perf_t0 and its two early-return guards), and presents/cbs/gpu sums reset at
every report. Without that reset "wall >= 5.0" stayed permanently true after the
first report, so the entire ml11xx block reprinted on EVERY Present: about 15
formatted writes under the perf lock, ~225 KB/s, a 248 MB log in 19 minutes,
while its numerators reset each print. Every per-frame figure was therefore one
frame divided by up to 68,000 lifetime presents and printed 0.0, and ml1140
reported "frames 1" with p50=p99=worst all equal to the last frame, so a hitch
could not be reported at all. Reports are now real 5 s windows, and device
creation logs a ml1430 report-window-active line so a log can be judged without
disassembling the DLL. Also included: ml1420 frame CPU attribution (the ml1140
hitch line carries this frame'"'"'s pso/tex/heap/ecl CPU ms, naming a spike the
GPU/wait split left unattributed); ml1415 spare placement-heap prefetch running in
an autorelease pool and logging create failures; ml1406 autopsy; ml1410-ml1414
residency commit; tex-drop-mip; fence-chain 6.'

PE_DESC="$PE_DESC" PE_VERSION="$VERSION" python3 - "$PE_WORK/profile.json" <<'PYPROF'
import json, os, sys
json.dump({
    "type": "Wine",
    "versionName": os.environ["PE_VERSION"],
    "versionCode": 1,
    "description": os.environ["PE_DESC"],
    "files": [
        {"source": "files/lib/wine/arm64ec-windows/d3d12.dll",
         "target": "${sysarm64ec}/d3d12.dll"},
        {"source": "files/lib/wine/arm64ec-windows/d3d12core.dll",
         "target": "${sysarm64ec}/d3d12core.dll"},
        {"source": "files/lib/wine/arm64ec-windows/madeira_d3d12.dll",
         "target": "${sysarm64ec}/madeira_d3d12.dll"},
    ],
}, open(sys.argv[1], "w"), indent=1)
PYPROF

PE_DEST="$OUT/$VERSION-pe.wcp"
validate_profile "$PE_WORK/profile.json"
( cd "$PE_WORK" && COPYFILE_DISABLE=1 tar --disable-copyfile -cf - profile.json files ) \
    | zstd -q -f -19 -o "$PE_DEST"
printf '%s  (%s)\n' "$PE_DEST" "$(du -h "$PE_DEST" | cut -f1)"

# 2. DXIL / Metal IR converter native Mach-O package
IR_WORK="$WORK/ir"
mkdir -p "$IR_WORK/files"
cp "$IR_DYLIB" "$IR_WORK/files/libmadeira_ir_unix.dylib"
codesign --force --sign "$IDENTITY" --timestamp=none "$IR_WORK/files/libmadeira_ir_unix.dylib"
TEAM="$(codesign -dvvv "$IR_WORK/files/libmadeira_ir_unix.dylib" 2>&1 | sed -n 's/^TeamIdentifier=//p')"
[ -n "$TEAM" ] || { echo "signed libmadeira_ir_unix.dylib has no TeamIdentifier" >&2; exit 1; }

IR_TEAM="$TEAM" IR_VERSION="$VERSION" python3 - "$IR_WORK/profile.json" <<'PYPROF'
import json, os, sys
json.dump({
    "type": "UnixHalf",
    "versionName": os.environ["IR_VERSION"] + "-dxil",
    "versionCode": 1,
    "description": ("Madeira DXIL/Metal IR converter native override "
                    "(libmadeira_ir_unix.dylib: dual-source blending, SM5.1 "
                    "register spaces, GS void-VS, signed "
                    + os.environ["IR_TEAM"] + ")."),
    "files": [
        {"source": "files/libmadeira_ir_unix.dylib",
         "target": "files/libmadeira_ir_unix.dylib"},
    ],
}, open(sys.argv[1], "w"), indent=1)
PYPROF

IR_DEST="$OUT/${VERSION}-dxil-native.wcp"
validate_profile "$IR_WORK/profile.json"
( cd "$IR_WORK" && COPYFILE_DISABLE=1 tar --disable-copyfile -cf - profile.json files ) \
    | zstd -q -f -19 -o "$IR_DEST"
printf '%s  (%s)  team=%s\n' "$IR_DEST" "$(du -h "$IR_DEST" | cut -f1)" "$TEAM"
