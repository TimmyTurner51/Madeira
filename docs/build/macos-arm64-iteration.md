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

## 2026-11-19 (it runs) — the engine executes its init on macOS

Linking was only half the question. Calling `__wine_main` with
`{"wine","cmd","/c","echo",...}` in a scratch prefix actually gets into the engine.
Reproduce with `tools/local/build-macos-engine.sh`, which links the binary.

What the run proves, from its own log lines:

```
ml989: running image .../trial base=0x102720000 pid=29211 LC_UUID=...
[va-limit]  ml1310 probed top=0x7ffffe000000 (64 KB steps) walk=0x800000000000
[va-profile] ml749 post-limit host_addr_space_limit=0x800000000000
[va-profile] ml749 post-limit fixed 16KB @ 0x880000000 -> refused (kr=3)
...
[layerkit-range] rev=ml898 128 x 256MB tag-51 chunks; span 0x108090000..0x77ae400000
[cage] holdback reserved 0x7200000000+0x1ffff0000 rev=ml433
```

That is Madeira's **whole iOS address-space reservation running on macOS**: the
`ml1310` top-of-space probe, the 64 KB-step walk, the FEX-preferred-region test, the
LayerKit 256 MB chunk census and the `0x7200000000` cage holdback. This was the part
most expected to be iOS-only, and it is not — it is plain `mach_vm` arithmetic.

### Two things the run taught that the build never could

1. **`fatal_error` must not return.** Wine declares it `DECLSPEC_NORETURN`. A stub
   returning 0 converted a fatal init failure into `exit 0`, which reads as success.
   The first trial "passed" only because the NLS files were missing and the failure
   was swallowed. The stub generator now prints and `_Exit`s, which is how the NLS
   stage became visible at all.
2. **Supplying `nls/` (symlinked from `app/Madeira/nls`) clears the entire
   `read_nls_file` stage.** The engine then advances past it and dies with **SIGBUS**
   (exit 138) right after the cage holdback, with no further log line.

### Where it stops, and a caveat worth recording

The current stop is a SIGBUS in early init just past `[cage] holdback`. SIGBUS from
this kind of code usually means touching a file mapping beyond its length, but that
is not established here and should not be assumed.

Also worth flagging rather than smoothing over: the FEX-preferred region
`0x7c00000000` came back **MAPPABLE (kr=0)** in one run and **refused (kr=3)** in the
next, on the same binary. So that probe is ASLR-sensitive on macOS, and any code that
assumes it succeeds will be intermittent rather than reliably broken. That is a real
difference from iOS and needs handling.

### Honest status

* Links: **yes** (3 dependency rebuilds and a driver layer outstanding, all
  enumerated).
* Starts and runs its platform init: **yes**.
* Runs a guest, or FEX: **no**. gnutls/ffmpeg/dxmt and every `winios_*` driver entry
  are stubs, so anything reaching networking, media, rendering or windowing stops
  there by construction. The SIGBUS is upstream of all of that.

## 2026-11-19 (client ↔ server) — the in-process wineserver connects on macOS

Running the engine without a server only ever reaches a connect failure, so the
launcher now starts one the way the app does (`tools/local/macos-launcher.c`):
`wineserver_main()` on a thread, `wineserver_set_nls_dir()`, `foreground = 1`, wait
for `wineserver_ready`, then `__wine_main` on the main thread. Run with
`WINEPREFIX=/tmp/madeira-mac-prefix tools/local/build-macos-engine.sh --run cmd /c echo hi`.

It gets through, in this order:

```
[va-profile] / [layerkit-range] / [cage]            address space reservation
[subfloor] ml938 window #0: guest 0x7ffe0000 -> real 0x7038000000
[teb-tsd] key=264 offset=0x840 verified=1 teb=0x71fffe0000
[Wine connect] chdir OK, checking socket...
[Wine connect] CONNECTED to wineserver!
[Wine connect] fd_socket=23, receiving version fd...
[Wine init_process] waiting for request_fd from wineserver...
```

