# What a `.wcp` component can and cannot replace

Short answer: **every Windows PE file already works, and nothing loaded by dyld ever will.**
That split is not a limitation of the packaging code — it is the difference between a file
that Wine reads as data and a file the kernel maps as executable code.

`docs/compatibility/regressions-from-stock.md` covers what changed; this covers what you can
iterate without rebuilding the app.

## The mechanism

`app/Madeira/WineProcessBridge.m` (`madeira_apply_wcp_components`) walks
`Documents/Components/state.json` and, for each enabled component, symlinks each `layout`
entry into the prefix:

| Token | Resolves to |
|---|---|
| `${system32}` | `drive_c/windows/system32` |
| `${syswow64}` | `drive_c/windows/syswow64` |
| `${sysx64}` | `drive_c/windows/sysx64` |
| `${sysaa64}` | `drive_c/windows/sysaa64` |
| `${aarch64}` | `system32` in an aarch64 session, `sysaa64` in an ARM64EC one |

It runs **after** the bundle's own link pass, so an imported file wins for that session.
`madeira_clear_wcp_links` first removes every link that points into `Documents/Components`,
so disabling a package brings the bundled file back at the next launch. A component's
`environment` dictionary is exported before Wine starts, which is how a FEX package carries
its own switches.

## Replaceable today — no app rebuild

| Surface | How |
|---|---|
| Every DLL in `arm64ec-windows/`, `aarch64-windows/`, `i386-windows/` | `${system32}` / `${aarch64}` / `${syswow64}` entries; `make-wine-wcp.sh` builds this from rebuilt DLLs |
| `xtajit64.dll` — the ARM64EC FEX module | `${system32}/xtajit64.dll`; `make-fex-wcp.sh` plus `push-fex-to-device.sh` |
| `libwow64fex.dll` — the WOW64 FEX module | same package |
| Any extra PE DLL a component wants to add | any of the four tokens |
| FEX/vkd3d/Wine environment | the component's `environment` dictionary |
| The PE half of ntdll (`wine/dlls/ntdll/*.c`) | `${system32}/ntdll.dll` — this is where the `[dec-map]`, `[game-iat]`, `[ud-stub]` and `[ki-path]` probes live |

So the Forza work's FEX changes, Wine PE DLL changes and every decryption probe are all
pushable. The loop `edit → build → push .wcp → relaunch → read log` already exists for them.

## Not replaceable, and why

| Surface | Why not |
|---|---|
| `build/ntdll-unix/*.c` (`virtual_ios.c`, `signal_arm64_ios.c`, …) | Compiled to `app/Madeira/libntdll_unix.a` and **statically linked into the app binary** (`build/ntdll-unix/build.sh`). Replacing it means replacing the executable. |
| `gl/libMoltenVK.dylib`, `gl/libOSMesa.dylib`, `gl/libvulkan_kosmickrisp.dylib` | Mapped by `dyld`, covered by the app's code signature. A file dropped in `Documents` is unsigned, and iOS refuses to map it. |
| `x86_64-opengl/*`, `vulkan/arm64ec-windows/*` | Bundle resources. The Vulkan pair *can* be redirected: `vulkan = <path>.dylib` in `madeira.cfg` accepts an absolute path, so a dylib already inside the bundle can be chosen without a code change — but a new unsigned dylib still cannot be loaded. |
| The Swift/ObjC app itself | Obviously. |

### The one thing worth knowing about the unix half

There are only ~14 `unixcall_*` entry points on the ios-specific PE→unix boundary, so
splitting `libntdll_unix.a` into a loadable module is not a huge code change. It is still
the wrong change on a device that is not jailbroken: **iOS will not `dlopen` an unsigned
dylib**, so every iteration would need re-signing and reinstalling — exactly the cost that
making it a module was meant to avoid. A jailed device constrains this, not Madeira.

That is the honest answer to "can we make a dylib not hardcoded so a `.wcp` handles
everything": for `dyld`-loaded code, no, and no amount of packaging work changes it.

## Practical consequence for the current investigation

The remaining Forza Horizon 6 question spans both halves:

- Anything in `wine/dlls/ntdll/` — pushable, seconds per iteration.
- Anything in `build/ntdll-unix/` — a full app rebuild and reinstall.

So experiments should be shaped to land on the PE side where possible. The KiUser path, the
`#UD` classification and the decrypt-map probes are all PE-side already, which is why the
last several runs could be turned around quickly.
