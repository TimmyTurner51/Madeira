# Regressions from stock Madeira

Every change on `wcp-components` since `origin/main`, split into what a user can see and
what only the shared ARM64EC stack sees. The point of the list is that the Forza Horizon 6
work did not stay inside a Forza-shaped box: most of it is **unconditional changes to the
dispatcher, the exception path and the PE rebuild**, which every ARM64EC program uses.

This has already cost us once. The `dockhost.exe` crash of 18 Nov was collateral damage
from the FH6 patches, not an independent bug — see
[forza-horizon-6-ios.md](forza-horizon-6-ios.md).

## The stock pins (so an A/B is possible at all)

The FH6 fixes are **committed into the wine and FEX forks**, not only carried as
`build/*-patches/*.patch`. Those patch files are mostly already in the pin, which is why
`apply.sh` reports them "already applied" or "already evolved". So the only way to build a
stock stack is to check out the commit *below* the FH6 series:

| Submodule | Stock (before FH6) | Current | FH6 commits on top |
|---|---|---|---|
| `wine` | `ddf92bab` (`vkd3d-shader/fx: fx_2_0 numeric states…`) | `44ae038f` | 18 |
| `FEX` | `1dc6ed493` (`Merge willfaust/FEX#36`, branch `ios-fh6-port`) | `f5b00ebaa` | 12 |
| `dxmt` | `e2305405` (unchanged by the FH6 work) | `e2305405` | 0 |
| `madeira-dock` | `76f07ea6` (`fh6-ceg-service`) | `76f07ea6` | — |

`tools/build/stack-pin.sh` reports and moves these pins (`--show`, `--stock`, `--fh6`), so
"does stock still work" is one command plus a rebuild rather than an archaeology exercise.

## The wine fork's 18 commits

All are in `dlls/ntdll`, all unconditional, none has a kill switch.

| Commit | What it changes | What it can break |
|---|---|---|
| `0759f4d2` | Sync ARM64EC dispatcher slots into the JIT pool as pointer aliases | Every ARM64EC call that goes through a dispatcher slot. Wrong classification sends a call to emulation or to a stale alias. |
| `ee695c8f` | Sync bound import slots into the pool copy before the DllMain walk | A slot judged unbound is left as filler; a slot wrongly judged bound gets a bad pointer. Fires for every DLL's DllMain. |
| `b0a7bf9d` | `0xcc` trap filler is not a bound import slot | Same population; a false positive here is an immediate `pc=0`. |
| `b838dc06` | Report the `GetCommandLineA` slot rva and its PE value | Logging only. |
| `58061517` | Sync hotpatched import thunks into the pool copy | The hotpatch prologue is now written into the pool copy too; a mis-sync corrupts the thunk for every caller of that import. |
| `94ef275f` | Sync the hotpatch halfword at `+8` | Same, one instruction later. This was the `enter_jit` unblock. |
| `432354ad` | Log Wine-only export strings in mapped modules | Logging only, but it walks every module's exports at startup. |
| `96d177c6` | FNV-1a every PEB module's export names for the Denuvo unix hash | **Startup cost on every module, every launch.** Also the only reason `wine_get_unix_file_name` is hidden, which is a change in what Wine advertises to every program. |
| `b633c163` | Do not restore FEX hooks after Denuvo's ntdll `.data` exec protect | Skips hook restoration on a page shared by all ARM64EC code. |
| `f2c8a65c` | Keep `ios_restore_fex_hooks` out of line so the 21 writes cannot run away | Contains a hazard that existed before; changes code shape only. |
| `b9de8f30` | Dump PE vs pool ntdll `.data` after the exec protect | Logging only. |
| `29b44f29` | Report `PAGE_EXECUTE_READWRITE` after Denuvo's protect | Changes what `VirtualQuery` answers for that page **for any program that protects it**. |
| `828d00b9` | Keep ntdll `.data` executable after Denuvo's WRITECOPY restore | Changes page protection semantics on a shared page. |
| `3ddfe285` | Run Denuvo's `pWow64PrepareForException` from the PE view | Adds work to the KiUser path. |
| `259afdbb` | Call that hook through `ExitToX64` | **Exception delivery is now conditional on `ExitToX64` dispatch being right** — the same machinery that broke the dock. |
| `6f9c54b9` | Probe Denuvo's decrypt-map state at the KiUser hook | Adds a walk to the KiUser path for candidate addresses in the exe's range. |
| `fb4225a6` | Print the decrypt-map table as pointers | Logging only. |
| `44ae038f` | Report when the `#UD` hook's opcode check cannot match | Logging only. |

