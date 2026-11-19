# Iterating the whole stack with one `.wcp` push

The loop this is for: **edit, build, push one package, relaunch, read the log** — with no
app rebuild and no reinstall. On iOS that matters twice over, because a rebuild means
re-signing, re-installing into LiveContainer, and the data container surviving by luck.

`tests/host/check-wcp-library-overrides.py` pins the table below. If a part moves between
"component" and "app", that test fails.

## What a package can replace today

| Part | How | Evidence |
|---|---|---|
| ARM64EC FEX (`libarm64ecfex.dll` → `system32/xtajit64.dll`) | `Kind.fex`, layout items | `WCPComponents.swift` |
| WOW64 FEX (`libwow64fex.dll` → `system32/xtajit.dll`) | `Kind.fex` | same |
| Wine PE DLLs (`ntdll`, `kernel32`, `kernelbase`, `win32u`, …) | `Kind.wine`, `${system32}` / `${sysaa64}` / `${syswow64}` by architecture | same |
| DXIL→Metal converter (`libmetalirconverter.dylib`) | `Kind.library` + `environment = { MADEIRA_D3D12_CONVERTER = "${component}/files/lib/libmetalirconverter.dylib" }` | `madeira_ir_unix.mm`, `tools/wcp/make-library-wcp.sh` |
| Mesa / MoltenVK / KosmicKrisp (`gl/` folder) | `Kind.library` + `environment = { MADEIRA_GL_DIR = "${component}/files/lib" }` | `WineProcessBridge.m` (ml1219) |
| Vulkan driver choice | `madeira.cfg` (`vulkan = …`) | `madeira.cfg` |
| Every `environment` entry a component publishes | merged, enabled only, ordered by id, `${component}` resolved | `WCPLaunchEnvironmentStore` (ml1214) |

`ml1219` is the fix that made the `gl/` row true. `WineProcessBridge.m` wrote the bundle's
`gl/` path over `MADEIRA_GL_DIR` with `overwrite=1`, so a package could set the variable as
carefully as it liked and the app replaced it before the driver read it. It also probed for
`libOSMesa.dylib` in the bundle only, so a component that supplied the dylibs was reported as
not having them and the backend fell back to `gles`. Both now use the resolved folder, and
the log line says where it came from:

```
OpenGL backend: zink (zink bundled: 1, dir from environment)
```

## What a package cannot replace, and why

| Part | Why not |
|---|---|
| `dxmt` (d3d11/d3d10core/dxgi on Metal) | Linked into the app as a static archive (`dxmt_combined.a`), not loaded by name. Replacing it is a rebuild. If this ever becomes a dylib, add a `MADEIRA_DXMT_DIR`-style override and delete this row. |
| The Swift app itself (`Madeira.debug.dylib`) | It is the code doing the loading. `tools/deploy-app-dylib.sh` is the fast path for that, and it leaves the prefix alone. |
| Anything in the code signature | Unchanged by design; a package never touches the signature. |

## Checking a push actually took effect

A component's environment is applied by `applyEnvironment()` on the launch worker, before
`configureLaunch()`. The launch log must therefore contain, before FEX prints anything:

```
[wcp-env] MADEIRA_GL_DIR=/…/Documents/Components/<id>/files/lib
```

If it says `no enabled component exports an environment` while
`state.json` has an enabled component **with** environment keys, the app is not reading the
file the package wrote. Remember there are two `state.json` paths on a LiveContainer install
and only one is live — see `regressions-from-stock.md`.
