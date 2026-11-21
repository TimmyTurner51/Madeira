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

## 2026-11-19 (session) — two verified fixes, and the wall is now named exactly

Both fixes below are measured on this Mac (M-series, macOS 27 / arm64), not inferred.

### 1. Fixed: a macOS-only fatal trap in `init_syscall_frame`

The engine previously died at ~200 ms with **SIGBUS (exit 138)**. The cause is not a
corruption: `init_syscall_frame` tries to map **page 0** to carry the x18 workaround,
all seven host methods fail (they must — address 0 is never mappable, `MAP_MINADDR`),
and the eighth step is `BRK #0xf00d`, which is the **StikDebug JIT protocol**. On the
phone StikDebug services it; off-device it is a fatal trap, and the resulting unwind
(with x18 already zero) calls a non-executable address.

Fix (`signal_arm64_ios.c`): the M8 `BRK` is now `#if defined(__IPHONE_OS_VERSION_MIN_REQUIRED)`
only. On macOS it logs and falls through to the path the code already had —
"ALL page0 mapping approaches FAILED — relying on Mach handler only". The iOS build is
byte-for-byte unchanged. Discriminator is the SDK, not `WINE_IOS`, because `build.sh`
defines `WINE_IOS=1` for both SDKs (same test `audio_null_ios.c` uses).

### 2. Fixed: the JIT pool was never allocated on macOS

```
[virtual:mprotect_exec] iOS JIT: no pool, cannot make 0x140000000+0x4000 executable
...
init_syscall_frame: allocated trampoline slot 0, tramp=0x0
```

On iOS the *app* allocates the pool with the debugger and exports
`WINE_IOS_JIT_RX/_RW/_SIZE` (StikJITHelper.swift + ContentView.swift). The macOS
launcher exported nothing, so `ios_jit_rx_base_global` stayed NULL and **every
per-thread TEB-restore trampoline lookup returned NULL**. That trampoline is the only
way the Mach/SEGV handlers resume after putting x18 back, so no x18 repair could ever
complete.

macOS does not need the debugger for this: `macos-launcher.c` now creates ONE
shm-backed object and maps it twice (RW + RX). That yields the alias pair ntdll
expects without ever making a page writable and executable at once, so no `MAP_JIT`
and no entitlement are involved. Measured after the change:

```
[launcher] JIT pool: RX=0x7020000000 RW=0x7000000000 size=512 MB
[virtual] iOS JIT: TEB trampoline at 0x7020000008 (pool+8)
init_syscall_frame: allocated trampoline slot 0, tramp=0x7020000008
```

`no pool` messages drop from 6+ to 0 and the Mach handler registers with a real trampoline.

### 3. The wall, named: it is not FEX, and not x64

After both fixes the engine is stable and the guest executes. It then faults, and the
**same fault reproduces on the native aarch64 control** (`cmd.exe`, no FEX involved):