The last six exist only to *diagnose* Denuvo. They run inside the exception path of every
ARM64EC program and buy nothing for anything that is not Forza Horizon 6. If a regression
hunt starts anywhere, it starts by building `ddf92bab` and seeing whether the symptom
survives.

## The FEX fork's 12 commits

| Commit | What it changes | Risk |
|---|---|---|
| `fba02548c` | Instrumentation and the uninitialised-emulator exit | **Changes control flow in `ExitToX64`** when FEX looks uninitialised. |
| `f95c20bc4` | Report which route reaches `enter_jit` | Logging, but on a hot path. |
| `7644eadb6` | Fix the gate report's stack-alignment fault | Fixes a real fault; changes stack use. |
| `583fbd00e` | Decode guest RWX PE pages from the iOS pool alias | **Decodes from a second copy of the code.** A stale alias is a stale instruction. |
| `062205f2b` | Keep a small guest RWX SMC interval when iOS restates the page without EXEC | SMC bookkeeping breadth. |
| `12ed8a268` | Complete SMC stores into the PE pool alias | Writes land in two places; a missed one is a stale block. |
| `cf8d0eb25` | Log the dock CPU area, hide hypervisor leaves | Changes CPUID results for every program. |
| `f463650d7` | Checkpoint the CPU area after CRT init | Logging. |
| `09017ba10` | Let the `enter_jit` gate report a dead stack instead of dying | Changes failure behaviour on a bad stack. |
| `bd63fbf03` | Spill the `enter_jit` gate to static memory, not through SP | **Rewrites the stack protocol of the gate.** The dock crash was this patch's own SP spill. |
| `8815561c5` | Report the `enter_jit` route once, not 295,583 times | Logging cap. |
| `f5b00ebaa` | CPUID: stop contradicting ourselves about the processor | Changes the reported CPU brand for every program. |

## App-side changes that are not FH6-specific

| Commit | What it changes | Risk |
|---|---|---|
| `f0e0325` | Debugger detach becomes `MADEIRA_KEEP_DEBUGGER_ATTACHED` | The detach now happens at a fixed early point; a device with a slow attach can race it. `[early-detach]` in the log. |
| `ml1290` | A second session reuses the first session's JIT pool instead of requesting another (`ios_jit_pool_new_session`, `[pool-reuse]`) | Removes the "quit the game, press Play again, held at Enable JIT" failure that early-detach created. The pool's head bump, mapping ledger, freelist, FEX tail carve and allocator hole are reset; the pool's identity (RX/RW/size) is not. A second session that behaves oddly should be compared against a cold app launch — reuse is the difference. |
| `051835e`* | The launch worker cannot read `@MainActor` state; snapshot it | A data race fixed; worth keeping regardless. |
| `b393e17` | Present a coherent CPU brand; stop losing environment changes on push | Two behaviours: a fixed `FEX_CPUBRAND`, and `MADEIRA_*`/`FEX_*` keys are now *deleted* by a push that omits them. The second is correct but destructive if a push is built from the wrong env file. |
| `eaa757d` | Do not overlay ARM64EC `kernelbase` onto `system32` | Changes which DLL wins for a name; affected the WCP order. |
| `81b874b` … | The whole `.wcp` component system | New, opt-in, off unless a package is enabled. |
| `2c9921344` | An 8 MB+ anonymous RWX allocation is data, not a JIT code chunk | **Global heuristic.** Any program that legitimately maps large RWX JIT code loses it. Kill switch: `MADEIRA_GUEST_RWX_DATA`. |
| `ml1214` | `WCPLaunchEnvironmentStore` reads the live `state.json` when nothing primed it | Turns a dead channel live. Before this, a component's `environment` reached a launch only if the Components settings screen had been opened in that process. Safe by construction: a legitimately empty publish still counts as an answer, so no stale keys can be resurrected. |

