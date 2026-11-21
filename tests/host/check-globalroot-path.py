#!/usr/bin/env python3
r"""Wine must resolve `\\.\GLOBALROOT` as the NT root, in both spellings.

Background. On 2026-11-21 a device run with `env.WINEDEBUG = -all,trace+file`
(18.5 MB, 36,216 trace:file lines) showed Forza Horizon 6's protection opening the
only two files it needs like this:

    NtCreateFile \\??\\GLOBALROOT\\??\\C:\\...\\Fanatec.Devices.bin
    get_nt_and_unix_names ... -> c00000cb        (STATUS_BAD_DEVICE_TYPE)
    NtCreateFile \\??\\GLOBALROOT\\??\\C:\\...\\forzahorizon6.exe
    get_nt_and_unix_names ... -> c00000cb

The guest asked for `\\.\GLOBALROOT\??\C:\...`. Windows resolves the `\\.\GLOBALROOT`
prefix to the NT namespace root, so the remainder is already a complete NT path.
Wine applied its generic `\\.\foo` local-device rule instead -- prefix `\??\`, append
everything after `\\.\` -- which produces a path whose *device* is named GLOBALROOT,
and nothing answers to that name.

The consequence was indistinguishable from a decryption bug, and was mistaken for one
for two days: with the container unreadable, `f1` published no directory table, so
KEY was zero, both decrypt maps were nil, and the registered #UD handler declined.
After the fix, measured on the same device with nothing else changed:

    before   KEY=0000000000000000   map isnil=01   crash 0xC000001D at 0x14537099C, ~33 s
    after    KEY=fdfd7759bd295b75   map isnil=00   no crash, still executing at 9m48s

This test pins the source shape, because the behaviour itself cannot be exercised on
the host: `path.c` needs the Wine heap and unicode helpers to run. What it can do is
fail on the pre-fix source, which had no GLOBALROOT handling anywhere in the tree.

Run: python3 tests/host/check-globalroot-path.py
"""
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
PATH_C = ROOT / "wine" / "dlls" / "ntdll" / "path.c"

failures = []


def check(condition, message):
    if not condition:
        failures.append(message)


def main():
    if not PATH_C.is_file():
        print(f"FAIL: {PATH_C} is missing")
        return 1
    src = PATH_C.read_text(errors="replace")

    check("GLOBALROOT" in src,
          "path.c never mentions GLOBALROOT, so the alias is not resolved")

    # Both spellings must be handled. Local: `\\.\GLOBALROOT\??\C:\x`. Long-path:
    # `\\?\GLOBALROOT\Device\HarddiskVolumeShadowCopyN`, which is the form Windows
    # itself writes, so a fix that only covers the first would half-work.
    matches = [m for m in re.finditer(r"wcsnicmp\(\s*[^,]+?,\s*"
                                      r'L"GLOBALROOT"\s*,\s*10\s*\)', src)]
    check(len(matches) >= 2,
          f"expected a GLOBALROOT comparison in both the \\\\.\\ and \\\\?\\ branches, "
          f"found {len(matches)}")

    # The local-device branch must skip the alias rather than prefix it, and must
    # only do so when the alias is a whole component -- "GLOBALROOTED" is not the
    # NT root.
    # Three functions switch on this enum value (RtlIsDosDeviceName_U,
    # RtlGetFullPathName_U and the conversion itself); only the conversion needs
    # the alias, so pick the branch whose body is the one carrying the fix.
    windows = [src[m.start():m.start() + 1800]
               for m in re.finditer(r"case RtlPathTypeLocalDevice", src)]
    check(bool(windows), "the RtlPathTypeLocalDevice branch is gone; re-derive the rule")
    fixed = [w for w in windows if "GLOBALROOT" in w]
    check(len(fixed) == 1,
          f"expected exactly one RtlPathTypeLocalDevice branch to handle GLOBALROOT, "
          f"found {len(fixed)} of {len(windows)}")
    local = 0
    if fixed:
        window = fixed[0]
        check("GLOBALROOT" in window,
              "RtlPathTypeLocalDevice does not special-case GLOBALROOT, so "
              "\\\\.\\GLOBALROOT\\??\\C:\\... becomes \\??\\GLOBALROOT\\??\\C:\\... again")
        check("'\\\\'" in window or "'\\\\'" in window.replace(" ", ""),
              "the GLOBALROOT check does not require a following backslash, so a "
              "name that merely starts with it would be treated as the root")
        # The alias is 14 characters: "\\.\GLOBALROOT".
        check(re.search(r"offset\s*=\s*14\b", window) is not None,
              "the local-device branch does not advance past \\\\.\\GLOBALROOT")

    # A regression guard with teeth: the old generic rule wrote \??\ and then the
    # remainder, unconditionally. If that is the only local-device handling left,
    # the defect is back even though GLOBALROOT is still mentioned in a comment.
    if fixed:
        check(not re.search(r"case\s+RtlPathTypeLocalDevice:[^\n]*\n\s*offset\s*=\s*4\s*;",
                            src),
              "the local-device branch is back to an unconditional offset = 4")

    if failures:
        for f in failures:
            print(f"FAIL: {f}")
        return 1
    print("ok: \\\\.\\GLOBALROOT and \\\\?\\GLOBALROOT resolve to the NT root")
    return 0


if __name__ == "__main__":
    sys.exit(main())
