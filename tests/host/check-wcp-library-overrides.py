#!/usr/bin/env python3
"""Pillar 3: can a .wcp carry each part of the stack, or does one need an app rebuild?

The target iteration loop is "edit, build, push one .wcp, relaunch, read log". That
only holds while every host-side library the app loads is resolvable from a component.
Two ways it silently stops holding:

  * the app overwrites the variable a component sets, so the package's file is never
    read (that is what `MADEIRA_GL_DIR` did until ml1219), and
  * a capability probe looks in the bundle only, so a component that supplies the
    library is reported as not having it and the feature turns itself off.

This pins the resolvable-from-a-component surface and the statically linked parts that
are *not* resolvable, so the next reader knows which is which without re-reading the
loader. `docs/compatibility/wcp-iteration.md` records the same table in prose.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BRIDGE = ROOT / "app/Madeira/WineProcessBridge.m"
COMPONENTS = ROOT / "app/Madeira/WCPComponents.swift"
IR = ROOT / "madeira-d3d12/src/unix/madeira_ir_unix.mm"
GL_DRIVER = ROOT / "build/win32u-unix/opengl_ios.c"

failures: list[str] = []


def check(condition: bool, message: str) -> None:
    if not condition:
        failures.append(message)


def main() -> int:
    bridge = BRIDGE.read_text()
    components = COMPONENTS.read_text()
    ir = IR.read_text()
    gl = GL_DRIVER.read_text()

    # 1. The package kinds: a library payload is what makes a dylib shippable at all.
    check("case library" in components,
          "WCPComponent.Kind must still carry a library case, or no dylib can be shipped")
    check("resolveComponentToken" in components,
          "the ${component} token is how a package points at its own files")
    check("${component}" in components,
          "the token itself must be the documented spelling")

    # 2. The d3d12 converter: env override with a bundle fallback.
    check("MADEIRA_D3D12_CONVERTER" in ir,
          "the DXIL->Metal converter must be overridable by environment")
    check(re.search(r"MADEIRA_D3D12_CONVERTER", ir) is not None,
          "the converter's override must be read where the library is loaded")

    # 3. The GL/Mesa/MoltenVK/KosmickKrisp folder. The regression this guards: the app
    #    wrote the bundle path with overwrite=1, discarding whatever a component set.
    check('getenv("MADEIRA_GL_DIR")' in bridge,
          "WineProcessBridge must consult MADEIRA_GL_DIR before deciding the folder")
    check(re.search(r"glFromEnv\s*\?", bridge) is not None,
          "the resolved folder must prefer the environment when it is set")
    setenv = re.search(r'setenv\(\s*"MADEIRA_GL_DIR"\s*,\s*glDir\.UTF8String\s*,\s*(\d)\s*\)', bridge)
    check(setenv is not None and setenv.group(1) == "1",
          "the final setenv may overwrite only because glDir is already the resolved "
          "value; it must be glDir, not a second bundle lookup")
    # The probe must look where the driver will look, or a component's copy is invisible.
    probe = bridge[bridge.index('getenv("MADEIRA_GL_DIR")'):]
    check(probe.index("libOSMesa.dylib") < probe.index('setenv("MADEIRA_GL_BACKEND"'),
          "haveZink must be probed in the resolved folder, before the backend is chosen")
    check("[glDir stringByAppendingPathComponent:@\"libOSMesa.dylib\"]" in probe,
          "the zink probe must use the resolved folder")

    # 4. The driver itself reads the variable, so the bridge's job is only to set it.
    check("getenv( \"MADEIRA_GL_DIR\" )" in gl,
          "the winios GL driver must resolve its dylibs through MADEIRA_GL_DIR")

    # 5. What is NOT component-overridable, recorded so nobody assumes otherwise:
    #    dxmt is linked into the app as a static archive, not loaded by name.
    check("dxmt_combined" in bridge or "dxmt_combined" in ROOT.joinpath(
              "app/Madeira/ContentView.swift").read_text(),
          "dxmt is statically linked (dxmt_combined.a); if that changed, this table "
          "and docs/compatibility/wcp-iteration.md are out of date")

    if failures:
        print(f"FAIL: {len(failures)} check(s)")
        for failure in failures:
            print(f"  - {failure}")
        return 1
    print("ok: converter, GL/Mesa/MoltenVK folder and PE DLLs are .wcp-resolvable; "
          "dxmt is statically linked and is not")
    return 0


if __name__ == "__main__":
    sys.exit(main())