\* listed for completeness; it is a bug fix with no behavioural risk.

## What is not covered

- **No shared-code change has a runtime kill switch.** The only switches in the series are
  `MADEIRA_GUEST_RWX_DATA` (the 8 MB RWX heuristic), `MADEIRA_PATCHES_STRICT` (build), and
  `MADEIRA_REV` (a log tag). Everything else is always on. The practical A/B is therefore
  pin-based, which is what `tools/build/stack-pin.sh` exists for.
- The 102 rebuilt PE DLLs under `app/Madeira/{aarch64,arm64ec}-windows` are outputs of those
  submodule pins. They are not independently reviewable; the pins are the reviewable unit.
- No host test asserts that a stock stack still boots a non-FH6 ARM64EC program. That is
  the gap a sweep should close first, and it needs a device run rather than a test.

## A trap for the next reader: the device keeps two `state.json` files

Only one of them is live, and reading the other produces a confidently wrong answer.

| Path under the LiveContainer container | What it is |
|---|---|
| `Documents/Applications/com.willfaust.madeora.app/state.json` | **stale**; the app never reads it. Holds the old twelve-key FEX preset. |
| `Documents/Data/Application/EDAFB512-…/Documents/Components/state.json` | **live**; this is what `WCPComponents` loads. |

`ml1214` was first written up from the stale file and concluded the FEX preset "had never
been in effect". The live file at that moment held the emptied preset (`e34deab`), five
non-FEX keys only. The conclusion was wrong and the section is corrected in
[forza-horizon-6-ios.md](forza-horizon-6-ios.md). The narrow finding that survived is real
and is recorded there: **none** of the five keys were exported either, because
`WCPLaunchEnvironmentStore` was primed only by the Components settings screen. So every
component-environment experiment after `ml1254` measured nothing.

## Host-test triage (run on this Mac, 2026-11-18)

317 tests in `tests/host`; CI runs only an eleven-test subset of them. Running the whole
directory gives **283 pass, 24 fail, 0 skipped**.

Newest full sweep (2026-11-19, after `ml1217`-`ml1219`): **298 pass, 14 fail**. Every
remaining failure is on the environmental list below; none is a behaviour regression.

Newest full sweep (2026-11-19, after the entry-head work): **300 pass, 13 fail** — the
`check-fh6-entry-head.py` addition, plus one flaky test passing this round. The 13 are
exactly the environmental set (`check-aux-iat-heal`, `check-band-census`, `check-bg-qos`,
`check-guest-ctx`, `check-guest-instruction`, `check-native-unaligned`, the six
`check-sc-*`, `check-vulkan-static`); no new name appears.

Newest full sweep (2026-11-19, after `check-fh6-context.py`): **301 pass, 14 fail**. The
same environmental set plus `check-vcruntime`, which is on that list too. This sweep also
caught one genuine drift that the earlier ones had missed and that is now fixed:
`check-config-catalog` was failing because `build/ntdll-unix/virtual_ios.c` had gained a
`getenv("MADEIRA_IMAGE_PATCH_RVA")` without the generated catalog being regenerated. It is
worth running the whole directory, not the CI subset, for exactly this reason.

Known flakiness: `check-hardware-input.py`, `check-hidpad.py` and
`check-harmless-warnings.py` occasionally fail *inside* the full sweep and pass
standalone (measured 2026-11-19: one sweep reported 278/27, the very next reported
281/24 with no change in between). Re-run them individually before treating them as
regressions.

