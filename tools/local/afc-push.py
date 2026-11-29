#!/usr/bin/env python3
"""Write a file into Madeira's guest container inside LiveContainer.

    tools/local/afc-push.py <local> <remote> [bundle-id]

The write-side sibling of afc-pull.py, and it exists for the same reason: the
component state (Documents/Components/state.json) and the Import folder have to
be reachable from the Mac without going through the app's UI, and
`pymobiledevice3 apps push` talks to the same HouseArrest service this does.

Paths are relative to the container root ("Documents/...").
"""

import asyncio
import os
import sys

from pymobiledevice3.lockdown import create_using_usbmux
from pymobiledevice3.services.house_arrest import HouseArrestService

UDID = os.environ.get("IOSDEV_UDID", "00008150-001564AE3407801C")
DEFAULT_BUNDLE = os.environ.get("LC_BUNDLE", "com.kdt.livecontainer.4CDWTGR84Z")


async def main():
    local = sys.argv[1]
    remote = sys.argv[2]
    bundle = sys.argv[3] if len(sys.argv) > 3 else DEFAULT_BUNDLE

    with open(local, "rb") as f:
        data = f.read()

    lockdown = await create_using_usbmux(serial=UDID)
    try:
        svc = await HouseArrestService.create(lockdown, bundle)
        await svc.set_file_contents(remote, data)
        info = await svc.stat(remote)
        print(f"afc-push: {len(data)} bytes -> {remote} (device size {info.get('st_size')})",
              file=sys.stderr)
    finally:
        await lockdown.close()


if __name__ == "__main__":
    asyncio.run(main())
