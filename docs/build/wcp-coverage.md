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
| Any DLL in `arm64ec-windows/`, `aarch64-windows/`, `i386-windows/`, **including `ntdll.dll`** for the ARM64EC session | `${system32}` / `${aarch64}` / `${syswow64}` entries; `make-wine-wcp.sh` builds this from rebuilt DLLs. ntdll needs `ios_prefix_ntdll()`, which is in place — see below. |
| `xtajit64.dll` — the ARM64EC FEX module | `${system32}/xtajit64.dll`; `make-fex-wcp.sh` plus `push-fex-to-device.sh` |
| `libwow64fex.dll` — the WOW64 FEX module | same package |
| Any extra PE DLL a component wants to add | any of the four tokens |
| FEX/vkd3d/Wine environment | the component's `environment` dictionary |

## ntdll: through the prefix now, by one loader change

`ntdll.dll` does not resolve through the ordinary DLL search — the loader is already inside it
— so `load_ntdll()` and `ios_load_child_ec_ntdll()` used to build a host path under the app
binary's own `<arch>-windows` farm and nothing else. That made `${system32}/ntdll.dll` inert
and put the whole PE side of ntdll (where `[dec-map]`, `[game-iat]`, `[ud-stub]` and
`[ki-path]` live) permanently behind an app rebuild.

`ios_prefix_ntdll()` (build/ntdll-unix/loader_ios.c) removes that for the ARM64EC session and
its EC child: it prefers `<prefix>/drive_c/windows/system32/ntdll.dll` when that file exists,
and falls back to the bundle farm otherwise. The default is unchanged, because the bridge
symlinks that prefix file to the same bundle copy at every session start — the same bytes are
mapped unless something deliberately replaced them.

So a `.wcp` carrying an ntdll now works, `make-wine-wcp.sh` packages one, and the session log
says which file loaded:

```
[ntdll-src] session: prefix override /private/var/.../Documents/wine/drive_c/windows/system32/ntdll.dll
[ntdll-src] session: bundle /private/var/.../Madeira.app/arm64ec-windows/ntdll.dll
```

Two limits remain, and they are real:

- **`build/ntdll-unix/*.c` still needs a rebuild.** That is the unix half, statically linked
  into `libntdll_unix.a`; no packaging reaches it. The PE half (`wine/dlls/ntdll/*.c`) is the
  one that carries the decryption probes, and that half is now a package push.
- **The WOW64/i386 child still reads its own farm.** Its `system32` is `syswow64`, not this
  path, so `load_wow64_ntdll()` is deliberately untouched: getting that mapping wrong would
  break WOW64 for no gain here. A 32-bit game still needs a rebuild to change its ntdll.

`xtajit64.dll` remains contested rather than solved: `loader.c` asks for the Windows path (the
prefix link, and the FH6 logs show it taken), while `486d167` measured the bundle copy winning
and `ec51242` measured the component winning. Both push scripts therefore write both copies,
and a test that matters should read the hash or `rev=` from the log rather than assume.

One PE is left in the same shape as ntdll was, and deliberately so: `apisetschema.dll` is
mapped by `map_apiset_schema` from `<dll_dir><pe_dir>/apisetschema.dll`
(`loader_ios.c`), so a `${system32}` link does not reach it either. It was not changed with
ntdll because nothing in the Forza investigation touches the API-set contract, it is
architecture-critical (a bad one breaks every DLL load), and there is no measured pain
behind it — which is the same test that justified ntdll and does not justify this. If a game
ever needs an apisetschema probe, it is the same ~15-line change plus the machine guard.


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
last several runs could be turned around quickly — but through the push script's bundle
write, not through a `.wcp`.
