#!/usr/bin/env python3
"""Component precedence in wcp-install-offline.py: one live file, one enabled writer.

Why this file exists. `--enable` used to disable only "siblings", meaning components
whose IDs match after stripping a version suffix. Every FEX build has an independent
name (ml1441, ml1442, ml1448), so nothing was ever disabled between them. On device
2026-11-29 all three were enabled=True at once and all three write
lib/wine/aarch64-windows/libarm64ecfex.dll, so the run executed whichever one the app
happened to resolve -- the measurement could not be attributed to the build that was
just made. A chained-growth build ran a whole session and produced zero of its own log
markers because a different FEX was loading.

The rule now has two parts, and the second one is the general invariant: two enabled
components that write the same destination path are mutually exclusive, whatever they
are called. Components writing different files still coexist -- the D3D12 set and
wininet's httpsum must both stay on -- so this is deliberately not "one per kind".

resolve_precedence() is a pure function of the state dict; this check imports it with
the device modules stubbed, so no phone and no app are involved.
"""
from pathlib import Path
import importlib.util
import sys
import types

root = Path(__file__).resolve().parents[2]
fails = []


def check(name, ok, detail=""):
    if ok:
        print(f"ok   {name}")
    else:
        fails.append(name)
        print(f"FAIL {name}" + (f"  [{detail}]" if detail else ""))


# ---- import the installer without a device
for name in ("pymobiledevice3", "pymobiledevice3.lockdown",
             "pymobiledevice3.services", "pymobiledevice3.services.house_arrest"):
    sys.modules.setdefault(name, types.ModuleType(name))
sys.modules["pymobiledevice3.lockdown"].create_using_usbmux = lambda **k: None
sys.modules["pymobiledevice3.services.house_arrest"].HouseArrestService = object

# Execute the SOURCE, not the loader. On this machine Apple's Python keeps bytecode
# under ~/Library/Caches/com.apple.python/, keyed by mtime+size; a mutation that keeps
# the file the same length (e.g. "if want:" -> "if True:") then validates against the
# cached .pyc and runs the MUTATED code while inspect shows the pristine source. That
# produced a check that failed on an unmutated file and would have passed a real
# regression. compile() from text cannot be fooled that way.
src = (root / "tools/local/wcp-install-offline.py").read_text()
mod = types.ModuleType("wcp_install_offline")
mod.__file__ = str(root / "tools/local/wcp-install-offline.py")
exec(compile(src, mod.__file__, "exec"), mod.__dict__)

FEX_DLL = "lib/wine/aarch64-windows/libarm64ecfex.dll"
D3D12_DLL = "lib/wine/aarch64-windows/d3d12.dll"
WININET_DLL = "lib/wine/aarch64-windows/wininet.dll"


def comp(cid, kind, dests, enabled=True, suffix=""):
    return {"id": cid, "kind": kind, "enabled": enabled,
            "layout": [{"source": "files/x", "dest": d} for d in dests]}


def state(*comps):
    return {"components": list(comps)}


def enabled(st):
    return {c["id"] for c in st["components"] if c["enabled"]}


# ---- the case that actually happened: three FEX builds enabled at once
st = state(comp("ml1441-poolretain-fex-fex", "fex", [FEX_DLL]),
           comp("ml1442-boundedretain-fex-fex", "fex", [FEX_DLL]),
           comp("ml1448-chaingrowth-fex-fex", "fex", [FEX_DLL]))
gone = mod.resolve_precedence(st, "ml1448-chaingrowth-fex-fex", "fex", "fex-fex", True)
check("independently named FEX builds are all disabled but the new one",
      enabled(st) == {"ml1448-chaingrowth-fex-fex"}, f"still on: {enabled(st)}")
check("both other FEX builds are reported", len(gone) == 2, f"{gone}")
check("the reason names the shared file", all(FEX_DLL in g for g in gone), f"{gone}")

