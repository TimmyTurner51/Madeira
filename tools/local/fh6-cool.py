#!/usr/bin/env python3
"""Actually cool the device for an A/B: STOP the game, then wait for charging to resume.

    tools/local/fh6-cool.py [--min-seconds 120] [--max-seconds 600]

Why this exists (2026-11-30, user-corrected): the documented rule is "every A/B needs
>=120 s cooling or the result is void", but nothing in the tools implemented it.
`fh6-thermal.py` never stops anything and its own docstring says readiness is decided by
CHARGING having resumed, not by a temperature -- so polling it while the title is still
running reports READY on a hot phone, because a 5 V brick can power a 17 fps game and
call that "charging". Several "cooled" windows in the async-submit A/B were therefore
spent with Forza Horizon 6 running at 17 fps the whole time.

So the gate here is two conditions, in this order, and the first one is load-bearing:

  1. the title is GONE. LiveContainer is the host, so releasing it releases the guest;
     `iosdev see` keeps printing its stale overlay text after the kill, so the only
     trustworthy answer is `process-id-for-bundle-id`, which prints nothing when dead.
  2. charging has RESUMED with the game still stopped. iOS suspends charging while the
     package is hot (`NotChargingReason` set), so this is the sensor to watch -- but it
     only means anything once nothing is drawing power.

Neither condition alone is enough: (2) without (1) is what went wrong before.

Exit 0 when both hold and --min-seconds have elapsed, 2 if the device never settles.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time

P3 = os.environ.get(
    "PYMOBILEDEVICE3",
    os.path.expanduser("~/Library/Application Support/pipx/venvs/"
                       "pymobiledevice3/bin/python"))
UDID = os.environ.get("IOSDEV_UDID", "00008150-001564AE3407801C")
LC_BUNDLE = os.environ.get("LC_BUNDLE", "com.kdt.livecontainer.4CDWTGR84Z")


def p3(*args, timeout=30):
    try:
        r = subprocess.run([P3, "-m", "pymobiledevice3", *args,
                            "--udid", UDID],
                           capture_output=True, text=True, timeout=timeout)
        return r.stdout
    except subprocess.TimeoutExpired:
        return ""


def host_pid():
    """LiveContainer's pid, or None. `0` and empty both mean not running."""
    out = p3("developer", "dvt", "process-id-for-bundle-id", LC_BUNDLE)
    digits = re.sub(r"[^0-9]", "", out)
    return None if not digits or digits.strip("0") == "" else digits


def release_host():
    """Kill LiveContainer until it stops coming back. Returns True when gone."""
    for _ in range(20):
        pid = host_pid()
        if pid is None:
            return True
        p3("developer", "dvt", "kill", pid)
        time.sleep(1)
    return host_pid() is None


def battery():
    """(charging, not_charging_reason, capacity%) or None."""
    out = p3("diagnostics", "battery", "single")
    if not out:
        return None
    m = re.search(r'"IsCharging"\s*:\s*(\d+)', out)
    r = re.search(r'"NotChargingReason"\s*:\s*(\d+)', out)
    c = re.search(r'"CurrentCapacity"\s*:\s*(\d+)', out)
    if not m:
        return None
    return (int(m.group(1)), int(r.group(1)) if r else -1,
            int(c.group(1)) if c else -1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--min-seconds", type=int, default=120)
    ap.add_argument("--max-seconds", type=int, default=600)
    ap.add_argument("--watch", type=int, default=15)
    a = ap.parse_args()

    if not release_host():
        print("fh6-cool: could NOT stop LiveContainer -- the device will not cool "
              "with the title running. Aborting.", file=sys.stderr)
        return 2
    print(f"fh6-cool: LiveContainer released (no pid); cooling for >= {a.min_seconds}s",
          file=sys.stderr)

    t0 = time.time()
    while True:
        # Re-check the host every tick: some builds relaunch it, and a relaunched
        # host may resume the last session straight back into the game.
        pid = host_pid()
        if pid is not None:
            print(f"  host came back (pid {pid}) -- releasing again", file=sys.stderr)
            release_host()
            continue

        b = battery()
        elapsed = time.time() - t0
        if b is None:
            print(f"  {elapsed:5.0f}s  battery diagnostic unavailable", file=sys.stderr)
        else:
            ch, reason, cap = b
            print(f"  {elapsed:5.0f}s  charging={ch} not-charging-reason={reason} "
                  f"charge={cap}%", file=sys.stderr)
            if elapsed >= a.min_seconds and ch == 1:
                print(f"READY: title stopped, charging resumed, {cap}%, "
                      f"{elapsed:.0f}s cooled", file=sys.stderr)
                return 0
        if elapsed >= a.max_seconds:
            print("fh6-cool: never settled; the title IS stopped, but charging did not "
                  "resume. Run anyway only if you accept a hot-device baseline.",
                  file=sys.stderr)
            return 2
        time.sleep(a.watch)


if __name__ == "__main__":
    sys.exit(main())
