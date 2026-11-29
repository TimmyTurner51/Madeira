#!/usr/bin/env python3
"""Push a file into Madeira's guest container inside LiveContainer.

    tools/local/afc-put.py <local> <remote> [bundle-id]

The counterpart of afc-pull.py (see its docstring for why HouseArrest is used
rather than `pymobiledevice3 apps push`, and for the AFC hard-link restriction).

`iosdev app-put` hangs against this container even while the app is running, so
config changes go through the same service the log pull uses.
"""
import asyncio
import os
import sys

from pymobiledevice3.lockdown import create_using_usbmux
from pymobiledevice3.services.house_arrest import HouseArrestService

UDID = os.environ.get("IOSDEV_UDID", "00008150-001564AE3407801C")
DEFAULT_BUNDLE = os.environ.get("LC_BUNDLE", "com.kdt.livecontainer.4CDWTGR84Z")


async def main():
    local, remote = sys.argv[1], sys.argv[2]
    bundle = sys.argv[3] if len(sys.argv) > 3 else DEFAULT_BUNDLE
    with open(local, "rb") as f:
        data = f.read()
    lockdown = await create_using_usbmux(serial=UDID)
    try:
        svc = await HouseArrestService.create(lockdown, bundle)
        try:
            await svc.rm_single(remote, force=True)
        except Exception:
            pass
        await svc.push(local, remote, progress_bar=False)
        info = await svc.stat(remote)
        size = int(info.get("st_size") or 0)
        print(f"afc-put: {len(data)} bytes -> {remote} (device reports {size})",
              file=sys.stderr)
        if size != len(data):
            print("afc-put: SIZE MISMATCH", file=sys.stderr)
            return 1
    finally:
        await lockdown.close()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
