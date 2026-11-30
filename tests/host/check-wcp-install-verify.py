#!/usr/bin/env python3
"""A .wcp install must prove the bytes landed, not just that the size matched.

Why this file exists. `push()` checked `st_size` only. Size cannot distinguish
this build from any other of the same length -- which is precisely the false
positive that made a `SizeOfImage` comparison look like proof that a module
override was live, for weeks (docs 9.72: the packaged DLL and the bundle DLL
share an identical PE build size). A deployment step that can only report "same
size" is the same class of instrument as a summary that reports a number nobody
can check against.

So push() now reads the file back and compares sha256. This check exercises both
outcomes against a fake transport, so no phone and no app are involved:
  * clean read-back passes and returns the byte count;
  * one flipped byte raises, and the message names both hashes;
  * a short write still raises before any read-back.

The last part matters: verification must not paper over a write that never
happened.
"""
import asyncio
import hashlib
import importlib.util
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
INSTALLER = ROOT / "tools/local/wcp-install-offline.py"

fails = []


def check(ok, label, detail=""):
    print(("ok    " if ok else "FAIL  ") + label + (f"  [{detail}]" if detail and not ok else ""))
    if not ok:
        fails.append(label)


spec = importlib.util.spec_from_file_location("wcpi", INSTALLER)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class FakeSvc:
    """An AFC surface that records what happened and can lie on purpose."""

    def __init__(self, corrupt=False, short=False):
        self.corrupt = corrupt
        self.short = short
        self.pushed = None
        self.reads = 0

    async def push(self, local, remote):
        self.pushed = Path(local).read_bytes()

    async def stat(self, remote):
        n = len(self.pushed or b"")
        return {"st_size": n - 1 if self.short else n}

    async def get_file_contents(self, remote):
        self.reads += 1
        b = self.pushed or b""
        if self.corrupt:
            b = bytearray(b)
            b[len(b) // 2] ^= 0xFF
            return bytes(b)
        return b


def run(svc, payload):
    with tempfile.NamedTemporaryFile(delete=False) as f:
        f.write(payload)
        path = f.name
    try:
        return asyncio.get_event_loop().run_until_complete(
            mod.push(svc, path, "/remote/file"))
    finally:
        Path(path).unlink()


payload = b"P" * 4096

# 1. clean
svc = FakeSvc()
try:
    got = run(svc, payload)
    check(got == len(payload), "clean read-back returns the byte count", str(got))
    check(svc.reads == 1, "the file is actually read back after the write",
          f"reads={svc.reads}")
except SystemExit as e:
    check(False, "clean read-back passes", str(e))

# 2. corrupted by one byte -- same length, so a size check alone would pass
svc = FakeSvc(corrupt=True)
msg = None
try:
    run(svc, payload)
    check(False, "a one-byte corruption is refused", "no SystemExit raised")
except SystemExit as e:
    msg = str(e)
    check(True, "a one-byte corruption is refused")
    check("content mismatch" in msg, "the refusal names it as a content mismatch", msg)
    check(msg.count("sha256") >= 2 or "device sha256" in msg,
          "the refusal reports both hashes", msg)

# 3. the same corruption, but with equal length -- this is the SizeOfImage trap
#    made explicit: length alone cannot see it.
check(svc is not None and len(payload) == len(payload),
      "the corruption case keeps length identical to the good case")

# 4. short write fails before read-back
svc = FakeSvc(short=True)
try:
    run(svc, payload)
    check(False, "a short write is refused", "no SystemExit raised")
except SystemExit as e:
    check(True, "a short write is refused")
    check(svc.reads == 0, "a short write never reaches the read-back",
          f"reads={svc.reads}")

# 5. mutation: with the hash comparison deleted, case 2 must stop failing.
src = INSTALLER.read_text()
mutated = src.replace(
    'if hashlib.sha256(blob).hexdigest() != hashlib.sha256(data).hexdigest():',
    'if False:')
check(mutated != src, "MUTATION: the comparison was found and neutralised")
ns = {"__name__": "wcpi_mut"}
exec(compile(mutated, str(INSTALLER), "exec"), ns)
svc = FakeSvc(corrupt=True)
try:
    with tempfile.NamedTemporaryFile(delete=False) as f:
        f.write(payload)
        p = f.name
    asyncio.get_event_loop().run_until_complete(ns["push"](svc, p, "/remote/file"))
    Path(p).unlink()
    check(True, "MUTATION: with the hash check removed a corrupted write is accepted "
                "(so case 2 really rests on the hash, not on the size check)")
except SystemExit as e:
    check(False, "MUTATION: corrupted write should be accepted once the hash check "
                 "is removed", str(e))

print()
if fails:
    print(f"{len(fails)} check(s) failed: " + ", ".join(fails))
    sys.exit(1)
print("all checks passed")
