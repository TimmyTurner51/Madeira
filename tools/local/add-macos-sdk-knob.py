#!/usr/bin/env python3
"""Add an SDK knob to the three hand-rolled unix build scripts.

Madeira's unix side is compiled directly by xcrun rather than by Wine's
configure, and the SDK was hardcoded to iphoneos. This rewrites that into
MADEIRA_SDK=iphoneos|macosx so the same sources can be built for the macOS arm64
host, which is what lets the ARM64EC + FEX stack be iterated locally instead of
through CrossOver's x86_64/Rosetta Wine.

Two deliberate properties:
  * the default is unchanged (iphoneos), so the shipping build keeps working;
  * a macOS build must NOT overwrite app/Madeira/lib*.a, because those are the
    iOS artifacts the app links. On macosx the results are written beside them
    with a -macos suffix and the app is left alone.
"""
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]

KNOB = '''# Target SDK. The default is the iPhone, which is what ships. MADEIRA_SDK=macosx
# builds the same sources for the macOS arm64 host, so the ARM64EC + FEX stack
# can be iterated locally instead of through CrossOver's x86_64/Rosetta Wine.
# On that target the artifacts are written beside the iOS ones and the app's
# libraries are deliberately left untouched.
SDK_NAME="${MADEIRA_SDK:-iphoneos}"
if [ "$SDK_NAME" = "macosx" ]; then
    TARGET_MIN="-mmacosx-version-min=14.0"
    # host_page_size is a real Mach function declared by the macOS SDK (the iOS
    # SDK does not declare it); this code uses the same name for its own value,
    # so on macOS it has to resolve to a different symbol.
    TARGET_EXTRA="-Dhost_page_size=madeira_host_page_size"
    OUT_SUFFIX="-macos"
else
    TARGET_MIN="-miphoneos-version-min=17.0"
    TARGET_EXTRA=""
    OUT_SUFFIX=""
fi
SDK=$(xcrun --sdk "$SDK_NAME" --show-sdk-path)'''

OLD_SDK = 'SDK=$(xcrun --sdk iphoneos --show-sdk-path)'

TARGETS = [
    ("build/ntdll-unix/build.sh", "libntdll_unix.a"),
    ("build/wineserver/build.sh", "libwineserver.a"),
    ("build/win32u-unix/build.sh", "libwin32u_unix.a"),
]


def patch(rel, libname):
    p = ROOT / rel
    s = p.read_text()
    orig = s

    if "MADEIRA_SDK" in s:
        print(f"  {rel}: already has the knob, skipping")
        return False

    n = s.count(OLD_SDK)
    if n != 1:
        sys.exit(f"{rel}: expected 1 SDK line, found {n}")
    s = s.replace(OLD_SDK, KNOB)

    n = s.count("xcrun -sdk iphoneos clang")
    if n == 0:
        sys.exit(f"{rel}: no compile invocation found")
    s = s.replace("xcrun -sdk iphoneos clang", 'xcrun -sdk "$SDK_NAME" clang')

    n = s.count("-miphoneos-version-min=17.0")
    if n == 0:
        sys.exit(f"{rel}: no version-min flag found")
    s = s.replace("-miphoneos-version-min=17.0", "$TARGET_MIN $TARGET_EXTRA")

    old_cp = f'cp "$OBJ_DIR/{libname}" "$APP_LIB"'
    if old_cp not in s:
        sys.exit(f"{rel}: expected output copy not found")
    new_cp = (f'if [ -n "$OUT_SUFFIX" ]; then\n'
              f'    cp "$OBJ_DIR/{libname}" "$OBJ_DIR/{libname[:-2]}${{OUT_SUFFIX}}.a"\n'
              f'    echo "macOS build: wrote $OBJ_DIR/{libname[:-2]}${{OUT_SUFFIX}}.a (app untouched)"\n'
              f'else\n'
              f'    {old_cp}\n'
              f'fi')
    s = s.replace(old_cp, new_cp)

    p.write_text(s)
    print(f"  {rel}: patched ({len(s) - len(orig):+d} bytes)")
    return True


def main():
    changed = 0
    for rel, lib in TARGETS:
        changed += bool(patch(rel, lib))
    print(f"patched {changed}/{len(TARGETS)} scripts")
    return 0


if __name__ == "__main__":
    sys.exit(main())
