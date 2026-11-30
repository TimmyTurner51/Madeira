#!/usr/bin/env python3
"""An always-on instrument must be present in the DLL that actually ships.

Why this file exists. The `[http]`/`[http-inet]` response log is how network
dependent behaviour (Xbox Live sign-in, presence, Horizon Life) is meant to be
verified from an ordinary run. It lives in wine/dlls/winhttp/request.c and
wine/dlls/wininet/http.c, unconditionally, and the source was patched correctly
(build/wine-patches/0003, 0004) -- but the DLLs in app/Madeira/*-windows were
never rebuilt from it. Both contained no trace of the format string.

The result was a false negative that cost real conclusions: `grep -c '[http'`
returned 0 on every run and read as "the game makes no network request". It only
proved the instrument was absent. Reading a silent instrument as a measurement
is the failure mode this gate exists to stop.

What is asserted, per architecture the guest can load (aarch64 and arm64ec):
  * app/Madeira/<arch>-windows/winhttp.dll contains the winhttp format string
  * app/Madeira/<arch>-windows/wininet.dll contains the wininet format string
Mutation: pointing either check at the pre-fix bytes (or asking for a marker that
is not there) fails, so the check is really reading the DLLs.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "app/Madeira"

# The literal prefixes fprintf() writes. Kept short and free of the host/path
# fields so a reformat that keeps the marker still passes.
MARKERS = {
    "winhttp.dll": b"[http] #",
    "wininet.dll": b"[http-inet] #",
}
ARCHS = ("aarch64-windows", "arm64ec-windows")

fails = []


def check(ok, label, detail=""):
    print(("ok    " if ok else "FAIL  ") + label + (f"  [{detail}]" if detail and not ok else ""))
    if not ok:
        fails.append(label)


def has_marker(path, marker):
    return marker in path.read_bytes()


for arch in ARCHS:
    for name, marker in MARKERS.items():
        p = SRC / arch / name
        exists = p.is_file()
        check(exists, f"{arch}/{name} exists")
        if not exists:
            continue
        check(has_marker(p, marker), f"{arch}/{name} carries {marker.decode()!r}",
              f"{p.stat().st_size} bytes, marker absent -- rebuild with "
              f"build/wine-pe/build-modules.sh (arm64ec) and "
              f"make -C wine/build-macos dlls/{name[:-4]}/aarch64-windows/{name}")

# Mutation: the markers must not be findable in a file that lacks them, otherwise
# the assertions above could be passing for some unrelated reason (a substring
# collision, a stale cached read, a wrong path).
mutant = ROOT / "app/Madeira/MadeiraApp.swift"   # a file that certainly lacks them
check(all(not has_marker(mutant, m) for m in MARKERS.values()),
      "MUTATION: markers are absent from a file that does not carry them")

# And the two DLLs must not be identical to each other's marker, so a copy that
# dropped one instrument cannot satisfy both.
whttp = SRC / "arm64ec-windows/winhttp.dll"
winet = SRC / "arm64ec-windows/wininet.dll"
if whttp.is_file() and winet.is_file():
    check(not has_marker(whttp, MARKERS["wininet.dll"]),
          "MUTATION: winhttp.dll does not carry wininet's marker")
    check(not has_marker(winet, MARKERS["winhttp.dll"]),
          "MUTATION: wininet.dll does not carry winhttp's marker")

print()
if fails:
    print(f"{len(fails)} check(s) failed: " + ", ".join(fails))
    sys.exit(1)
print("all checks passed")