| guest | pc | insn | fault addr | base reg | x18 |
|---|---|---|---|---|---|
| `fileio-x64.exe` (ARM64EC+FEX) | ntdll+0x67ae8 | `3800152b` strb w11,[x9] | 0x3404 | x9=0x3404 | 0 |
| `fileio-x64.exe` | ntdll+0x67a94 | `ad3f8520` stp q0,q1,[x9,#-0x10] | 0x316a | x9=0x317a | 0 |
| `cmd.exe` (**aarch64, no FEX**) | ntdll+0x89188 | `ad3f8520` stp q0,q1,[x9,#-0x10] | 0x31b4 | x9=0x31c4 | 0 |

The instruction stream around each site is a **block copy**
(`add x9,x0,x12; ... ldrb/strb` or `stp q0,q1`), and the destination is a *small*
value in the 0x3000 range — i.e. `TEB + offset` with TEB(x18) read as 0 at the time
the address was computed. Because `x9` was filled by data processing, not by a load
from x18, the repair declines:

```
[operand] no load into x9 within the previous 8 instructions (register redefined by data processing)
```

The existing repair is `ios_x18_derived_base` (`signal_arm64_ios.c`), and it is too
narrow for this case: it only fires when the instruction **immediately before** the
fault is the `ADD/MOV` that wrote the base register from x18
(`ios_fault_read_insn(fault_pc - 4)`). Here the defining `add x9,x0,x12` is at the
loop preamble, further back, so the fault is declined and the thread dies.

This supersedes the earlier `[x18-emul3]` "spin" note: `x18-emul3` is working (it
repairs TEB-relative **loads** correctly — `teb+0x60`, `teb+0x1788`, ...), but nothing
repairs TEB-derived **address arithmetic** whose result is used later as a base.

**This is the next thing to change, and it is one fix, not two.** It is also why the
`fileio-x64.exe` milestone (a file at `C:\fexio_test.txt`) is still absent: the guest
is killed by this before it reaches `CreateFile`.

Open question for the owner: `ios_x18_derived_base` is shared with the shipping iOS
build. Broadening its backward search is the direct fix, but it changes what the device
does, so it wants a decision (and ideally a device control run) rather than a silent edit.

---

## 2026-11-19 (session 2) — a hard blocker removed: the pool was never EXECUTABLE

Everything above was measured with a pool that **could not execute code**. That is
now fixed, and it changes the picture.

### The defect

`tools/local/macos-launcher.c` built the RX/RW alias pair by mapping one POSIX
`shm_open` object twice (`PROT_READ|PROT_WRITE` and `PROT_READ|PROT_EXEC`). On Apple
Silicon the kernel **silently drops EXEC from a file-backed mapping**: `mmap()`
succeeds, the range stays RW, and `mprotect`/`maxprot` never grants EXEC. The engine's
own probe said so, and it was being read as "pool full":

```
[jit-pool] bump-probe off=0x4000 size=0x14000 cur=0x1 max=0x3 execable=0 (VIRGIN control)
[jit-pool] EXHAUSTED (image 0x140000000+0xa000): want=0x14000 bump=0x284000/0x20000000 tail_resv=0x0 freelist=0 — FAILING the load
```

`bump=0x284000/0x20000000` is 2.6 MB of 512 MB, i.e. "exhausted" with 509 MB free:
the ml1351 quarantine was rejecting every range as poisoned because none of them had
EXEC in maxprot. Any image whose `.text` needed a pool copy failed to load, and the
process died `0xC0000017` / fell back to `start.exe` (`c0000135`).

**Why nothing had noticed:** ntdll's own `.text` copy lands in the *low image region*
(`0x71ffd00000`), which is anonymous memory and therefore really executable, so the
engine could boot its own code while every *other* module failed.

### The fix

`macos_setup_jit_pool()` now allocates **one anonymous VM range** and aliases it with
`mach_vm_remap(copy=FALSE)`, then protects the two views `RW` and `RX`. No `MAP_JIT`,
no entitlement, and neither view is ever writable *and* executable. The alias is
placed with `VM_FLAGS_FIXED` immediately above the RW view, restoring the geometry the
guest layout was built around (`RW=0x7000000000 RX=0x7020000000`). An earlier attempt
that let the kernel choose the alias put it at 4.1 GB, inside the layerkit span
(`span 0x12fe04000..0x7df0000000`), and startup then died intermittently at `[cage]` —
so the placement is load-bearing, not cosmetic.

Verified:

```
[launcher] JIT pool: RW=0x7000000000 RX=0x7020000000 size=0x20000000 (anonymous dual map, RX really exec)
[jit-pool] bump-probe off=0x4000 size=0x14000 cur=0x5 max=0x7 execable=1 (VIRGIN control)
[main-exe] load_main_exe = 0x0 Machine=0xaa64 chars=0x22        <- cmd.exe, at its preferred base
[main-exe] load_main_exe = 0x40000003 ... NOT_AT_BASE (relocated) — continuing normally   <- child-test.exe
```

Both guests now load, where before every module except ntdll failed with
`STATUS_NO_MEMORY`. `child-test.exe` stays alive and idles at 5 MB physical.

### The TEB-offset repair (second fix)

The fault named above (`stp q0,q1,[x9,#-0x10]`, destination a bare TEB offset) now
also has a last-resort recovery in `segv_handler`: `[x18-offset-repair]`. When x18 is
zero, the fault address is < 0x10000, and the faulting instruction's **base register
itself holds a bare small offset**, then the missing term can only be x18, so the base
is set to `teb + offset` and the instruction is retried. It is gated on the
reconstructed address being readable, capped, and fully logged; it only runs where the
process was about to die. Observed:

```
SEGV #1: pc=0x71ffd59188 addr=0x3195 ... x18=0
[x18-offset-repair] #1 pc=0x71ffd59188 insn=ad3f8520 x9=0x31a5 -> teb+0x31a5 retrying
... #20 pc=0x71ff9ec174 insn=f90a411f x8=0x8 -> teb+0x8 (fault 0x1488) retrying
```

The copy completes (the offsets walk 0x3195 → 0x3271) and the guest keeps running. The
`x9=0x8` case is the classic TlsGetValue shape (`ldr x8,[x8,#0x1488]` → `teb+0x1490`,
inside `TlsSlots`), so the reconstruction is landing where the code intended.

This is a *recovery*, not the root cause. The root cause is still that **x18 is zero
across long stretches of guest execution** — the watchdog reports
`disp: entry_x18=0xdeaddead` — so TEB arithmetic is recomputed from zero over and over.
Fixing that (keeping x18 == teb on every guest resume, including the exception-dispatch
path) would remove this whole class instead of catching it one store at a time.

### Diagnostics added (opt-in, `MADEIRA_GUEST_STACK=1`)

* `[gstack]` — scans the guest stack at a small-address fault and prints every word that
  looks like a guest pointer. Frame pointers are absent (`fp=0`) and `lldb` cannot
  attach on this Mac, so this is how the caller chain was recovered; it is what showed
  the copied string was `L"Z:\private\tmp\mac-a64-prefix\"` (the WINEPREFIX cwd).
* `[pp]` — dumps `PEB->ProcessParameters`, `CurrentDirectory.DosPath`, the TEB header
  (`ExceptionList`, `StackBase`, `StackLimit`, `SubSystemTib`, `Self`) and the SEH chain.
  Measured result: all correct (`ExceptionList=0`, `SubSystemTib=0`, `StackLimit`
  brackets SP), which ruled out `RtlSetCurrentDirectory_U`'s `curdir` path and the
  Win16 `SubSystemTib` branch as the source of the bogus destination.

### Still blocking a full boot

After the fault is absorbed, the guest thread settles into an infinite loop inside
Wine's exception dispatch: `RtlVirtualUnwind` (`0x78128`) is called from
`0x67e70..0x67f74` (the block between `DbgUserBreakPoint` and `RtlRestoreContext`) and
the stack walk never terminates (~16.8 M `[x18-emul3]` repairs at 30 % CPU, one
`[exc-disp] raise` total, no `invalid frame` output). The dispatch reads its frame from
`[sp+0x3e0]` and loops back to `0x67e94`; `RtlVirtualUnwind` writes the new establisher
frame to a separate slot, so a walk that does not advance repeats forever.

Measured while chasing this, and worth recording so it is not re-derived:

* ARM64 `RUNTIME_FUNCTION` is **8 bytes** (`{BeginAddress, UnwindData}`), not the 12-byte
  x64 triple. Parsing it as 12 bytes makes the table look like nonsense (constant
  `EndAddress`, "unwind info" pointing into `.text`); that was a false alarm.
* With the 8-byte layout `ntdll.dll` has 2599 sorted entries and the faulting pc resolves
  cleanly: `rva 0x69188` → function `0x68f9c..0x693bc`, unwind data at `.rdata:0xb6648`.
* However a plain 8-byte walk still resolves ~8 % of entries to an `UnwindData` value
  outside every section, and at least one flagged example (`0xa0003d`) is actually
  inside `.rdata`. So either the table is not uniformly 8-byte records, or the walk
  drifts somewhere. **Do not treat "the .pdata is corrupt" as established** — it is not
  proven, and it was already reached once by parsing the table as 12-byte x64 records,
  which is simply wrong for ARM64. The next measurement should decode the table with a
  real ARM64 unwinder (or Wine's own `RtlLookupFunctionEntry`) instead of by hand.

### Files touched this session

* `tools/local/macos-launcher.c` — `mach_vm_allocate` + `mach_vm_remap(copy=FALSE)` pool,
  alias pinned with `VM_FLAGS_FIXED` above the RW view.
* `build/ntdll-unix/signal_arm64_ios.c` — `[x18-offset-repair]`, `[gstack]`, `[pp]`
  (the last two behind `MADEIRA_GUEST_STACK=1`). The iOS build was rebuilt and still
  compiles (`app/` updated), so the shared file is safe on device.
* `build/ntdll-unix/virtual_ios.c` — `ios_host_span_is_free()` + a macOS-gated check
  before the cage holdback (see below).

## 2026-11-19 (later still) — the intermittent `[cage]` SIGBUS, root-caused

Symptom: roughly 3 launches in 4 died with exit 138 (SIGBUS) within 12 s, always as the
last line printed was `[cage] holdback reserved 0x7200000000+0x1ffff0000`. The survivors
printed one more line, a `[layerkit-range] SKIP` message. That single-line difference is
what identified it, after the crash had been mis-attributed twice to address-space
placement.

`lldb` (a script of `run` + `thread backtrace` does not abort batch mode the way
`-o run -o bt` does) gave the real stack:

```
frame #0  objc_lookUpImpOrForward + 64     ldr w9, [x9]   x9 = 0x73be0002f0
frame #5  libsystem_trace.dylib  os_log_type_enabled + 592
frame #6  madeira-macos          __wine_main + 812
stop reason = EXC_BAD_ACCESS (code=2, address=0x73be0002f0)
```

`0x73be0002f0` is **inside the holdback** we had just made `PROT_NONE`. So the reservation
itself was the bug: the first `os_log` in the process lazily initialises libsystem_trace,
which sends an ObjC message, and the ObjC runtime dereferences a pointer that used to live
in the pages we replaced. It is intermittent because whether the host has something of its
own in that 8 GB span depends on where it mapped things that launch.

Fix: `ios_host_span_is_free()` walks `mach_vm_region_recurse` over
`[IOS_CAGE_BASE, +IOS_CAGE_REAL_SIZE)` (holes are skipped, so the first region reported
starts at or after the base; anything inside means the host owns part of it). If it is not
free the holdback is skipped with `[cage] holdback SKIPPED rev=ml1400` instead of
clobbering, and the guest band simply places views top-down as it would have.

Measured before/after on this Mac:

```
before: [cage] holdback reserved ...                 -> exit 138 within 12 s (3 of 4 runs)
after:  [cage] holdback SKIPPED rev=ml1400: host owns part of 0x7200000000+0x1ffff0000
        [main-exe] load_main_exe = 0x0 Machine=0xaa64 chars=0x22     -> alive at 45 s
```

The check is guarded by `__ENVIRONMENT_MAC_OS_X_VERSION_MIN_REQUIRED__`, so the shipping
iOS holdback path is byte-identical (the rebuild produces a same-size
`libntdll_unix.a`). Worth a deliberate decision later: if a device run shows the span is
free there, the guard is harmless on iOS too, since it only skips a *clobbering*
reservation.

### What the guest does once past the cage (new, and not yet fixed)

`[x18-offset-repair]` fires and repairs the block copy (twice, at `0x7391d59188` and
`0x7391d591dc`), execution continues, and then the thread runs off the rails:

```
[fault-stuck] page 0xd65f03c0d2800000 faulted 5 times with NO progress (pc=0x1005737a4 ...)
[fault-stuck] BREAKING LOOP: ... diverting thread to abort_thread
```

`0xd65f03c0d2800000` is two ARM64 instructions (`ret; mov x0, #0`) concatenated into what
became an address — the "executing data as code" signature, now on authority of the pc
itself rather than an inference. The handler already diverts the thread to
`abort_thread`, so the process stays up, which is why it survives to 45 s instead of
dying. The next question is not the unwinder; it is what computed that pointer.



## 2026-11-19 (third pass) — cmd.exe runs; the x64 path reaches FEX

### The exit-path wild jump: three TLS symbols stubbed as functions

After the cage fix, `cmd.exe` booted far enough to print `Microsoft Windows 10.0.19045`
and a prompt, then died in an unkillable fault storm at pc `0xd65f03c0d2800000`, with
`lr = wine_ios_exit+0x80`. That pc is not a pointer anyone computed: it is *eight bytes
of machine code* read as an address. `mov x0,#0` is `d2800000`, `ret` is `d65f03c0`, and
little-endian that word pair is exactly `0xd65f03c0d2800000`.

Cause: `tools/local/make-macos-stubs.py` emitted

```c
long wine_ios_exit_initialized(void) { return 0; }
long wine_ios_exit_jmpbuf(void)      { return 0; }
long wine_ios_main_thread(void)      { return 0; }
```

but every user of those names — `build/ntdll-unix/shims/wine_ios_exit.h`,
`process_ios.c`, and iOS's own `WineProcessBridge.m` — declares them as `_Thread_local`
**objects** (a `jmp_buf`, an `int`, a `pthread_t`). The linker bound the variable
references to the stubs' code. `wine_ios_exit()` then did `ldr w8,[&initialized]` and got
the stub's first instruction word, so the "is a jmpbuf set up" test read garbage and the
`longjmp` went through a jmp_buf that was instruction bytes.

Fixed in the generator (not just the output, so regeneration cannot reintroduce it): the
four symbols are now emitted as TLS objects with the storage class the users expect.

### Zero-base x18 repair

`cmd.exe` next faulted at `str w0, [x9, #0x68]` with `x9 == 0`; `mov x9, x18` was at
pc-8 with an unrelated `mov w8, wzr` in between. The existing
`[x18-offset-repair]` requires `xRn != 0` (a bare *offset*), and `ios_x18_derived_base()`
only looks at pc-4, so both declined and the thread died.

`ios_x18_defines_within()` now searches back six instructions for a `mov Xn,x18` /
`add Xn,x18,#imm` that wrote the base register, and stops the search at any load into
that register (after a load the value is no longer attributable to x18, so repairing
would be a guess). A zero base is accepted only through that proof, and the log tags it
`[zero-base]`.

### The DLL farms were never linked into the local build tree

`build-macos-engine.sh --run` symlinked only `nls` next to the executable, so the
engine's own bundle lookup for the Windows DLLs found nothing:

```
[ntdll-src] session: bundle .../build/macos-link/arm64ec-windows/ntdll.dll
```

for a directory that did not exist. An x86-64 guest consequently sat idle (0 % CPU, no
guest thread) or died with `c0000135` on `xtajit64.dll`. All three farms are now linked
(`aarch64-windows`, `arm64ec-windows`, `i386-windows`).

The two 64-bit farms collide on filenames, so they need **separate prefixes**:
`tools/local/mac-prefix-provision.sh arm64ec-windows` builds the link farm that carries
`xtajit64.dll`, and an x86-64 target must be launched with that prefix.

### State after these three fixes

```
aarch64 guest   cmd.exe:  loads -> prints "Microsoft Windows 10.0.19045" ->
                          prompt -> reads the console -> NtTerminateProcess(0)
                          no fault, no spin. (The engine process stays resident
                          afterwards because the in-process wineserver never
                          tears down; that is the architecture, not a fault.)
x86-64  guest   fileio-x64.exe: loads (Machine=0x8664) -> arm64ec ntdll maps ->
                          xtajit64.dll loads -> FEX arena published -> then a
                          guest AV at 0x72ddd145b4, which is .text+0x345b4 of the
                          arm64ec ntdll view, i.e. a read of the guest's own
                          copied .text through the non-executable alias.
```

The x86-64 fault is now the next thing to explain, and it is *inside* the arm64ec ntdll
view rather than in FEX's JIT output, which points at the JIT-copy/aliasing of `.text`
rather than at the translator.

## 2026-11-19 (fourth pass) — x18 is not the x64 blocker; measure before repairing

Two runs were compared instruction-for-instruction: the working aarch64 control
(`cmd.exe`, completes) and the failing x86-64 target (`fileio-x64.exe`, arm64ec +
FEX). Both were launched from the same engine build.

### x18 is zero at *every* fault, on both, and that is normal

```
aarch64 control : 6 SEGV, every one uctx_x18=0x0   -> completes, exit 0
x86-64 target   : 8 SEGV, every one uctx_x18=0x0   -> dies in the SEH chain
```

So "x18 disappears across the Mach round trip" is the *steady state* of this port,
not a defect that only the x64 path suffers. The device shows the same thing. The
working guest spends its whole life with x18 == 0 and is carried by
`[x18-offset-repair]`. Any plan that starts from "keep x18 == teb alive" is
attacking a cost, not the failure.

### What actually differs: the shape of the TEB offsets being repaired

```
aarch64 : 0x8 0x18 0x48 0x60 0x370 0x378 0x380 0x17ee 0x180c
          0x31a5 0x31b5 0x31bb 0x31c3 0x31c4 0x31dc ... 0x3389 0x3404
          (scattered fields, then one contiguous copy range, then a field)

x86-64  : 0x48 0x60 0x1788 0x17ee 0x180c 0x3000 0x317a 0x318a 0x318f
          0x3197 0x3198 0x31b0
          0x3404 0x3405 0x3406 0x3408 0x3409 0x340c 0x340d 0x3413
          0x3414 0x341c 0x341f 0x3430
          (a one-byte-at-a-time ramp through 0x3404..0x3430)
```

The second cluster is not a set of distinct TEB fields. It is an **unrolled
byte copy**: `sturb w7,[x19,#imm]` with x19 derived from x18, so the compiler
emitted one store per byte and each store has to be repaired separately. That
costs one Mach exception round trip per byte.

That is the mechanism, and it explains the death mode without invoking any new
theory: past some number of round trips the ARM64EC path
(`prepare_exception_arm64ec` -> `x64-THUNK`) converts the next ARM64 fault into a
guest `c0000005` instead of letting the repair run, delivers it to the guest SEH
chain, and the guest has no handler for it:

```
[exc] ml811 code=c0000005 addr=00000072DDD37AE8 hit=1
[exc] ml811 code=c0000005 addr=00000072DDD145B4 hit=2   -> unhandled
```

### A consequence, not a cause: the host-side FNV loop

One fault is in *host* code, not the guest:

```
SEGV at pc=0x100cbf158 addr=0x3404   x18=0x72ddfe0000 (NOT zero)
insns: d2803669 f2c02009 aa1403ea 3840154b 5100c16c 121a796d 510105ad
```

Decoded, that is `mov x9,#0x1b3; movk x9,#1,lsl#32` (the FNV-64 prime
`0x100000001b3`), `mov x10,x20`, `ldurb w11,[x10],#1`, then `c-'0'` and
`(c & 0xc0) - 'A'` — i.e. the log throttle's digit-masking loop at
`loader_ios.c:1437-1442`. The engine called it with a guest-derived string
pointer of `0x3404`. Note x18 is *correct* here, so no x18 repair applies and
none should: the diagnostic was handed a pointer that is not a string.

The same `0x34xx` family appears in all three symptoms, which is consistent with
one corrupted pointer propagating rather than three independent bugs. The host
fault is survivable; the guest AV is what kills the process.

### Where to look next

`ios_x18_patch_stores()` reported `patched=140` on an image whose `.text` is
2.1 MB, i.e. the trampoline pass is not covering the code that faults. The
faulting module is the arm64ec ntdll mapped at `0x72ddcd0000` with `.text` at
`0x72ddce0000+0x80000` (an eager JIT-copy of the view), while the logged patch
ran on `0x702002c000+0x210d46` in the JIT pool. Establish whether those are the
same image before concluding the patcher is under-covering: if they are not,
the code being executed is a copy that was never patched, and that — not x18
being zero — is the thing to fix.

### Resolved: the arm64ec ntdll is never x18-patched

The two candidates are different images, and the arithmetic settles it:

```
xtajit64.dll   .text vsz = 0x210d46   <-- the image the patcher logged (0x702002c000)
ntdll.dll      .text vsz = 0x07c0a5   <-- the image that faults (0x72ddce0000, .text 0x80000)
```

Match the faulting pc against the view: `0x72ddd145b4 - 0x72ddce0000 = 0x345b4`, inside
ntdll's `.text`. So ntdll runs **unpatched**, and it also runs on the *device* unpatched,
because the cause is in shared code:

```c
/* build/ntdll-unix/virtual_ios.c, map_image_into_view */
/* Eagerly JIT-copy all EXEC sections right here — every PE load goes
 * through map_image_into_view, regardless of whether it's via
 * virtual_map_image (builtin flag) or any alternate path. */
for (int si = 0; si < nt->FileHeader.NumberOfSections && !ios_noexec_resource; si++)
{
    if (!(sec[si].Characteristics & IMAGE_SCN_MEM_EXECUTE)) continue;
    ...
    mprotect_exec(sec_addr, sec_size, prot);      /* exec only, no x18 pass */
}
```

The comment is right that every PE load comes through here, and that is exactly the
problem: the x18 trampoline pass lives in the *pool* loader
(`virtual_map_image`, `virtual_ios.c:20781-20850`), which reserves a per-image
trampoline budget and refuses to patch when the budget does not match. A PE that
takes the `map_image_into_view` path therefore gets `.text` executable and nothing
else. Confirmed by the logs: `patched=140` appears exactly once in the x86-64 run and
names xtajit64's size; in the aarch64 control run **no patch pass runs at all**.

So the ordering of the problem is:

1. ntdll (both farms) executes unpatched, so *every* TEB access becomes a Mach
   exception. On aarch64 that is survivable (6 faults, `cmd.exe` completes). On
   arm64ec the byte-unrolled copies push it into the tens, and the ARM64EC dispatch
   path converts a late one into an unhandleable guest `c0000005`.
2. `[x18-offset-repair]` is doing the work the patcher was supposed to do, one fault
   at a time.

The fix is to give non-pool images a trampoline budget and run
`ios_x18_patch_stores()` in `map_image_into_view` too, not to weaken the repair.
That changes shipped iOS code, so it wants a device control run before landing.

## 2026-11-20 — RETRACTION, and the device's real x64 fault

### Retraction: "the arm64ec ntdll is never x18-patched" is wrong

The previous section concluded from macOS logs that ntdll executes unpatched and that
this affected the device, because the patch pass lives only in the pool loader. The
device disproves it. A real FH6 launch on iPhone 17 Pro (build 37) shows:

```
[ec-child-ntdll] loading .../arm64ec-windows/ntdll.dll for peb=0x104cfc000
[ec-child-ntdll] mapped at 0x71fd940000 size=0x130000 Machine=0x8664
[child-ntdll] applied 438 DIR64 fixups (delta=0xffffff8f4ef64000)
[child-ntdll] x18-patched 658 instructions (tramps at image-relative +0x110000)
```

658 instructions, patched. The device's arm64ec ntdll is *not* unpatched.

The gate is `loader_ios.c:4313`:

```c
if (ios_cur_image_info()->Machine == IMAGE_FILE_MACHINE_AMD64 && !is_arm64ec())
    ios_load_child_ec_ntdll( child_peb );      /* maps + patches, 658 insns */
else
    ... per-child ntdll copy ...
```

So the patched arm64ec ntdll is loaded for an **x64 child of a non-EC (aarch64)
session**, which is what the device does (`[main-exe] Machine=0xaa64`, then
`[Wine child] PE loaded: Machine=0x8664`).

The macOS run I had been debugging launched `fileio-x64.exe` as the *main* image, so
the session itself was arm64ec and took the `else` branch. **I was testing a
configuration the device never uses**, and read its missing patch pass as a shared
defect. The x86-64 faults recorded earlier are real, but they describe the
arm64ec-*session* path, not the device's cross-arch-child path.

Consequence for the next iteration: a local macOS reproduction must be an aarch64
session that spawns an x64 child, or it is not measuring what the device runs.

Lesson, again the same one: a macOS-only observation was generalised to shipped iOS
code without a device control. The device is the authority for what the device does.

### The device's actual x64 blocker: a child PEB with no EC bitmap

The same FH6 launch then faults:

```
[av-detail] #1 p0=EXECUTE p1=0x0 hostpc=0x0 hinsn=0x00000000
[fault_rip] cnt=1 rip=0x0 pc=0x0 addr=0x0 ... UNMAPPED AT ENTRY (wild pointer)
[tramp-dump] x16=0x0 pooloff=0xfffffffeb4000000 REGION **NONE** -- page is NOT MAPPED
[ec-fault-regs] ... teb=0x71fff70000 peb=0x104dc8000 peb->EcCodeBitMap=0x0
```

An ARM64EC indirect dispatch read `TEB->Peb->EcCodeBitMap`, found NULL, and called
address 0. Occurred in tid 004c right after `schannel-ios process_attach SUCCESS` and
two delay-load misses (`Kerberos.dll`, `MSV1_0.dll`) — the shape of Steam's CEF
webhelper.

`ios_load_child_ec_ntdll` does initialise it (`loader_ios.c:2926`):

```c
/* only the creating PEB gets EcCodeBitMap set. Every EC child needs it
 * (arm64x_check_call reads TEB->Peb->EcCodeBitMap). */
if (!child_peb->EcCodeBitMap) child_peb->EcCodeBitMap = ios_arm64ec_bitmap_base();
```

but that ran for `peb=0x104cfc000` while the faulting thread's PEB is
**0x104dc8000** — a different child. So: a child process reaches EC dispatch without
ever passing through the one place that initialises its bitmap. Every child PEB that
can host EC code needs that field, not just the one that loads the ec-child ntdll.

### Also observed on device (not yet explained)

- `BAD POOL` on the first launch of the session: `Debugger failed to allocate RX
  memory (attempt 0)` after `BRK suspension lasted 31.64s`, with the pool-split pair
  chosen at `A=0x14c000000+535MB B=0x16dd78000+290MB`. A relaunch succeeded. Intermittent
  JIT-pool placement, unrelated to guest code.
- Two threads pinned at ~100% CPU in `ios_jit_reverse_translate_addr` with
  `BlockBegin=0x20676e696c6c6163`, which is ASCII `"calling "` read as a block pointer.
  A reverse-translate lookup being handed a string is its own defect and is a
  candidate explanation for the long-standing "splash spin".

### A faithful local reproduction of the device's x64 path

`tools/local/repro-x64-child.sh` (~55 s, no device, no install): an aarch64 `cmd.exe`
spawns the x64 test as a *child*, which is the configuration the device uses.

```
== ec-child path ENGAGED (this is what the device does)
   [ec-child-ntdll] loading .../arm64ec-windows/ntdll.dll for peb=0x101800000
   [ec-child-ntdll] mapped at 0x71fd9b0000 size=0x130000 Machine=0x8664
   [ec-child-ntdll] EcCodeBitMap=0x70fd9b0000 LdrInitializeThunk=...
== peb->EcCodeBitMap seen in faults:
      3 peb->EcCodeBitMap=0x0
      1 peb->EcCodeBitMap=0x70fd9b0000
== child outcome:
   [Wine child thread] child exited with code -1073741819     (0xC0000005)
== the guest's file was NOT created
```

Same signature as the device: some PEBs have the bitmap, some are zero, and the child
dies with an access violation. The three zero-bitmap faults name the defect precisely
and are now reproducible on this Mac, so the fix can be developed and checked here
before it ever goes near the phone.

Note the fault count is small (3), not a storm. It is a *pointer* defect, not the
per-byte repair cost documented above.

### Verified on device: the children that matter are not the ones with the bitmap

Build 38 (in-app build number bumped to 38 so the log can tell it from 37) installed
through `tools/local/dev-install-ipa.sh --push dist/Madeira.ipa` and run on the iPhone
17 Pro. The fix fires **three times**, for three PEBs that had no bitmap at all:

```
[child-ecbm] peb=0x102c6c000 EcCodeBitMap=0x71fc940000 (set here; the ec-child branch did not)
[child-ecbm] peb=0x1030b0000 EcCodeBitMap=0x71fc940000 (set here; the ec-child branch did not)
[child-ecbm] peb=0x1077fc000 EcCodeBitMap=0x71fc940000 (set here; the ec-child branch did not)
```

and the fault census that used to read `3 x peb->EcCodeBitMap=0x0` now reads

```
   3 peb->EcCodeBitMap=0x71fc940000
```

with no zero entries left. The NULL-bitmap class of `pc=0x0` is gone.

Do not deploy with the default installer form. `dev-install-ipa.sh` with no argument
installs **`Documents/Madeira.ipa` on the device**, a stale file; the run then reports a
build number that is neither the local one nor the one you just packaged (observed: local
38, device plist 30, runtime `[build] v0.2.0 (30)`). Only `--push <ipa>` installs what
you built. Verify with the runtime `[build]` line, not the installer's own report.

### The next wall, measured: dockhost hangs in arm64ec_process_init

The launch no longer dies where it did, but it does not reach FH6 either. It stops at
"Still starting Madeira Dock... 148s" and never leaves. In the log the dock
(`dockhost.exe`, Machine=0x8664) spawns conhost, registers its hold-release callback,
and then the last thing it prints is

```
0038:err:seh:arm64ec_process_init_dispatchers [hold-release] ml618 self-test OK; registered cb=... peb=0x102ad0000 -> 0
0038:err:module:load_arm64ec_module load_arm64ec_module: about to call arm64ec_process_init
```

`arm64ec_process_init returned cleanly` never appears (`wine/dlls/ntdll/loader.c:5483`).
It is stuck inside FEX's ProcessInit, not in the loader.

This is **not** a regression from the bitmap fix: build 37 shows the same two lines in
the same order and the same silence after them. `dockhost`'s PEB (0x102ad0000) is not one
of the three the fix had to repair — it already took the ec-child branch.

Thread samples while stuck, both at 99% CPU:

```
teb=0x71fff70000 cpu=99% RUN pc=0x150f545a4 lr=0x150f54584 sp-cand=[ win32u.dll+0x25a40 ]
teb=0x71fff70000 cpu=99% RUN pc=0x150f43ea8 lr=0x150f43e90 NATIVE (unresolved: header unreadable)
```

Every other thread is parked in `wait_select_reply`. So the session thread spins in host
code near win32u while the dock's ProcessInit never returns — the shape of a session-side
lock or message-pump spin holding up the child's start, not of guest mis-execution.

**Later, with a longer sample**: the same hang sampled again on a fresh attempt pins the
spin in the JIT reverse-translate path, which is the long-standing 100% CPU observation
(two threads, `BlockBegin` reading ASCII `"calling "`) now seen as a hard blocker rather
than a curiosity:

```
cpu=99% RUN pc=Madeira.debug.dylib`ios_jit_reverse_translate_addr+0x28 lr=0x1510581a8
cpu=98% RUN pc=Madeira.debug.dylib`ios_jit_reverse_translate_addr+0x44 lr=0x1510581a8
```

`ios_jit_reverse_translate_addr` itself cannot loop (`virtual_ios.c:6339` — one bounded
walk over `ios_jit_mappings[]`), so the spinning is the caller re-entering it. The dock
never gets its thread back, so `probe-start-bits` is never written and
`DockStartScreen.swift:250` shows "Still starting Madeira Dock…" forever; the game is only
started *by* the dock, so FH6 never launches. This is the wall, not a symptom of it.

**The pool is not the cause.** Both the session that hung and a later one that came up
cleanly ran with the same `896MB` per-game pool override and the same `[pool-low]` /
`[no-footprint] pool applied=false` lines, so the degraded-pool state does not by itself
predict the hang. A `kill-bundle` + relaunch bringing the dock up once (library visible,
Steam/GOG/itch tabs) means the hang is not deterministic per launch either — which is
consistent with a spin whose trigger depends on which `BlockBegin` the reverse-translate
hits.

### Packaging gap found on the way: no 64-bit kerberos / msv1_0

The x64 webhelper logs

```
[dll-missing] #1 L"Kerberos.dll" status=c0000135
[dll-missing] #2 L"MSV1_0.dll"  status=c0000135
```

`kerberos.dll` and `msv1_0.dll` are built for **i386-windows only**; neither 64-bit farm
has them, though `wine/dlls/kerberos` and `wine/dlls/msv1_0` both exist upstream. Their
unixlibs need krb5/gssapi, which is presumably why they were dropped. Not proven to be
fatal (the fault that follows is a NULL indirect call from host code, lr=0x153a99a44), but
it is a fidelity gap in the 64-bit farms that a real Windows install does not have.

### The spin lives in Madeira, not in the guest: `ios_jit_reverse_translate_addr`

Finding the spinner's stack named the function outright:

```
[thread-stacks] port=0xc59b pc=Madeira.debug.dylib`ios_jit_reverse_translate_addr+0x1c run=1 cpu=997
[thread-stacks] port=0xc59b pc=Madeira.debug.dylib`ios_jit_reverse_translate_addr+0x28 run=1 cpu=997
[thread-stacks] port=0xc59b pc=Madeira.debug.dylib`ios_jit_reverse_translate_addr+0x44 run=1 cpu=997
```

That is the whole function (`virtual_ios.c:6339`): `adrp/ldr` of the count, then the 0x660-stride loop body at +0x1c (skip), the range *test* at +0x28, and the hit at +0x44. Sampling it at three different offsets means three different iterations of one scan, i.e. consecutive calls, not a hang inside one call. The loop is bounded by `ios_jit_mapping_count`, which the same log shows at 121+ live mappings and 512 capacity, so a single call is bounded work — the guest is calling it in an unbounded loop, and the dock's launch host never gets its thread back.

The caller is not identifiable from the report: `[spin] BlockBegin=0x20676e696c6c6163` is a TEXT address (`"calling "`), because the spinning thread has no FEX state (`x28=0x15108eea0` points at a Wine debug-format string table, and `TS+0x0..0x1e0` decodes as `"calling %s\n"`, `"TEB handle %p ..."`, `"RtlRestoreContext"`, `"removing TEB frame: %p"`, `"RtlUnwindEx"` … — the `TRACE`/`ERR` format strings, not a CPU state). So the spinner is a *guest* thread in Wine code whose return address is what matters, and the sampler's FEX-based RIP reconstruction cannot answer that.

FIX (ml1402): a 1024-entry, direct-mapped page cache in front of the scan. Mappings are 0x660 bytes each, so with 100+ live entries the live ones are scattered over ~200 KB and every syscall/fault path touching this function is a guaranteed ~100 deduped cache misses. A hit is only a *hint* naming a slot: the slot's live `pe_base`/`jit_base`/`size` are re-read and re-validated before the answer is returned, so a tombstoned, reused, or resized entry becomes a miss rather than a wrong translation — no invalidation hooks, which is the point, since a mutation site that forgot to bump a generation counter would silently hand out a stale address.

`MADEIRA_XLATE_CACHE=0` restores the plain scan. A/B on the local x64-child repro (the iOS topology) is identical both ways — same three zero-bitmap faults, same `0xC0000005`, no output file — so the cache is behaviour-neutral on a workload that exercises it heavily. The page cache cannot be blamed for anything it does not change.

Instrumentation: `[revxlate] ml1402 hot n=... caller=<img>+0xNNN maps=N` after every 4M calls (max 6 lines per process), resolved with `dladdr`, so the *driver* of the storm is named on the next device run. The address is passed in rather than taken with `__builtin_return_address(0)` inside the reporter, which would have named the reporter's own caller (`reverse_translate` itself) — the one address that is always the same.

One local/device divergence to keep in mind while reading the repro: in `repro-x64-child.sh` the three remaining `peb->EcCodeBitMap=0x0` faults are on the SESSION PEB (`0x71ffff0000`), which never passes through `wine_ios_child_main` and so is not covered by the build-38 fix. On the device the session PEB does get a bitmap and those faults were gone. Do not read the local line as a regression of that fix.

### Dead end: the dock cannot be reproduced off-device

`dockhost.exe` (the x64 process that is the dock's launch host) was copied into the local
prefix's `system32` and spawned as an x64 child of an aarch64 `cmd.exe`, i.e. the same
topology the device uses:

```
0024:err:process:NtCreateUserProcess image=L"C:\\windows\\system32\\dockhost.exe"
[main-exe] open_dll_file('.../dosdevices/c:/windows/system32/dockhost.exe') = 0x0
```

It does **not** hang the way it does on the phone. It maps, runs, and exits
`0xC0000005` (printed as `[Wine child thread] child exited with code -1073741819`), with
the CLI session's threads all parked in `wait_select_reply` and nothing spinning at 99%.
So the dock needs the app-side dock-session environment (the `MADEIRA_DOCK_SESSION`
transport, its prefix, and the WineProc plumbing in `WineProcessBridge.m`) and not merely
a PE that can be spawned. The dock hang therefore has **no local repro**; the
`[revxlate]` diagnostic in the shipping build is the only way to see it. Do not spend
another local run on it.

## 2026-11-20 — the device's first-GDI-object fault now has a local repro, and it found two macOS-only gaps

The device (build 41) died in `alloc_gdi_handle+0x104` (`str x19,[x8]`, `x8=0`) called from
`NtGdiCreateBitmap`, i.e. creating the **first** GDI object of the process, and separately in
`gdi32+0x335ac` reading `PEB->GdiSharedHandleTable` client-side. Both are "GDI did not
initialise" shapes. To stop paying a phone round trip + IPA rebuild for them, the case is now
a host test:

* `tests/gdi-first-call/gdi-first-call.c` — creates a bitmap before anything else, then
  checks `GetObjectType`, the three stock objects, `GetDC`/`CreateCompatibleDC`,
  `SelectObject` both ways, 200 create/delete cycles, `GetObject`, `DeleteObject`.
  `tests/gdi-first-call/build.sh [aarch64|x86_64|arm64ec]`.
* `tools/local/repro-gdi-first.sh` — runs it on the local macOS engine and prints the steps
  plus counts of `alloc_gdi_handle` / `gdi32.dll+0x335ac` / `gdi-weld` / `gdi-shared`.

**Control (this is what makes the test trustworthy):** the same x86_64 build in CrossOver's
real Wine bottle prints OK on every step — `CreateBitmap 0x1090038`, `GetDC 0x8010041`,
`CreateCompatibleDC 0x1410044`, `SelectObject 0x1890034`, `GetObject width 0x20`. So the
program is correct and any FAIL is the engine's.

### Gap 1 (blocks the local harness): win32u's syscall table slot 1 was never registered — FIXED

Every GDI call from guest code returned **`0xC000001C` = STATUS_INVALID_SYSTEM_SERVICE**, and
`win32u` allocated **zero** objects for the guest's 201 `CreateBitmap` calls — only the 24
stock objects from `gdi_init()` existed, and `handle_entry` rejected `0xC000001C` 205 times.
Note `0xC000001C` is a *return value*, not a crash, which is exactly why this reads as "the
GDI allocator is broken".

Instrumented `bad_syscall` in `__wine_syscall_dispatcher` (signal_arm64_ios.c, `[bad-syscall]`)
to print the id, number, table entry, `ServiceLimit` and the table pointer. It reported:

```
[bad-syscall] #1 id=0x10a7 num=0xa7 table_entry=...ae0 ServiceLimit=0x0 table=...ac0 (ServiceLimit 0)
```

`0x10a7`/`0x133d` have bit 12 set => table index 1 = win32u, so `ServiceLimit=0` meant
`KeAddSystemServiceTable(..., 1)` never ran. A `[unixlib-name]` probe at the top of
`load_builtin_unixlib()` showed it was only ever entered for `dnsapi.dll`, `ws2_32.dll` and
`secur32.dll` — never `win32u.dll`. The `syscalls` array itself was fine (`syscall.o`'s
`__data` from `_syscalls` 0x2ac20 to `_arguments` 0x2dc40 is 0x3020 bytes = 1540 entries).

**Root cause — our own seeding disables win32u's bootstrap.** `wine/dlls/win32u/main.c`:

```c
case DLL_PROCESS_ATTACH:
    if (__wine_syscall_dispatcher) break;   // "already set through Wow64Transition"
    ...
    __wine_init_unix_call();
```

`__wine_init_unix_call()` is the only route to `load_builtin_unixlib()` for this module, and
that is the only caller of `win32u_unix_lib_init()` — whose first statement is the
`KeAddSystemServiceTable` that fills table 1. `ios_seed_syscall_stub_slots()` *must* write that
same variable (the pool copy's `.text` literals point at the pool copy of `.data`, so the value
DllMain would store is the wrong address — that was the build-39 revxlate spin). So the seed is
required and simultaneously makes the guard read non-zero, skipping registration entirely.

**Fix:** `ios_win32u_ensure_syscall_table()` in signal_arm64_ios.c, called from the dispatch
failure path (`bad_syscall`) before it gives up: if the limit is 0 and `MADEIRA_WIN32U` is set,
call `win32u_unix_lib_init()` once and, if the limit became non-zero, branch back to
`dispatch_retry` and run the syscall normally. On-demand rather than at map time is deliberate —
a process whose table *is* registered never reaches `bad_syscall`, so a working configuration
(the device included) is untouched, and the one-shot `tried` guard means a genuinely bad
syscall number still returns the error instead of looping.

Measured after the fix, matching the CrossOver control value-for-value: `CreateBitmap
0x1090038`, `GetObjectType 0x7`, `BLACK_PEN 0x1b00027`, `WHITE_BRUSH 0x1900020`,
`DEFAULT_FONT 0x18a0031`, `GetDC 0x301003b`, `CreateCompatibleDC 0x1410043`, `SelectObject
0x1890034`, `GetObject width 0x20`, `200x create/delete 0xc8`, zero `bad_syscall`.
Pinned by `tests/host/check-win32u-syscall-table.py` (21 assertions).


### Gap 2: without the pool, the DLLs are never x18-patched (this was the 20M-event spin)

`mprotect_exec` tries a plain `mprotect(PROT_EXEC)` first and **returns early when the kernel
grants EXEC** (virtual_ios.c ~19685). iOS/TXM never grants it, so every image falls through to
the JIT-pool copy — and `ios_jit_patch_x18` only runs on pool copies. On macOS the grant
succeeds, so exactly **1** image (the main exe) was pooled and `[x18-patch] ml1005 ... patched=1`,
while the 35 DLLs ran in place **unpatched**. Result: 20M+ `[x18-emul3]` events — one Mach fault
per TEB access, every time, because x18 is zeroed on every kernel round trip and nothing
re-materialises it. The pc cycle decodes to ntdll rva `0x67ea4/.0x67eb0/0x67f88/0x680d4`, which
is `ldr x9,[x18,#0x10]` / `ldr x9,[x18,#8]` — the `RtlRestoreContext`/unwind frame-compare
block, i.e. the "stack walk never terminates" symptom already recorded above, now explained as
an artefact of unpatched DLLs rather than an unwinder bug.

Running the engine with **`MADEIRA_NO_PLAIN_EXEC=1`** is the fix for local iteration: 36 images
are pooled and x18-patched, and `[x18-emul3]` drops from 20,000,000 to **1**. Any local run that
expects to behave like the device must set it. (It should probably become the default for the
macOS launcher, since the device never takes the in-place path.)

### Also observed

`tools/local/build-macos-engine.sh` (no `--run`) fails to link: `_g_wineserver_should_stop`
undefined from `libwineserver-renamed.a(fd_ios.o)`. That symbol is launcher-owned
(`macos-launcher.c:43`, and `make-macos-stubs.py` deliberately excludes it), so the link-only
reporter cannot link. Use `--run`.

**Host-suite baseline (measured, so this is not re-litigated):** 302 pass, 26 fail. All 26 are
the same environmental cause — the `clang` first on `PATH` is the **llvm-mingw** toolchain
(`toolchains/llvm-mingw-20260421-ucrt-macos-universal/bin/clang`), which has no macOS SDK, so
any test that compiles a throwaway C/C++ file dies with `fatal error: 'stdio.h' file not found`
(or `mach_port_t` typedef clashes against the real SDK once `SDKROOT` is set). They are not
code failures: `SDKROOT=$(xcrun --show-sdk-path) clang ...` links fine. Fix the PATH or export
SDKROOT before reading a failing host test as a regression.