So on macOS: the TEB is allocated and its TLS slot verifies, `KUSER_SHARED_DATA`
is aliased into the guest window, and the client **connects to the in-process
wineserver over its unix socket**. That is the Wine server protocol working.

### Where it stops

The client waits for `request_fd` and never receives it. The server is alive and
looping -- `[srv-doorbell]` reports ~670 passes/s, ~95 full scans/s, 9 poll users --
but **`0 rung threads/s (0 rung again)`**: it never wakes a waiting thread. So the
handshake stalls at the first request, not at connect, not at allocation.

That is the frontier, and it is a much narrower question than "does Wine run on
macOS": whether the server's doorbell rings a waiting thread. The `0 rung` counter
is the specific signal to chase, and it is likely the same class of problem as the
`[veh-chain] EMPTY` finding -- a server/client notification path that depends on a
platform detail rather than on Wine logic.

### Milestone ledger, honestly

| question | answer |
|---|---|
| Does the unix side compile for macOS arm64? | yes, all three archives |
| Does it link? | yes, with 3 dependency rebuilds + driver layer outstanding |
| Does the engine run its platform init? | yes -- reservation, TEB, TLS, subfloor |
| Do the client and wineserver talk? | yes, connect + version fd |
| Does a guest start? | **no** -- stalls waiting for `request_fd`, server never rings |
| Does FEX / ARM64EC run? | **no** -- not reached yet |

The furthest proven point is the Wine server handshake. Nothing has executed guest
code on macOS yet, and the `winios_*` driver stubs have still never been called.

## 2026-11-19 (guest code runs) — a Windows PE loads and executes on macOS

Two corrections were needed to get past the handshake, and both are worth recording
because each looked like an engine problem and was not.

### 1. The server never accepts: it waits for an injected fd

The `CONNECTED ... waiting for request_fd` stall with `0 rung threads/s` was **not**
a doorbell failure. The iOS port deliberately never calls `accept()` on the master
socket -- its poll loop is the iOS workaround that synthesises events for AF_UNIX
sockets -- and instead waits for a pre-connected fd via
`wineserver_inject_client_fd()` (request_ios.c:141). The app therefore builds a
`socketpair` itself and hands `pair[1]` to ntdll through `WINESERVERSOCKET`
(WineProcessBridge.m:2963). Replicating exactly that in the launcher turns the stall
into a completed handshake:

```
[Wine init_process] got request_fd=26, version=930 (expected 930)
[Wine init_process] reply_pipe=28, sending init_first_thread...
[Wine init_process] init_first_thread ret=0, pid=32, tid=36
```

So the Wine server protocol works end to end on macOS. `0 rung` was a symptom of a
connection that was never established, not of a broken bell.

### 2. A relative program name fails; an absolute path loads

`cmd.exe` returned `load_main_exe = 0xc0000135 Machine=0x0`. `Machine=0x0` was the
clue: the file was never opened, so this was search-path resolution, not a missing
DLL or a build problem. Passing `C:\windows\system32\cmd.exe` instead gives:

```
[main-exe] open_dll_file('/tmp/madeira-mac-prefix/dosdevices/c:/windows/system32/cmd.exe') = 0x0
[main-exe] virtual_map_module = 0x0 Machine=0xaa64 chars=0x22
[main-exe] load_main_exe = 0x0 Machine=0xaa64 chars=0x22
[fex-arena] ml901 hardware high band 16GB: moved out of CoreAnimation's range ... to 0x7da2400000 after 1 tries
0024:err:virtual:mmap_add_fex_reserved_area [fex-arena] ml799 registered FEX_ONLY reserved area 0x7da2400000..0x81a2400000 (16384 MB)
```

The prefix for this run was seeded from `app/Madeira/aarch64-windows/` (124 DLLs,
22 EXEs) into `drive_c/windows/system32` with a `dosdevices/c:` symlink -- the native
aarch64 set, so no x86-64 emulation is involved.

