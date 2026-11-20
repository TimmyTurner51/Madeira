#!/usr/bin/env python3
"""Set/unset environment variables in a CrossOver bottle's cxbottle.conf.

The [EnvironmentVariables] section is the only place a per-bottle env var can be
set for a Steam-launched child: steam.exe forwards the -applaunch request to the
already-running client, so a variable exported in the caller's shell never
reaches the game. This edits the file Steam's own children inherit from.

Every write is backed up once to cxbottle.conf.bak-fh6 before the first change.

Usage:
  fh6-bottle-env.py list
  fh6-bottle-env.py set KEY=VALUE [KEY=VALUE ...]
  fh6-bottle-env.py unset KEY [KEY ...]
  fh6-bottle-env.py restore        # put back the .bak, if any
"""
import re
import shutil
import sys
from pathlib import Path

CONF = Path.home() / ("Library/Application Support/CrossOver/Bottles/"
                      "Steam/cxbottle.conf")
BAK = CONF.with_suffix(".conf.bak-fh6")
SECTION = "[EnvironmentVariables]"


def read():
    if not CONF.exists():
        sys.exit(f"no config at {CONF}")
    return CONF.read_text(errors="surrogateescape").splitlines(keepends=True)


def section_bounds(lines):
    start = None
    for i, ln in enumerate(lines):
        if ln.strip() == SECTION:
            start = i
            break
    if start is None:
        lines.append(f"\n{SECTION}\n")
        return len(lines) - 1, len(lines)
    end = len(lines)
    for j in range(start + 1, len(lines)):
        s = lines[j].strip()
        if s.startswith("[") and s.endswith("]"):
            end = j
            break
    return start, end


def key_re(key):
    # tolerate the broken quoting seen in this bottle ("""""KEY""""")
    return re.compile(r'^\s*"*\s*' + re.escape(key) + r'\s*"*\s*=')


def write(lines):
    if not BAK.exists():
        shutil.copy2(CONF, BAK)
    CONF.write_text("".join(lines), errors="surrogateescape")


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    cmd = sys.argv[1]

    if cmd == "list":
        lines = read()
        s, e = section_bounds(lines)
        for ln in lines[s:e]:
            if "=" in ln and not ln.strip().startswith(";"):
                print("  " + ln.rstrip())
        return 0

    if cmd == "restore":
        if not BAK.exists():
            print("no backup to restore")
            return 1
        shutil.copy2(BAK, CONF)
        print(f"restored {CONF.name} from backup")
        return 0

    if cmd not in ("set", "unset"):
        print(__doc__)
        return 2

    lines = read()
    s, e = section_bounds(lines)
    changed = []

    for arg in sys.argv[2:]:
        if cmd == "set":
            if "=" not in arg:
                sys.exit(f"set needs KEY=VALUE, got {arg!r}")
            k, v = arg.split("=", 1)
            new = f'"{k}" = "{v}"\n'
            rx = key_re(k)
            for i in range(s, e):
                if rx.match(lines[i]):
                    if lines[i] != new:
                        lines[i] = new
                        changed.append(k)
                    break
            else:
                lines.insert(e, new)
                e += 1
                changed.append(k + "(new)")
        else:
            rx = key_re(arg)
            for i in range(s, e):
                if rx.match(lines[i]):
                    del lines[i]
                    e -= 1
                    changed.append(arg + "(removed)")
                    break

    if changed:
        write(lines)
        print("changed: " + ", ".join(changed))
    else:
        print("no change needed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
