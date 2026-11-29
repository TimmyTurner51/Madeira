#!/usr/bin/env python3
"""Poll the device's thermal/charge state while it cools, one handshake per tick.

    tools/local/fh6-thermal.py [--watch SECONDS] [--ticks N]

Prints `HH:MM:SS temp=C charge=% charging=0|1`. Why it exists: charging is
suspendable by iOS on temperature, so "plugged in" does not mean "charging" and
"waiting" does not mean "cooling". Measured 2026-11-29 00:25 with the device off
and a 5 V brick attached:

    AverageBattSkinTemp 40 degC
    TimeChargingThermallyLimited 1862 s
    IsCharging 0        CurrentCapacity 24 %

i.e. iOS had paused charging for half an hour, so the only way to know a run may
start is to watch the skin temperature fall and IsCharging come back. A single
`diagnostics battery single` dump carries all of it; doing three separate calls
per tick (as the first version did) tripled the handshakes and the loop fell
behind the clock.

Exit code 0 after --ticks polls, 2 if it never cooled (see COOL_TEMP).
"""
import argparse
import json
import os
import subprocess
import sys
import time

P3 = os.environ.get(
    "PYMOBILEDEVICE3",
    os.path.expanduser("~/Library/Application Support/pipx/venvs/"
                       "pymobiledevice3/bin/python"))

# Readiness is decided by CHARGING having resumed, not by a temperature.
#
# `AverageBattSkinTemp` is a battery skin probe, not an SoC thermal sensor, and it
# reads a flat 40 C while the device charges normally -- gating on it (as the
# first version did, at <=38 C) waits forever on a device that is already cool.
# Measured 2026-11-29 00:36 with the device idle and charging: skin 40 C,
# IsCharging 1, TimeChargingThermallyLimited 0 s, SystemPowerIn 2321 mW. Half an
# hour earlier, while genuinely hot: IsCharging 0, thermally limited 1862 s,
# SystemPowerIn 720 mW. So the reliable pair is:
#
#   hot  -> IsCharging 0 and thermally-limited climbing (iOS suspends charging)
#   cool -> IsCharging 1 and thermally-limited 0 (full charge current accepted)
#
# The battery JSON exposes no thermal-pressure key at all (verified: the only
# temp keys are Battery*/AverageBattSkinTemp/AverageBattVirtualTemp), so the
# in-run throttling check has to come from the app's own ProcessInfo.thermalState
# (`thermal_state()` in fh6-worldload.sh), not from here.
COOL_CHARGE = 25        # percent; below this a long run risks dying mid-test
SKIN_TEMP_HOT = 45      # advisory only: warn, do not block
POWER_MIN_MW = 1000     # full charge current accepted = iOS is not derating


def read_state():
    out = subprocess.run([P3, "-m", "pymobiledevice3", "diagnostics",
                          "battery", "single"],
                         capture_output=True, text=True, timeout=60)
    if out.returncode != 0:
        return None
    try:
        d = json.loads(out.stdout)
    except json.JSONDecodeError:
        return None
    # The keys do NOT live at one fixed depth: `AverageBattSkinTemp` sits several
    # dictionaries deep (next to the per-sample Battery*Temp keys), while
    # CurrentCapacity and IsCharging are at the top. Walk the whole tree.
    def find(node, names):
        if isinstance(node, dict):
            for n in names:
                if n in node and not isinstance(node[n], (dict, list)):
                    return node[n]
            for v in node.values():
                hit = find(v, names)
                if hit is not None:
                    return hit
        elif isinstance(node, list):
            for v in node:
                hit = find(v, names)
                if hit is not None:
                    return hit
        return None

    def pick(*names):
        return find(d, names)
    return {
        "temp": pick("AverageBattSkinTemp"),
        "charge": pick("CurrentCapacity"),
        "charging": pick("IsCharging"),
        "limit_s": pick("TimeChargingThermallyLimited"),
        "power_mw": pick("SystemPowerIn"),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--watch", type=int, default=120, help="seconds between polls")
    ap.add_argument("--ticks", type=int, default=0, help="0 = until cool")
    ap.add_argument("--charge", type=int, default=COOL_CHARGE,
                    help=f"ready at or above this charge percent (default {COOL_CHARGE})")
    a = ap.parse_args()

    cooled = 0
    tick = 0
    while True:
        st = read_state()
        stamp = time.strftime("%H:%M:%S")
        if st is None:
            print(f"{stamp} (device unreachable)", flush=True)
        else:
            t, c, ch = st["temp"], st["charge"], st["charging"]
            pw, lim = st["power_mw"], st["limit_s"]
            print(f"{stamp} skin={t}C charge={c}% charging={ch} "
                  f"power={pw}mW thermal-limited={lim}s", flush=True)
            # Cool = iOS resumed charging and is not derating it.
            cool = (ch in (1, True)) and not (isinstance(lim, int) and lim > 0)
            charged = (isinstance(c, int) and c >= a.charge)
            if isinstance(t, int) and t >= SKIN_TEMP_HOT:
                print(f"{stamp}  note: battery skin {t}C is warm "
                      f"(advisory only, not a throttle signal)", flush=True)
            if cool and charged:
                cooled += 1
                if cooled >= 2:
                    print(f"{stamp} READY: charging resumed, {c}%, "
                          f"no thermal limit, power {pw} mW", flush=True)
                    return 0
            else:
                cooled = 0
        tick += 1
        if a.ticks and tick >= a.ticks:
            return 0
        time.sleep(a.watch)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
