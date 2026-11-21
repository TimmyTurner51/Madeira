#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Rename Wine-only PE export names -- OFF by default since 2026-11-21.

History, because the default reversed and both halves matter.

The rename was introduced for one reason: the protector's VEH at
forzahorizon6.exe+0x53D9270 calls 0x1453E2A50, which FNV-1a's every loaded
module's export names looking for 0xb2dc38a8e4baecd -- wine_get_unix_file_name
(kernel32), which real Windows does not export. It was believed that finding it
skips decrypt-map setup. The rename (wine_ -> xine_) made GetProcAddress return
NULL, and madeira-d3d12 kept its own fallback.

That belief is now refuted by an A/B run on the phone (2026-11-21 00:30), with
nothing else changed:

    hidden   [veh-add] zero lines, forever; chain EMPTY; top filter is the CRT's
    visible  [veh-add] enter #1 func=00000001453CD858 ... via=EC
             chain holds that handler, which is the protector's decryptor

So the marker's presence is what makes the protector install anything at all,
and the branch it controls at image+0x53caedb is the detour/import-hook install,
not a decryption verdict. The two working references -- CrossOver 26.3 x86-64
and DroidDeck's Wine+FEX -- both run real Wine and both report the name present.
Hiding it made this port the only stack that reports otherwise.

The rename also always was a Wine-fingerprint change made to dodge a Wine
fingerprint, which is the kind of thing the FH6 boundary note says not to do.

So: names are kept as built. MADEIRA_HIDE_WINE_EXPORTS=1 restores the rename
for reproducing the old behaviour, and says so loudly because a silently
different export table is how a pushed component looks like it failed.

wine_get_version still must stay either way: FEX's ARM64EC module does
GetProcAddress(ntdll, "wine_get_version") to set IsWine, and hiding *that* made
OvercommitTracker / HostFeatures take the native Windows path. The xenames never
touched wine_server_*, which Wine calls by name.
"""
from __future__ import annotations

import os
import sys

# Longer names first so a short needle cannot rewrite inside a long one.
PAIRS = [
    (b"wine_get_unix_file_name", b"xine_get_unix_file_name"),
    (b"wine_get_dos_file_name", b"xine_get_dos_file_name"),
]

for old, new in PAIRS:
    if len(old) != len(new):
        raise SystemExit(f"replacement length mismatch: {old!r} vs {new!r}")


def rewrite(path: str) -> int:
    orig = open(path, "rb").read()
    data = orig
    total = 0
    for old, new in PAIRS:
        n = data.count(old)
        if n:
            data = data.replace(old, new)
            total += n
    if data != orig:
        open(path, "wb").write(data)
    return total


def hide_requested() -> bool:
    """MADEIRA_HIDE_WINE_EXPORTS=1 restores the rename (the pre-2026-11-21 default).

    Read here rather than only in the callers so that every entry point --
    package-ipa.sh, build-runtime-component.sh, push-wine-to-device.sh, and a
    future one nobody has written yet -- obeys the same switch. A caller that
    skips the rename itself must say so in its own log, because this function
    returning False is otherwise invisible to a run whose output is captured.

    Only an explicit truthy value enables it: an unset, empty, 0, false, no or
    off variable means keep the names. A half-parsed switch is how this project
    has previously shipped a change it thought was off."""
    v = os.environ.get("MADEIRA_HIDE_WINE_EXPORTS", "").strip().lower()
    return v not in ("", "0", "false", "no", "off")


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print("usage: hide-wine-exports.py <dll>...", file=sys.stderr)
        return 2
    if not hide_requested():
        print("export names left as built (wine_get_unix_file_name/dos visible); "
              "MADEIRA_HIDE_WINE_EXPORTS=1 renames them", file=sys.stderr)
        return 0
    for path in argv[1:]:
        base = os.path.basename(path).lower()
        if base == "xtajit64.dll":
            print(f"{path}: skipped (FEX GetProcAddress wine_get_version)")
            continue
        print(f"{path}: {rewrite(path)} replacement(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
