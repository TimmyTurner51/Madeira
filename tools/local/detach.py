#!/usr/bin/env python3
"""Start a long-running harness in its own session so it survives tool teardown.

    tools/local/detach.py <command> [args...]

Why: `nohup cmd &` does NOT protect against the process-group kill that happens
when the launching shell/the tool call is torn down -- the SIGHUP is ignored but a
whole-group SIGTERM/SIGKILL still lands. Measured 2026-11-29: a `nohup ... &`
worldload run died at the exact minute a monitor call was backgrounded, having
written only up to "JIT requested". `start_new_session=True` puts the child in a
new session and process group, so nothing that happens to the caller can reach it.

stdout/stderr are redirected to the log path given by --log (default: the
command's basename under /tmp).
"""
import argparse
import os
import subprocess
import sys


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--log", default=None)
    ap.add_argument("cmd", nargs=argparse.REMAINDER)
    a = ap.parse_args()
    if not a.cmd:
        raise SystemExit("usage: detach.py [--log PATH] <command> [args...]")
    cmd = a.cmd
    if cmd and cmd[0] == "--":
        cmd = cmd[1:]
    log = a.log or f"/tmp/{os.path.basename(cmd[0]).replace('.sh','')}.detached.log"
    out = open(log, "wb", buffering=0)
    p = subprocess.Popen(
        cmd, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
        start_new_session=True, close_fds=True)
    print(f"detached pid={p.pid} session={p.pid} log={log}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
