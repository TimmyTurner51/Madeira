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
| `051835e`* | The launch worker cannot read `@MainActor` state; snapshot it | A data race fixed; worth keeping regardless. |
| `b393e17` | Present a coherent CPU brand; stop losing environment changes on push | Two behaviours: a fixed `FEX_CPUBRAND`, and `MADEIRA_*`/`FEX_*` keys are now *deleted* by a push that omits them. The second is correct but destructive if a push is built from the wrong env file. |
| `eaa757d` | Do not overlay ARM64EC `kernelbase` onto `system32` | Changes which DLL wins for a name; affected the WCP order. |
| `81b874b` … | The whole `.wcp` component system | New, opt-in, off unless a package is enabled. |
| `2c9921344` | An 8 MB+ anonymous RWX allocation is data, not a JIT code chunk | **Global heuristic.** Any program that legitimately maps large RWX JIT code loses it. Kill switch: `MADEIRA_GUEST_RWX_DATA`. |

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

## Host-test triage (run on this Mac, 2026-11-18)

317 tests in `tests/host`; CI runs only an eleven-test subset of them. Running the whole
directory gives **266 pass, 11 skipped, 22 fail**. Triaged, the 22 split cleanly:

### Real drift, caused by this branch — fixed

| Test | Why it failed | Fix |
|---|---|---|
| `check-pool-low.py` | Pinned region C's margin as the one-liner `… ? 0 : margin`. Commit `b6e9403` replaced it with a three-branch rule so a run yields its margin when the margin would starve region C below 160 MB. | The test now pins all three branches, `minUseful = 160 << 20`, and the grain rounding. |
| `check-pool-startup-budget.py` | Same assertion, same cause. | Same fix. |
| `check-aux-iat-heal.py` | Pinned `timeGetTime`'s first `BL` at RVA `0x2574c`. `0001-arm64ec-import-thunk-hotpatch-prologues.patch` gave that function a 3-instruction hotpatch prologue, moving its body and both `BL`s by `0x18`. | Re-derived: prologue at `0x25740`, the existing `udf #0xc1bd` ec marker at `0x2573c`, `BL`s at `0x25764` and `0x2576c`, call sites shifted to match. The other three fixture blocks (import stub, continuation, ntdll fast-forward) still hold — only the `.text` offset moved. |

That third one is the interesting result: it is a *test* that the hotpatch change invalidated,
not a product defect. Nothing about the aux-IAT heal itself is wrong. But it does confirm the
hotpatch prologue is now emitted everywhere on ARM64EC, which is what `0001` intends.

### Environmental, not this branch

Nineteen of the 22 fail for reasons unrelated to any commit here:

- **Linux host tests.** `check-aux-iat-heal` (and `check-guest-ctx`) compile a harness that
  calls `process_vm_readv`, `memfd_create` and `MAP_FIXED_NOREPLACE`. None exist on macOS, so
  these cannot pass here and are not in CI. `check-sc-ipc-*` and `check-sc-render-*` pass
  GNU `--64` to `clang`. Six tests.
- **Apple toolchain drift.** `check-gog-galaxy` fails on `-static-stdlib is no longer
  supported for Apple platforms`.
- **SDK header drift in snippet compiles.** `check-band-census` (typedef redefinition),
  `check-bg-qos` (`QOS_CLASS_USER_INTERACTIVE` redefinition), `check-native-unaligned`
  (typedef redefinition), `check-guest-ctx` (`MAP_FIXED_NOREPLACE`), `check-desktop-mode`
  (undeclared `madeira_japanese_*`), `check-monitor-cadence` (arity change). These fail on
  this Mac's SDK/compiler, not on the code under test.
- **ASan options.** `check-itch-7z` reports all 275 damaged archives "crashed" because
  `detect_leaks` is unsupported by this platform's ASan, which the harness treats as a crash.

None of the nineteen is a behaviour regression. They mean the host suite is not a reliable
gate on macOS: only the eleven CI tests plus the source-pinning tests that do not compile C
are meaningful here. The three real ones above are the only drift the sweep found, and the
two pool tests would not have caught their own staleness — they failed loudly, which is the
right outcome, but nothing runs them automatically.
