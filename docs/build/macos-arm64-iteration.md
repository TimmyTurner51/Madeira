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

## 2026-11-19 (later) — the unix side now builds for macOS, measured

`MADEIRA_SDK=macosx` was added to the three hand-rolled unix builds plus freetype.
The default is unchanged (`iphoneos`), and every macOS artifact is written under a
separate name and `obj-macos/`, because `app/Madeira/lib*.a` are the iOS libraries the
app links and must not be replaced.

```
libntdll_unix-macos.a    41 objects, 41 platform MACOS, 0 IOS   5.2 MB
libwineserver-macos.a    50 objects, 50 platform MACOS, 0 IOS   1.4 MB
libwin32u_unix-macos.a   89 objects, 89 platform MACOS, 0 IOS  16.7 MB
```

(`vtool -show-build` per object, extracted from each archive; `virtual.o` reports
`platform MACOS, minos 14.0`. The iOS artifacts still carry their `Nov 15`/`Nov 19`
timestamps, i.e. untouched.)

### The four real obstacles, all now fixed in-tree

1. **`host_page_size` is a macOS Mach function.** The iOS SDK does not declare it and
   the macOS SDK does, so this code's own symbol of that name collided. Handled with
   `-Dhost_page_size=madeira_host_page_size` on the macOS target only.
2. **`kAudioUnitSubType_RemoteIO` does not exist on macOS.** `audio_null_ios.c` now
   selects `kAudioUnitSubType_DefaultOutput` when `__IPHONE_OS_VERSION_MIN_REQUIRED`
   is undefined, so the iOS path is untouched.
3. **freetype was only built for iOS.** Merging an iOS archive into a macOS one
   produces a library that cannot link, because Mach-O records the platform per
   object — the first macOS `win32u` build did exactly that. `build/freetype-ios`
   gained the same knob and writes `build-macos/`.
4. **`wineserver` extends a prebuilt base archive.** With no archive of its own it
   copied `app/Madeira/libwineserver.a` — the iOS one — and only replaced the patched
   files, leaving 23 iphoneos objects inside a "macOS" library. macOS builds now fall
   through to the from-source base build instead. Separately, macOS builds use
   `obj-macos/` because `wineserver` reuses existing `.o` files and a shared directory
   silently mixed the two platforms.

### What this does and does not prove

Proven: the platform-specific half of the stack compiles as macOS arm64 Mach-O, with
no iOS objects and no changes to the shipping build.

Not proven: anything about runtime. The ARM64EC PE ↔ unix-lib boundary, the JIT under
a real launch, and dxmt still have to be exercised. Next milestone is a launcher that
runs a trivial x86-64 guest; the game is not the next step.

## 2026-11-19 (link probe) — the unix side links on macOS; scope is now enumerated

The archives compile cleanly, which proves very little on its own. The question that
matters is whether they **link** into a macOS binary, because a link failure caused by
ABI, relocation or symbol-renaming would mean real porting work, while missing symbols
just mean "build that dependency for macOS too".

Attempted a real link of `libntdll_unix-macos.a` (+ freetype, win32u, wineserver) into
a tiny arm64 executable that only takes `&__wine_main` (`__wine_main` is defined in
`loader.o` as `___wine_main`). Two things came out of it:

1. **Every error was the "Undefined symbols" class.** No relocation, ABI, architecture
   or duplicate-symbol errors at all. Wine's unix half is not structurally
   macOS-incompatible; it just needs its dependencies.
2. The unresolved set is finite, identifiable, and **all 216 of it** falls into exactly
   four buckets (`tools/local/macos-link-probe.sh` reproduces this table):

| bucket | count | what it is | work |
|---|---|---|---|
| `gnutls_*` | 105 | TLS backend | `build/gnutls-ios` needs the macOS knob |
| `av*`, `swr_*` | 45 | ffmpeg (media decode) | `build/ffmpeg` needs the macOS knob |
| `dxmt_*` | 3 | d3d translation | `build/dxmt-ios` needs the macOS knob |
| `winios_*`, `madeira_gl_*`, `winios_gamepad_*` | 49 | the **iOS driver layer**, implemented in the app's Objective-C (WiniosGL.m, hidpad) | the only genuinely new code |
| `wine_ios_*`, `g_madeira_srv_*`, `fatal_error`, `wine_build` | 11 | launcher/app glue (already defined in WineProcessBridge.m) | copy into the launcher |

Frameworks required were all found and are ordinary: CoreFoundation, AudioToolbox,
Security, IOKit, CoreAudio, CoreMIDI, DiskArbitration, CoreServices,
SystemConfiguration, Carbon, ApplicationServices, Metal, QuartzCore, AppKit,
CoreMedia, VideoToolbox, AVFoundation, CoreVideo, OpenGL, plus `-lobjc -lz -lbz2
-liconv -lsqlite3`.

### The one real design question this exposes

The last bucket is not a dependency to rebuild — it is the platform backend.
`winios_pCreateWindow` / `winios_surface_present` / `winios_swapchain_*` are the iOS
window and present path (EAGL / `CAMetalLayer`), and `winios_hidpad_*` is the iOS
gamepad. Those have no macOS implementation because they never needed one.

That is good news for the port's *size*: it is a bounded driver layer with an already
defined interface, not a re-derivation of Wine's platform code. They can start as thin
stubs that satisfy the linker (the same way `audio_null_ios.c` exists for audio), and
be filled in as the launcher needs them.

So: 3 dependency rebuilds (mechanical, same SDK knob), plus 1 driver layer with a
known interface. That is the complete remaining scope for a *linkable* macOS arm64
Madeira engine.

Reproduce with `tools/local/macos-link-probe.sh` (`--verbose` for the full symbol
list). It deliberately separates the two failure classes: only undefined symbols are
acceptable as "dependency work", and a relocation / architecture-mismatch / duplicate
symbol error is reported as structural, because that would mean real porting.