A note on how these numbers were first mis-measured, because it matters for trusting them:
the first sweep classified a non-zero exit as "skipped" whenever the output contained
`skip`, and a real assertion message — `FAIL: the export is written BEFORE
configureLaunch(), whose Dock early return would otherwise skip it` — matched. That hid six
genuine failures and six tests' worth of drift behind a reassuring "11 skipped". The
classification now keys on `SKIP:` / `\bskipped\b` **and** the absence of `FAIL`, `FAILED`,
`Traceback` or `error:`. Nothing in this directory actually skips on macOS; it fails.

One verification in that sweep was also wrong in a second way: `python3 test.py | rg …;
echo $?` reports `rg`'s status, not Python's, so a test that traced back with a `NameError`
was recorded as passing. Re-check every one of these with the exit status of the interpreter
itself. That mistake is what kept `check-wcp-component-env`'s two hidden failures alive.

### Real drift, caused by this branch or by a later branch commit — fixed

| Test | Why it failed | Fix |
|---|---|---|
| `check-pool-low.py` | Pinned region C's margin as the one-liner `… ? 0 : margin`. Commit `b6e9403` replaced it with a three-branch rule so a run yields its margin when the margin would starve region C below 160 MB. | The test now pins all three branches, `minUseful = 160 << 20`, and the grain rounding. |
| `check-pool-startup-budget.py` | Same assertion, same cause. | Same fix. |
| `check-pool-split.py` | Sliced the source on markers that `ml1263` deleted, then `swift.index()` raised `ValueError: substring not found`. It also pinned `… && windowHeld && !pairOff`, but `ml1263` deliberately dropped the `windowHeld` gate after an unwindowed run first-fit a shrunk pool into the hole that swallows `0x140000000` (BAD POOL, Wine never started). | Re-pinned to the current invariant, now asserting the gate's **absence** plus the reason it went (`ml1263:` log line), the above-window `run.base >= exeWinBase + exeWinSize` filter, the `128 << 20` / `64 << 20` region floors, and that the first-fit plugs live in the take block. |
| `check-aux-iat-heal.py` | Pinned `timeGetTime`'s first `BL` at RVA `0x2574c`. `0001-arm64ec-import-thunk-hotpatch-prologues.patch` gave that function a 3-instruction hotpatch prologue, moving its body and both `BL`s by `0x18`. | Re-derived: prologue at `0x25740`, the existing `udf #0xc1bd` ec marker at `0x2573c`, `BL`s at `0x25764` and `0x2576c`, call sites shifted to match. The other three fixture blocks (import stub, continuation, ntdll fast-forward) still hold — only the `.text` offset moved. |
| `check-hw-registry.py` | Pinned the pre-`ml1303` brand path: three `memcpy(&Res, Data.ProductName …)` calls with `+ 16` / `+ 32`. `b393e17` replaced all of it with one `GetBrandString(CPU)` accessor so a coherent x86 brand can override the host ARM core name (leaves 0/1 announce GenuineIntel/Skylake, so "Apple Avalanche (M2 Max)" describes a processor that cannot exist). | Pins the new invariant instead: all three brand leaves read `GetBrandString(CPU)`, leaves 3/4 offset by 16/32 with the matching `strlen(Name) - N` clamp, the override falls back to `PerCPUData[CPU].ProductName`, and the `ml980` `CurrentCPUIndex()` bound is intact. |
| `check-wcp-component-env.py` | Three things, layered so each hid the next. (1) It located the export with `body.find("WCPComponentsModel.shared.launchEnvironment")`; `051835e` moved the read to `WCPLaunchEnvironmentStore` because `applyEnvironment()` runs on the launch worker and the model is `@MainActor`. (2) It then died on `json.loads` with `NameError: name 'json' is not defined` — it imported `re` and `Path` but not `json`, and nothing had exercised that line since `b393e17` added it. (3) Behind both was real drift: it required `FEX_CPUBRAND` to start with `Intel(R) Core(TM)` and `FEX_LOG_CPUID_LEAVES` to be set, but `e34deab` deliberately emptied the preset's `FEX_*` map after the 11:04 / 11:37 comparison showed the preset is what brought the permanent `#UD` back. | Accepts either accessor (so it guards the **order**, not the store's name), imports `json`, and now asserts the decision that was actually made: the FH6 preset carries no `FEX_*` keys at all, and its own description says why, so a future "helpful" default fails here. |
| `check-frontend.py` | Its standalone Swift harness stubs every dependency of the code it extracts, and it never learned about `WCPLaunchEnvironmentStore`, so the harness did not compile: `cannot find 'WCPLaunchEnvironmentStore' in scope`. | Added the stub. The test then reported `FAIL` with no failing assertion, which is how this was found — the harness failure path appends to `failures` without printing a `FAIL:` line. |
| `check-dock-installers.py` | `resolve()` returns the caller's casing on a case-insensitive volume (the `fileExists` branch) and the on-disk casing on Linux (`contentsOfDirectory` branch). The test asserted `== "Tool.EXE"`, so it could only pass on a case-sensitive filesystem. | Compares case-insensitively — the invariant is that the path resolves, not which casing the platform's first branch returns. |

