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
| Any DLL in `arm64ec-windows/`, `aarch64-windows/`, `i386-windows/` **except `ntdll.dll`** (see the trap below) | `${system32}` / `${aarch64}` / `${syswow64}` entries; `make-wine-wcp.sh` builds this from rebuilt DLLs |
| `xtajit64.dll` — the ARM64EC FEX module | `${system32}/xtajit64.dll`; `make-fex-wcp.sh` plus `push-fex-to-device.sh` |
| `libwow64fex.dll` — the WOW64 FEX module | same package |
| Any extra PE DLL a component wants to add | any of the four tokens |
| FEX/vkd3d/Wine environment | the component's `environment` dictionary |

## The trap: a prefix link is not always the file that loads

The trap has two grades, and the difference matters:

- **`ntdll.dll` — the prefix link is definitively inert.** Both the session image and the
  32-bit child's are opened by absolute path `dll_dir/<arch>-windows/ntdll.dll`, where
  `dll_dir` is the app binary's own directory (`build/ntdll-unix/loader_ios.c`: `load_ntdll`,
  `load_ec_child_ntdll`). Nothing reads the link. `docs/COMPONENTS.md` states this correctly;
  this document previously did not, and that was wrong.
- **`xtajit64.dll` — contested, so the push script writes both.** `wine/dlls/ntdll/loader.c`
  asks for the *Windows* path `C:\windows\system32\xtajit64.dll`, which is the prefix link,
  and the FH6 record's `[wcp] 2 enabled package(s): 8 links` line shows that path being taken.
  But commit `486d167` measured the bundle's stale copy winning instead, and later `ec51242`
  measured the component overriding the bundle. Both observations are in the history because
  the answer is not stable — so `push-fex-to-device.sh` writes the component *and*
  `Documents/Applications/<appid>/arm64ec-windows/`, and a test that matters should confirm
  which file loaded (`rev=` / hash in the log) rather than assume.

The consequence is the important part. **Any iteration on the PE half of ntdll**
(`wine/dlls/ntdll/*.c`, where `[dec-map]`, `[game-iat]`, `[ud-stub]` and `[ki-path]` live)
goes through `tools/wcp/push-wine-to-device.sh`, which skips the prefix link for ntdll
entirely and writes

```
Documents/Applications/com.willfaust.madeora.app/arm64ec-windows/ntdll.dll
```

instead. That path only exists because LiveContainer keeps the whole guest app writable; on a
normal install it does not, and then ntdll is an app rebuild.

`make-wine-wcp.sh` now refuses an ntdll with an explanation, because it used to package one
into `${system32}/ntdll.dll` where it did nothing — which is how a dozen builds came to test a
stale loader. Use the push script for ntdll; use a `.wcp` for everything else.

Consequence for how experiments are shaped: the decryption probes are ntdll, so they are
cheaper than an app rebuild only because of the LiveContainer channel, not because of the
component system.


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