# ---- the device's real spelling: one package writes ${system32}, the other
#      ${sysarm64ec}, and in an ARM64EC session those are the same directory. This
#      is the pair that survived the first version of the rule and left ml1441 on.
st = state(comp("ml1441-poolretain-fex-fex", "fex", ["${sysarm64ec}/xtajit64.dll"]),
           comp("ml1448-chaingrowth-fex-fex", "fex", ["${system32}/xtajit64.dll"]))
gone = mod.resolve_precedence(st, "ml1448-chaingrowth-fex-fex", "fex", "fex-fex", True)
check("${system32} and ${sysarm64ec} spellings collide",
      enabled(st) == {"ml1448-chaingrowth-fex-fex"}, f"still on: {enabled(st)}")
check("...and the collision is reported", len(gone) == 1, f"{gone}")

# ---- different folder tokens stay different: ${syswow64} is a separate directory
st = state(comp("other-fex-fex", "fex", ["${syswow64}/xtajit64.dll"]),
           comp("ml1448-chaingrowth-fex-fex", "fex", ["${system32}/xtajit64.dll"]))
gone = mod.resolve_precedence(st, "ml1448-chaingrowth-fex-fex", "fex", "fex-fex", True)
check("a different folder token is not a collision",
      enabled(st) == {"other-fex-fex", "ml1448-chaingrowth-fex-fex"}, f"{enabled(st)}")

# ---- different files must coexist: this is the regression that would break the
#      D3D12 evidence every run depends on
st = state(comp("Madeira-D3D12-v7-pe-wine", "wine", [D3D12_DLL]),
           comp("ml1438-httpsum-pe-wine", "wine", [WININET_DLL]))
gone = mod.resolve_precedence(st, "ml1438-httpsum-pe-wine", "wine", "pe-wine", True)
check("components writing different files stay enabled",
      enabled(st) == {"Madeira-D3D12-v7-pe-wine", "ml1438-httpsum-pe-wine"}, f"{enabled(st)}")
check("nothing is reported disabled when nothing clashes", gone == [], f"{gone}")

# ---- a disabled component is left alone (it is not shadowing anything)
st = state(comp("ml1441-poolretain-fex-fex", "fex", [FEX_DLL], enabled=False),
           comp("ml1448-chaingrowth-fex-fex", "fex", [FEX_DLL]))
gone = mod.resolve_precedence(st, "ml1448-chaingrowth-fex-fex", "fex", "fex-fex", True)
check("an already-disabled component is not re-reported", gone == [], f"{gone}")

# ---- the original rule still works: same family, version bump
st = state(comp("Madeira-D3D12-v6-pe-wine", "wine", ["lib/x/v6.dll"]),
           comp("Madeira-D3D12-v7-pe-wine", "wine", [D3D12_DLL]))
gone = mod.resolve_precedence(st, "Madeira-D3D12-v7-pe-wine", "wine", "pe-wine", True)
check("an older version of the same component is disabled",
      enabled(st) == {"Madeira-D3D12-v7-pe-wine"}, f"{enabled(st)}")

# ---- --disable must never cascade: disabling a component cannot disable others
st = state(comp("ml1441-poolretain-fex-fex", "fex", [FEX_DLL]),
           comp("ml1448-chaingrowth-fex-fex", "fex", [FEX_DLL], enabled=False))
gone = mod.resolve_precedence(st, "ml1448-chaingrowth-fex-fex", "fex", "fex-fex", False)
check("--disable leaves the other components alone",
      enabled(st) == {"ml1441-poolretain-fex-fex"}, f"{enabled(st)}")

# ---- a component with no layout cannot disable anything by accident
st = state(comp("ml1441-poolretain-fex-fex", "fex", [FEX_DLL]),
           {"id": "empty-fex-fex", "kind": "fex", "enabled": True, "layout": []})
gone = mod.resolve_precedence(st, "empty-fex-fex", "fex", "fex-fex", True)
check("a component with no destinations disables nothing", gone == [], f"{gone}")

print()
if fails:
    print(f"{len(fails)} failed: " + ", ".join(fails))
    raise SystemExit(1)
print("all component-precedence checks passed")