### Real drift found by the 2026-11-19 sweep — fixed, and what it says

A full sweep was run and every failure inspected individually rather than accepted against
the list below. Seven tests were **not running their own checks**: they compiled, or started,
and then died before asserting anything, and had been counted as "environmental" ever since.
All seven now run:

| Test | Why it never ran | Fix |
|---|---|---|
| `check-d3d9-splitlock` | `-latomic` is a GCC/Linux library; Apple's `ld` has no `libatomic`. Both source pins printed PASS, then the C harness never built. | Pass `-latomic` only off Apple platforms; word-sized `std::atomic` inlines to LSE on arm64. |
| `check-depot-write-failures` | The fixture had drifted from three product APIs: `SteamPeerChunkSource`, `ChunkEntry.sha`/`shaHex`, and `DepotPlan.installURL`. Swift failed on `cannot find type` and the sanitized harness never built. | Added the peer stub (`serves`/`fetch`/`recordFailure`/`recordSuccess`, `SteamLANPeer.ChunkResponse`), `CommonCrypto`, the `sha`+`shaHex` pair, and `installURL`. |
| `check-swap-coverage` | `ios_donor_system_free` moved *into* the marked `swap-tier core` slice, so the prelude's stub became a redefinition and `swap.c` did not compile. | Emit the stub only when the core does not already define it; the real one uses `host_statistics64` and works on macOS. |
| `check-tls-jit-sync` | A new comment inside `arm64ec_init_dispatch` names `arm64ec_update_hybrid_metadata`, so `sig.index(name)` found the comment *before* `update_hybrid_pointer` and the slice came out backwards. | Bound the slice at the function's definition (`\nvoid arm64ec_update_hybrid_metadata(`). |
| `check-veh-registration-probe` | Pinned the log tag `[veh-add] ml1252`; the report is now `ml1254`. A tag bump for changes below the report turned the test into `substring not found`. | Pin the report's *shape* and the stable `[veh-add] ml` prefix, not the number. |
| `check-monitor-cadence` | Called `pthread_setname_np(thread, name)`, which is Linux's two-argument form; Darwin's takes the name only, so the harness did not compile. | `#if defined(__APPLE__)` for the one-argument call. |
| `check-desktop-mode` | Its extracted per-launch block calls `madeira_japanese_on`, which the harness never included, so it had never run its ten assertions. | Extract the real function and give it `madeira_cfg_get` from the header-only `build/madeira_cfg.h`, with `-I build` and `-Wno-unused-function`. All ten pass. |