**A Windows ARM64 PE is therefore mapped and entered on macOS**, the FEX reserved
arena is registered and kept despite the kernel placing it outside the requested
window, and the loader proceeds to guest execution.

### Where it stops now

Guest code runs but does not make progress: it loops in `[x18-emul3]`, 19.3M+
iterations, cycling through the same few pcs and instructions
(`796fde48`, `b9404a48`, `f940325a`, `f940324b`) at ~385% CPU. No cmd.exe output is
produced, and `[xp-api]` reports zero waits/polls, so nothing is blocked -- it is
spinning.

`x18-emul3` is ARM64EC's x18 (TEB) register emulation. A repeating pc cycle with
`teb+0x10` / `teb+0x48` / `teb+0x60` accesses suggests a loop condition never
terminates because an emulated x18-derived value is wrong. That is the next thing to
chase, and it is a narrower question than anything before it.

### Ledger

| question | answer |
|---|---|
| compiles / links for macOS arm64 | yes |
| platform init (reservation, TEB, TLS, subfloor) | yes |
| client <-> wineserver handshake | **yes, protocol 930 matched, process+thread created** |
| Windows PE mapped and entered | **yes, Machine=0xaa64, FEX arena registered** |
| guest makes progress | **no** -- loops in x18 emulation |
| FEX runs x86-64 guest code | no -- not reached (this run is native aarch64) |

## 2026-11-19 (x18 is Darwin-wide) — the repair path is required on macOS, not iOS-only

The `[x18-emul3]` spin looked like it might be an iOS-only apparatus misbehaving on
macOS, and the obvious "fix" would have been to stop emulating. Measured instead of
assumed, with a 20-line program that sets x18, forces an exception, and reads it back:

```
set x18            -> read 0x1122334455667788 OK
after signal #1    -> read 0x0000000000000000 CLOBBERED (in handler 0x0000000000000000)
after yield        -> read 0x0000000000000000 CLOBBERED
after usleep       -> read 0x0000000000000000 CLOBBERED
```

**macOS zeroes x18 exactly like iOS.** It survives ordinary user-mode use and is
destroyed by any kernel round trip -- signal delivery, `sched_yield`, `usleep`. The
signal handler also observed 0, so the zeroing happens before the handler runs, i.e.
in the kernel's exception entry, not in libc.

Consequences, recorded so nobody spends a day on the wrong fix:

* x18 cannot hold the TEB on macOS any more than on iOS. The per-access Mach
  exception repair is **architecturally correct and required**, not legacy cruft.
  Removing it would break the port.
* The handler's own experiment (`state.__x[18] = thread_teb` in the written-back
  state, with the comment that it "may have been confounded") is now explained: the
  write cannot stick on Darwin, because the kernel re-zeroes x18 on exception
  return. The hypothesis in that comment is settled -- it is a platform property,
  not a thread_set_state bug. `emul3` firing once per TEB access rather than once
  per context switch is the expected behavior on both platforms.
* This is also good news for the iOS work: macOS reproduces the Darwin constraint
  faithfully, so the macOS runner is a valid reference for x18-dependent behavior.

### Untested hypothesis for the spin (not a claim)

The three pcs in the repeating cycle decode as reads of TEB fields:

```
f9400a49  ldr x9,  [x18, #0x10]     TEB+0x10
b9404a48  ldr w8,  [x18, #0x48]     TEB+0x48
f9400a48  ldr x8,  [x18, #0x10]     TEB+0x10
```

In NT_TIB (64-bit) TEB+0x10 is `StackLimit` and TEB+0x48 is `ClientId.UniqueThread`.
A tight loop that re-reads `StackLimit` is what a stack-growth/probe loop looks like,
so the candidate cause is an emulated TEB read returning a `StackLimit` that never
lets the loop terminate. That is a hypothesis to test by instrumenting the value the
handler returns for TEB+0x10 -- it is **not** established.
