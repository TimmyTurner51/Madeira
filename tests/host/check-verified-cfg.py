#!/usr/bin/env python3
"""The verified-working FH6 guest config keeps the settings that make it work.

Why this is a check and not a comment. On 2026-11-29 the device's madeira.cfg was
found holding 84 keys with `default-buffer-swap=0`, `swap-images=0`, `f6-rar=0`,
`fence-chain=1`, `barrier-render=1` and none of the `*_X64` fast paths. The game
presented zero frames for hours, and each launch also died at ~38 s inside
libobjc. Restoring those keys (and leaving `FEX_POOL_RETAIN` unset) gave 294 s,
600 presents, 36-40 fps, 0 aborts.

So the file is load-bearing, and the failure it prevents is silent: nothing errors,
the game simply never presents. These checks pin the keys that were missing, and
pin the absence of the one setting known to re-break the same config.
"""
from pathlib import Path
import re

root = Path(__file__).resolve().parents[2]
cfg_path = root / "configs/madeira.fh6-verified.cfg"
fails = []


def check(name, ok, detail=""):
    if ok:
        print(f"ok   {name}")
    else:
        fails.append(name)
        print(f"FAIL {name}" + (f"  [{detail}]" if detail else ""))


def keys(text):
    """Active `key = value` pairs, ignoring the comment header."""
    out = {}
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def problems(text):
    """Everything wrong with a candidate config, as a list of reasons."""
    k = keys(text)
    bad = []
    # The five that were lost. Each one independently stops presentation.
    for name, want in (("default-buffer-swap", "1"), ("swap-images", "1"),
                       ("f6-rar", "1"), ("fence-chain", "6"),
                       ("barrier-render", "0")):
        if k.get(name) != want:
            bad.append(f"{name}={k.get(name, '<missing>')} (want {want})")
    # The *_X64 fast paths, absent as a family.
    for name in ("env.MADEIRA_CS_X64", "env.MADEIRA_MEM_X64", "env.MADEIRA_SRW_X64",
                 "env.MADEIRA_SYNC_LEAN", "env.MADEIRA_TLS_X64", "env.MADEIRA_BLOCK_RING"):
        if k.get(name) != "1":
            bad.append(f"{name}={k.get(name, '<missing>')} (want 1)")
    if k.get("env.FEX_DYNAMICL1CACHE") != "1":
        bad.append("env.FEX_DYNAMICL1CACHE is not 1")
    if k.get("env.MADEIRA_X64_IMAGE_NOCOPY") != "1":
        bad.append("MADEIRA_X64_IMAGE_NOCOPY is not 1 (the boot fix, 9.67)")
    # Retention must stay UNSET: switched on, it re-breaks this very file.
    if k.get("env.FEX_POOL_RETAIN") not in (None, "0"):
        bad.append(f"env.FEX_POOL_RETAIN={k['env.FEX_POOL_RETAIN']} (must be unset or 0)")
    return bad


text = cfg_path.read_text()
k = keys(text)

check("the verified config exists and is not empty", len(k) > 50, f"{len(k)} keys")
check("it carries the settings whose loss stopped all presentation", not problems(text),
      "; ".join(problems(text))[:200])
check("retention is not switched on anywhere in it",
      k.get("env.FEX_POOL_RETAIN") is None, k.get("env.FEX_POOL_RETAIN"))
check("the header records the evidence and how to install it",
      "294 s" in text and "afc-push.py" in text)

# The checks must bite. Each mutation is one of the real failure modes.
mutations = {
    "default-buffer-swap back to 0": text.replace("default-buffer-swap = 1", "default-buffer-swap = 0"),
    "f6-rar dropped": "\n".join(l for l in text.splitlines() if not l.startswith("f6-rar")),
    "fence-chain back to 1": text.replace("fence-chain = 6", "fence-chain = 1"),
    "barrier-render back to 1": text.replace("barrier-render = 0", "barrier-render = 1"),
    "retention switched on": text + "\nenv.FEX_POOL_RETAIN = 1\n",
    "MADEIRA_TLS_X64 dropped":
        "\n".join(l for l in text.splitlines() if not l.startswith("env.MADEIRA_TLS_X64")),
}
for label, mutated in mutations.items():
    check(f"mutation is caught: {label}", bool(problems(mutated)))

# And the reverse control: an unmodified copy must pass, or the checks are vacuous.
check("control: the file as committed passes the same predicate", not problems(text))

print()
if fails:
    print(f"{len(fails)} failed: " + ", ".join(fails))
    raise SystemExit(1)
print(f"all verified-config checks passed ({len(k)} active keys)")