A second Darwin-only class turned up while classifying the rest: **Apple's AddressSanitizer does
not implement LeakSanitizer**. `ASAN_OPTIONS=detect_leaks=1` makes every instrumented run abort
with `detect_leaks is not supported on this platform`, which the harness sees as a failure of
whatever that run was testing. `check-itch-7z` reported *275 damaged archives crashed* — all
275 of its real assertions — and `check-wg-parser` and `check-guest-instruction` died after
their pins had already printed PASS. All now set `detect_leaks` only off Apple platforms; the
leak check is a Linux extra, and the archives, the call tables and the instruction cases are
the point. `check-wg-parser` and `check-itch-7z` pass as a result.

**`check-execreq-leave` is the one real product finding** (marked `ml1218`). The vendored
`app/Madeira/arm64ec-windows/ntdll.dll` was refreshed from the component build in `4c2f80c`,
and the memory-notify site it patched now calls `ios_map_gate_probe()` with eleven
arguments. That changed the register allocation (`w25` → `w20`) and moved
`pNotifyMemoryProtect` off `+0xea8`, so **not one word of the 17-word probe signature
survives** (`0x72001f3f`: 0 occurrences; `0xf947550b`: 0 occurrences). `ios_patch_execreq_leave`
is now a no-op on current images, which is correct — wine `38aa753f98b` (`ml1259`) fixed the
probe in source, so there is nothing to patch. The test now asserts (a) nothing is
recognised and nothing is written, and (b) structurally, in
`wine/dlls/ntdll/signal_arm64ec.c`, that `NtProtectVirtualMemory` enters the callback once,
returns the raw syscall on the not-entered path, and calls `leave_syscall_callback()` before
each of its three entered exits. Restoring the byte-level refusal checks needs a signature
re-derived from the current image.

The lesson is the same one this document already learned about grepping for `skip`: a test
that fails to *compile* and a test whose assertion *fails* look identical in a pass/fail
count, and only the second one is news about the product.

The older entries in the table above follow the same pattern: a branch commit improved the
product, and a test that pinned the old shape failed loudly instead of silently passing.
That is the right outcome, and nothing runs these automatically, which is why they
accumulated.

### Environmental, not this branch

The remaining 14 fail on this Mac's platform, SDK or missing local payloads, before
reaching any assertion of ours:

- **Linux-only host tests (8).** They compile harnesses that call `process_vm_readv`,
  `memfd_create`, `MAP_FIXED_NOREPLACE`, or pass `--64` to clang: `check-aux-iat-heal`,
  `check-guest-ctx`, `check-sc-ipc-rebind`, `check-sc-ipc-split`, `check-sc-render-handler`,
  `check-sc-render-loop`, `check-sc-runstate`, `check-sc-ui-close`. None are in CI.
- **The host's page size (1).** `check-guest-instruction` models the iOS 4 KB page and asserts
  `sysconf(_SC_PAGESIZE) == 4096`. That is true on iOS and false on a 16 KB Apple Silicon
  host, where the same `mprotect` spans four guest pages and the cases stop testing what they
  say. Its LeakSanitizer problem is handled, but the page size is the real gate, so it stays
  here rather than being "fixed" into passing a weaker test.
- **Missing local payloads (2).** `check-vcruntime` needs `mfc140.dll` / `mfc140u.dll`, and
  `check-vulkan-static` needs `vulkan/vulkan.h`; neither is present on this Mac.
- **SDK typedef redefinitions (3).** `check-band-census`, `check-bg-qos` and
  `check-native-unaligned` each build a snippet that redeclares a Darwin type
  (`mach_port_t`, `QOS_CLASS_*`, `ucontext_t`) against the current SDK header. These fail on
  the SDK, not on the code under test.

That is 14. Everything else in `tests/host` now runs its own assertions on this Mac.

None of the 14 is a behaviour regression. They mean the host suite is not a reliable gate on
macOS: only the eleven CI tests plus the source-pinning tests that do not compile C are
meaningful here. The tests listed in the two tables above were the drift the sweep found, and
the lesson worth keeping is the measurement one — a triage that greps for `skip` in a failure
message will report fewer failures than there are, and a test that fails to *build* is not a
test that ran.

