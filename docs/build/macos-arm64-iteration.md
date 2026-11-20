# Running Madeira's engine on macOS arm64 (FEX locally, not Rosetta)

Status: **feasibility measured 2026-11-19; not built yet.** This file exists so the
next session starts from the measurements instead of re-deriving the architecture.

## Why this is the right local target

Testing the game through CrossOver on this Mac was a *wrong-turn* reference: CrossOver
is `x86_64-unix` under **Rosetta** with **D3DMetal**, while the device is `aarch64`
iOS with Madeira's own **FEX ARM64EC** and **dxmt**. A CrossOver result therefore says
nothing about the phone. Two facts make Madeira-on-macOS much closer than it looks:

1. **FEX is a guest-side component, not a host one.** In this tree FEX builds as
   Windows ARM64EC PE code (`FEX/Source/Windows/{ARM64EC,WOW64}`, `wine_builtin.bin`).
   It runs *inside* the ARM64EC Wine process and emulates x86-64 using Windows APIs
   that Wine supplies. It performs no host syscalls of its own, so it does not care
   whether the host is iOS or macOS.
2. **The PE farms are host-independent.** Everything under a `<arch>-windows`
   directory (including `aarch64-windows/`, which is the ARM64EC Wine + FEX) is
   Windows PE. It needs no recompilation for a different host.

So the only host-specific code is Wine's **unix** side, and in this repo that is not
built by Wine's configure: `build/ntdll-unix/build.sh` compiles ~18 C files directly
with `xcrun --sdk iphoneos clang -arch arm64`. Swapping the SDK is a small, local edit.

## Measurement: how much of the unix side already compiles for macOS

Compiled the real files with the real flags from `build/ntdll-unix/build.sh`, changing
only `--sdk iphoneos` → `--sdk macosx`, `-miphoneos-version-min=17.0` →
`-mmacosx-version-min=14.0`:

| file | macOS arm64 result |
|---|---|
| `virtual_ios.c` (39,743 lines, the memory manager) | **clean** after one rename |
| `signal_arm64_ios.c` | **clean** |
| `thread_ios.c` | **clean** |
| `process_ios.c` | **clean** |
| `server_ios.c` | **clean** |
| `env_ios.c` | **clean** |
| `loader_ios.c` | 2 errors, both only because `-DBINDIR` / `-DSYSTEMDLLPATH` were omitted from the test line (the real script passes them) |

The single real source change is a **symbol collision, not a port**:

```
virtual_ios.c:8344: error: redefinition of 'host_page_size' as different kind of symbol
```

`host_page_size` is a genuine Mach function
(`kern_return_t host_page_size(host_t, vm_size_t *)`) declared by the **macOS** SDK and
not by the iOS SDK, and this code uses the same name for its own value. Fixing it is
either a local rename or a build flag; `-Dhost_page_size=madeira_host_page_size` was
enough to take `virtual_ios.c` from 20+ errors to **0 errors, exit 0**, producing an
843 KB object.

That is the whole measured delta for the memory manager, which is the file that
carries all of the platform-specific work from this investigation.

## What is still genuinely unknown (do not assume these work)

- **Runtime, not compile, is the risk.** These files compiling for macOS says nothing
  about whether the ARM64EC PE ↔ unix-lib boundary works when the host is macOS. That
  interface is what `libntdll_unix.a` implements, and no macOS run has ever been
  attempted.
- **JIT entitlement.** FEX and Wine need executable JIT pages on macOS. That requires
  `com.apple.security.cs.allow-jit` (and hardened-runtime-appropriate signing). This is
  the most likely hard blocker and should be tested before anything else.
- **Graphics.** CrossOver's D3DMetal is `x86_64`-only — it cannot load into an arm64
  process. A macOS arm64 build of Madeira's own `dxmt` / `madeira-d3d12` is needed.
  Both are already built for iOS in this tree, so this is another SDK-swap task, not a
  new component — but it is unmeasured.
- **Page size.** macOS arm64 and the iOS simulator use 16 KB pages; the iPhone uses
  4 KB. Memory-layout findings from a Mac run must be re-checked on the device.
- **Hosts to rebuild:** `build/ntdll-unix`, `build/wineserver`, `build/win32u-unix`,
  plus `dxmt` / `madeira-d3d12` (all currently iPhone-SDK only), and a launcher.
- **The app shell is iOS-only.** `app/*.xcodeproj` is `SDKROOT = iphoneos`,
  `SUPPORTED_PLATFORMS = "iphoneos iphonesimulator"`, UIKit-based. A macOS run needs a
  minimal host (a CLI or small `.app`) rather than the whole Madeira UI.

## Suggested order of work (cheapest decisive test first)

1. **Prove JIT on macOS** with a throwaway arm64 executable signed with
   `com.apple.security.cs.allow-jit` that maps RWX-equivalent JIT memory and executes a
   generated stub. If this fails, the whole route needs rethinking, so test it first.
2. Build `wineserver` + `libntdll_unix.a` for macOS arm64 (add an SDK knob to the
   existing scripts plus the `host_page_size` fix).
3. Minimal launcher that starts the ARM64EC Wine PE + FEX and runs a trivial **x86-64**
   guest (not FH6). This is the milestone that proves the engine runs on macOS.
4. Only then point it at the game files from the CrossOver bottle.

Do not start at step 4. The value of this route is that it would make the *device*
stack iterable locally; a boot result obtained by a different mechanism would be worse
than useless, because it would look like progress and transfer to nothing.
