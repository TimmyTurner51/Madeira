# Forza Horizon 6 — iOS launch record and current blocker

Status: **not yet playable on iOS.** The game loads, runs a large part of its own
code, and then dies on an illegal instruction inside one of its own protected
functions. This document records measured evidence only; it is not a
compatibility report and makes no performance claim.

Device: iPhone 17 Pro, game through LiveContainer inside Madeira, Steam build
`forzahorizon6.exe` (app `2483190`), ARM64EC under FEX.

## Read this first — where the investigation actually stands

**Everything under the heading "Historical: the `#UD` on a function entry is the protection's
own mechanism" was written before the mechanism was measured, and its reading is wrong.**
It is kept because the measurements under it are still valid evidence; the interpretation is
not. The dated sections from `2026-11-15 10:33` onward are the live record — jump to
[The decryptor is not exception-based](#the-decryptor-is-not-exception-based-and-the-fault-is-damage-2026-11-18)
near the end for the current state.

What is established now, and not in dispute:

- The protector allocates a 16 MB arena and then calls `image+0x537099C`.
- The first five bytes there are still ciphertext at fault time (`ea e9 6b e6 14`),
  followed by an intact MSVC prologue. They are **damage, not work in progress**.
- ~~The binary cannot register a vectored exception handler under any name — the strings
  are absent, so `[veh-chain] EMPTY` is the only state that can exist.~~ **RETRACTED
  2026-11-19 by measurement on a working x86-64 Wine.** A handler at `image+0x53E3708`
  *is* in the vectored chain and is called **304,698 times in 70 s**, servicing
  `c000001d` (`#UD`) as a direct-syscall gate. "No strings" only means no strings: this
  protector resolves exports by FNV-1a hash (confirmed — see
  [The `#UD` gate is real, and the vec-chain is not empty](#2026-11-19--the-ud-gate-is-real-and-the-vectored-chain-is-not-empty)).
  `[veh-chain] EMPTY` is therefore a **divergence to explain**, not a law of the binary,
  and `#UD`-triggered decryption is back on the table.
- `init-exit flag=01` is not a tamper verdict; `r15` is scratch there.
- The 28,416 rejected `VirtualAlloc` hints are XNU's own `VM_FLAGS_FIXED` refusal pattern,
  measured on a 16 KB-page host, and are **not** the discriminator.
- Ruled out, with evidence, and not to be retried: import thunk prologues, `imagehlp`
  exports, Wine-only export names, ntdll IAT binding, in-protector Wine detection, the
  arena's granted protection, x64 debug registers, our own IAT sync,
  the DroidDeck FEX binary, and the `FEX_*` environment. **Exception delivery is no
  longer on this list** — it is now the leading suspect (see the 2026-11-19 section).

The open question is the protector's own decision between a successful arena allocation and
its first call into protected code. It is inside anti-tamper code, and it has to be found by
reading the initialiser at `0x53cadac` (real setup at `0x53cae94` → `0x535ae50`), not by
instrumenting the emulator.

## Historical: the `#UD` on a function entry is the protection's own mechanism

> **Retracted as a model.** The `#UD` is not a decrypt trigger here, because nothing in the
> process can catch it. What follows is kept for its measurements only.

`build/wine-patches/README.md` records this shape at RVA `0x537099C`, and it is what the
earlier notes reasoned from:

> the anti-tamper read its own imports as hooked, set its tampered flag, and then
> declined the `#UD` its own encrypted function prologues raise, so the VEH
> returned `CONTINUE_SEARCH` without decrypting.

The reading drawn from that was: an entry that begins with an undecodable byte is not by
itself evidence that nothing was ever decrypted; it is the protected image's normal form,
and the `#UD` is the trigger the protection uses to decrypt that function on first call.
**That last part is the retracted half.** The observation about the undecodable bytes is
still true and still matters; the inference about a `#UD` trigger does not, because nothing
in this process can handle a `#UD`.

Supporting measurements:

- The image's first executable section is 7.740 bits/byte and 5,985 functions
  begin with bytes that are not a valid 64-bit instruction.
- Each of those still decodes from a later byte, and the section's
  `UNWIND_INFO` `prolog_size` accounts for the scrambled prefix exactly
  (`5 + 27 = 32` at RVA `0x537099C`).
- At RVA `0x53749D0` memory and the file both hold
  `d4 7d f5 82 cb 91 0b 1f 93 42 01 82 48 8b f8 48`. `0xd4` (`AAM`) is invalid
  in 64-bit mode, so FEX decodes one byte and reports
  `Invalid instruction in entry block`; real code (`48 8b f8`, `mov rdi, rax`)
  begins at `+0x0b`.
- Plenty of the image plainly does execute: the process installs and enters SEH
  handlers at `forzahorizon6.exe+0x5A66460` and `+0x5EAA3B8`.

## The exception reaches the game and is declined

The `#UD` is not lost in Wine's exception path. The run logs, in order,
`Passing through exception`, `[exc] ml811 code=c000001d addr=000000012D3709D0`,
both of the game's own handlers (located by `[seh-xlate]`), and only then Wine's
unhandled filter (`[unwind-root] ml633 … unhandled-exception filter frame`).
`[SEH_RATE] n=1` confirms a single dispatch: the handler returned, and it did not
resume execution at the faulting address.

So the question is not "why did Wine lose the exception" but "what did the
protection decide, and on what evidence".

## The failure is at 4.5 s, before the anti-tamper's own check batch

Timing puts the decline earlier than the documented integrity checks:

| Event | Wall clock | Relative |
|---|---|---|
| `[steam-start] app=2483190 direct source=steam` | `10:06:23.389` | t+0.0 s |
| `Invalid instruction in entry block: 12D3709D0` | — | — |
| `[exit-report] status=0xc000001d` | `10:06:27.903` | **t+4.5 s** |

`fh6_linux_handoff2.md` records that "FH6's anti-tamper runs a batch of checks
about 7 seconds after launch". Dying at t+4.5 s means that batch never ran, so
whatever declined the exception is an earlier gate — the initial licence/DRM
validation, not the post-startup integrity sweep.

Nothing has been decrypted at that point, and nothing has been asked of Steam:
the run loads `steam_api64.dll` and resizes it into the pool, and then does
nothing further with it. No Steam client IPC appears anywhere in the session.

For contrast, in the reference build this same `#UD` is handled and the game
reaches a real window: compositor logs show the window renamed to
`Forza Horizon 6` at `08:21:38`, ~57 fps of splash frames, then the documented
stall. So the `#UD` is survivable; it is the decision around it that differs.

## Candidate causes, ranked, with what would settle each

### 1. The launch path never asks Steam for a licence (highest confidence)

The launch in use starts the executable itself:

```
[steam-start] app=2483190 direct source=steam args=0 folder=program
[steam-start] direct start: the game's own Steam identity (app 2483190) published
```

That is `LibraryEntry.steamStart == "game"` (`SteamDirectStart.mode`), the mode
`SteamGames.swift` documents for "games that do not need Steam (DRM-free ones)".
It publishes `SteamAppId`/`SteamGameId`/`SteamAppPath` and runs the exe.
`steam_api64.dll` loads, but no Steam client process exists in that session, so
there is nothing to authenticate against and the licence question is never asked.

The prefix holds the app manifest and the client but no stored sign-in, and no
retained Madeira log contains `dockhost`, `steam-host` or `steam-signin`:

| Check | Result |
|---|---|
| `.../Steam/config/loginusers.vdf` | absent |
| `.../Steam/config/ssfn*` | absent |
| `.../Steam/steamclient64.dll` | present, SHA-256 `71b391fe…ecf640` |
| `.../Steam/steamapps/appmanifest_2483190.acf` | present |

`loginusers.vdf` is written by the full client UI, which Dock deliberately does
not run, so its absence is supporting detail rather than proof. What matters is
that Dock is the only path that populates the client's licence cache — an online
logon precedes any offline logon — and Dock has never run here.

The faithful path already exists and is verified against this exact client build:
`docs/MADEIRA_DOCK.md` has `dockhost.exe` load Valve's own `steamclient64.dll`,
sign in with the user's own Steam sign-in, and start the game with Valve's
`LaunchApp` — "Valve's client performs the online authentication and the licence
check. The game, its Steam API calls and any DRM run exactly as Valve ships
them." It is explicitly not a DRM bypass and fails closed without a licence.
`madeira-dock/docs/CLIENT_LAYOUTS.md` lists `71b391fe…` as its January adapter,
so the hash check will not reject this prefix.

The reference build this is compared against (FEX ARM64EC inside Proton on an
ARM64 Android device) reaches gameplay and starts the game the same way —
through the signed-in Steam client, with its UI running — never by spawning the
executable.

### 2. iOS-specific rewrites of module `.text` that Proton never makes

Proton/Android has no reason to modify module code. Madeira on iOS does, because
`x18` is reserved by the platform and cannot appear as a general register:

```
[x18-patch] ml1005 text=0x1533d4000+0x780a5 (rw=0x700b3d4000) patched=744 skipped=0 …
```

That is 744 rewritten instructions in ntdll's own `.text` (the pool copy at
`0x1533d4000`, i.e. the copy the guest executes). On a conforming machine every
module reports a zero diff — that is exactly what the conformance probe's
`TextDiff` measures, and what the reference run shows for every module:

```
module  1 ntdll.dll  … text=75bd0 diff=0 first=ffffffff
module  2 kernel32.dll … text=32310 diff=0 first=ffffffff
```

**This does not apply to the game's own `.text`, which is the section the
protection is most likely to hash.** The patcher skips any image that is not
ARM64 and has no `.a64xrm` section (`virtual_ios.c`, "skipping x18 patcher for
non-ARM64 PE"), and `forzahorizon6.exe` is a pure x64 PE that FEX emulates. The
lowest patched copy in the run is ntdll at `0x1533d4000`; the exe's copy spans
`0x148005000`–`0x14E3A1CE3`, untouched. The loader's `DllBase` also points at
the unmodified PE copy, so a module-integrity check that starts from `DllBase`
sees the file's own bytes.

This is therefore a real faithfulness divergence from Proton, but a weaker
suspect for a decline that happens at t+4.5 s, before the integrity sweep runs.

### How to settle both at once

The probe that answers this is already written and has a reference answer from a
machine where the game runs (`fh6conf.exe`, source `fh6conf.c`). Run it inside
the same Madeira session as the game and diff against the reference:

- `watch …` lines: `GetWriteWatch`/`ResetWriteWatch` semantics per write kind.
- `module …` lines: per-module `.text` bytes in memory versus the file on disk —
  the `diff`/`first` columns, which must be `0`/`ffffffff`.
- `export …` lines: the first 16 bytes of ~50 security-relevant exports.
- `cpuid`/`timing` lines: hypervisor bit, TSC rate versus `QueryPerformanceCounter`.

The `diff` column is the direct test of candidate 2, and the reference values are
`/Users/timmycraft/Library/Application Support/Cursor/AgentStores/u289638033/files/fh6_linux_conf2.txt`.

## 2026-11-15 10:33 — Dock launch: the licence path works, a pool limit is next

Routing the game through Madeira Dock instead of a direct spawn changed the
picture completely. Valve's own client, running headless in the session,
authenticated online and authorised the launch:

```
[dock-report] session-authenticated-online=1
[dock-report] session-requested-app-entitled=1
[dock-report] session-requested-app-listed=1
[dock-report] session-offline-ready=1
[dock-report] launch-request-submitted=1
[phase] spawn:L"...\ForzaHorizon6\forzahorizon6.exe" t+ 10.639s
```

That settles candidate 1: given a real, authenticated Steam session the
protection's prerequisites are met, and the game is started by Valve's client
with Valve's own `LaunchApp`. The Dock's own report ends with
`launch-client-error=46`, but that is downstream of the real failure — the
process exited within a second of being created — not a refusal to authorise.

The real failure is the pool, and it is arithmetic:

```
ml985: preferred base 0x140000000+0xb3c0000 REFUSED status=0xc0000018
[jit-pool] EXHAUSTED (image 0x132050000+0xb3c0000): want=0xb3c0000
           bump=0xba44000/0x20000000 tail_resv=0x11004000 freelist=0
wine: failed to start ... c0000017
```

- The pool was **512 MB**, not the 896 MB standard: a Dock launch defaults to the
  compact pool (`DockPerformancePolicy.compactPoolMB`), on the assumption that a
  headless client needs less.
- Valve's client had already spent **186 MB** (`bump=0xba44000`) of it on its own
  image copies before the game loaded.
- FEX's code buffers held **272 MB** (`tail_resv`).
- The game's own image copy wants **180 MB** (`0xb3c0000`, its `SizeOfImage`),
  because TXM cannot execute anything except from a debugger-allocated pool, so
  the main image is copied whole.

186 + 272 + 180 = 638 MB against a 512 MB pool, so the copy fails and the load
dies with `STATUS_NO_MEMORY`. Direct-spawn runs never hit this because the game
loaded first, into an empty 512 MB pool (`used=0xb3c4000` right after its copy).

The fix is the game's own config, which wins over both the compact-pool default
and `madeira.cfg`:

```
pool = 896
pool-split = 1
pool-pair = 1
pool-low = 1
```

The pool census at launch found no single run big enough for 896 MB, but three
usable runs — `0x1301a4000+254MB` (below the executable window),
`0x148000000+598MB` and `0x16ddc0000+290MB`. `pool-pair` takes the two above the
window as one split pool (≈888 MB), and `pool-low` moves FEX's code buffers to
the run below the window so the pool above is left to image copies. Either
mechanism alone covers the 638 MB; together there is margin.

Nothing about this touches the game: it is the same exe, unmodified, launched by
Valve's client, and the pool is Madeira's own execution substrate.

## 2026-11-15 10:40 — the game loads and executes, and refuses to decrypt

With the pool sized correctly the load succeeds and the game runs its own code:
it installs SEH, creates threads, executes at RVAs `0x9E629C` and `0x5BFD6F6`,
and calls into `0x537099C`. The `[ud-decrypt]` probe added in `c46ce86` then
answers the question it was built for:

```
[ud-decrypt] EC handler declined at 0000007069B7099C: BYTES UNCHANGED
             (eae96be61448897c) -- the protection never decrypted this function
```

Two runs reproduce it byte for byte, so it is deterministic and not a race. The
bytes are the shape already documented above: five scrambled bytes, then a real
prologue from `+5` (`48 89 7c 24 10` `mov [rsp+10h],rdi`, `55` `48 8b ec`, …),
matching the `prolog_size` of 32 that `.pdata` gives for this function. So the
exception is raised exactly where it should be, at the encrypted prefix, and the
protection is reached and declines.

That separates the two causes the probe was designed to distinguish. The
protection is not failing after a successful decrypt; it is deciding not to
decrypt.

### The remaining infidelity: the image is not at its preferred base

```
ml985: preferred base 0x140000000+0x70000 REFUSED status=0xc0000018
[main-exe] NOT_AT_BASE (relocated) — continuing normally
Load module forzahorizon6.exe: 7064800000
```

The executable window that Madeira reserves at `0x140000000` is 128 MB, but this
image's `SizeOfImage` is `0xb3c0000` (180 MB), so it does not fit and the loader
relocates it to `0x7064800000`. Every other platform this title runs on — the
DroidDeck Proton/ARM64EC build included — loads it at `0x140000000`. A
self-decrypting protection that is otherwise content to run relocated is a
weaker assumption than it looks: its decryptor and its integrity values are
derived from the image it was built as, and this build has never been asked to
run anywhere else.

`exe-window-mb` exists for exactly this and is read from the game's own config,
so it needs no rebuild:

```
exe-window-mb = 192      # 0x140000000 + 192MB = 0x14C000000, ends below the 0x180000000 ceiling
```

`pool-low` was dropped at the same time. Region C fragmented: it was carved to
160 MB (224 MB in the previous launch), FEX asked for 128 MB buffers, and the
log records `region C has 0xffc000 of 0xa000000 left, not enough for carve
0x8000000`. Inside an 864 MB pool the image copies take 366 MB, leaving over
490 MB for the tail, so a dedicated low region buys nothing and costs
contiguity. The pool becomes 810 MB with the wider window, still far above the
638 MB that failed.

### Why the auto-widening did not fire — and then did

As checked in, `StikJITHelper.fixedBaseWindowMB` only widens for an image whose
relocations are stripped (`characteristics & 1` or an empty relocation directory).
This exe reports `chars=0x22` with a `0x2b1ac0`-byte `.reloc`, so that measurement
returns nil: `0x22 & 1 == 0` and `relocSize != 0`, and the function computes nothing.

The installed build nevertheless widened to exactly the value that measurement would
have produced — `ceil(0xb3c0000 / 16MB) * 16 = 192` MB — and the game's entry carries
no `exe-window-mb`, `pool`, `pool-split` or `pool-pair` key. So on device the sizing is
arriving from Madeira itself rather than from a hand-edited key, and the guard in this
tree is stricter than what produced the successful run. That discrepancy is recorded
rather than resolved: the window is 192 MB and the image loads at its base either way,
and the per-game key remains the explicit override if the automatic path ever stops
covering this image.

### The next question: is the decryptor in the chain at all

`[ud-decrypt]` proves the protection declined. It cannot say *why*, and the two
possibilities need opposite work:

- the protection's decryptor is not registered as a vectored handler at all —
  a Wine/ARM64EC registration problem, ours to fix;
- it is registered and declines deliberately — a verdict, and the remaining
  difference is the environment, not the handler machinery.

That distinction is invisible in a log by construction. A decryptor must be a
**vectored** handler, because only a vectored handler runs before the frame-based
walk and can resume at the faulting address. But `call_vectored_handlers`'s
per-handler lines are `TRACE` and Madeira captures no trace channels (`rg 'trace:'`
over a full session log returns nothing), so an empty chain prints exactly what a
chain of declining handlers prints.

`[veh-chain]` (`0006`) reports the chain length once per process, names the empty
case explicitly rather than printing `0 handler(s)`, and then reports every
handler's verdict with `CONTINUE_EXECUTION` called out as "decrypted, resuming".
It walks the list under the critical section the caller already holds — taking it
again would deadlock inside exception dispatch — bounded to 32 entries, and
allocates nothing.

If the chain is empty, the next step is Wine's `RtlAddVectoredExceptionHandler`
path on ARM64EC. If it is populated and declining, the handler machinery is
exonerated and the environment is the whole question.

### Relocation is refuted; the fault is a deliberate `#UD` trap

The image now maps at its preferred base, and relocation is refuted as the cause of the
decline. The window that allows it is 192 MB, and the log names the mechanism:

```
[exe-window] widened to [0x140000000,0x14c000000) 192MB for a large fixed-base image (exe-window-mb); the pool is placed above it
ml977: executable window [0x140000000,0x14c000000) is reserved
Load module forzahorizon6.exe (forzahorizon6.exe-7352369b5ed8f54b): 140000000
Invalid instruction in entry block: 14537099C
```

The fault moved from `0x7069B7099C` (pool copy) to `0x14537099C` (the image itself)
and stayed at RVA `0x537099C` — the same RVA in every run at every base, which is what
a deliberate trap looks like.

**The five bytes are invalid in the file, not just in memory.** `EA E9 6B E6 14`
sits at `0x537099C`, and `EA` is `JMP FAR`, invalid in 64-bit mode. `.pdata`
confirms `0x537099C` genuinely is a function start (not a misaligned entry), and
5 bytes later a textbook MSVC prologue begins (`mov [rsp+0x10],rdi; push rbp;
mov rbp,rsp`) followed by an `/GS` cookie load.

That is not one damaged function. Of 414,805 `.pdata` function starts, **4,538
begin with `EA`** and 247 distinct 5-byte prefixes cover all of them — `EAC704BED2`
alone accounts for 2,693. Short, repeated, and structured: the protection
encrypts function prologues and expects its own handler to catch the `#UD`,
decrypt the prologue and resume.

### The handler that should decrypt is not there

`[veh-chain]` answers the question the log could not: at the moment the `#UD`
lands, the exception chain holds **exactly one handler**, and it is not a
decryptor.

```
[veh-chain] ml1251 #1 code=c000001d addr=000000014537099C tid=00e8
[veh-chain] ml1251   #1 handler=00000001453CD858
[veh-chain] ml1251 handler 00000001453CD858 -> 0 (CONTINUE_SEARCH: declined)
[ud-decrypt] EC handler declined at 000000014537099C: BYTES UNCHANGED (eae96be61448897c)
```

Static analysis of that handler (it is a `jmp` thunk to `0x1453D9270`) shows
what it is: it reads `Dr7` and `Dr0`–`Dr3`, decodes the exception code with
`code = 2*(record->code ^ 0xF58AD36680AB1CF9)`, and compares against the two
values that decode to `0x80000003` (`STATUS_BREAKPOINT`) and `0x80000004`
(`STATUS_SINGLE_STEP`). It is a hardware-breakpoint harness. Declining a `#UD`
is correct behaviour for it, so the chain is not malfunctioning — it is simply
missing the handler that matters.

Two things follow, and they need opposite work:

- the decryptor was never registered — a loader or import problem, ours;
- it was registered and removed — a lifetime problem.

`BYTES UNCHANGED` also rules out the other half: the protection never wrote to
`.text` at all. No `VirtualProtect`/`NtProtectVirtualMemory` call in the whole
session touches the image range, so there is no decryption pass that ran and
failed. `[veh-add]` (0007) watches registrations, because a handler added and
taken away again is invisible in the chain at dispatch time.

### The Android reference config, for comparison

The DroidDeck package for the same title documents the environment that does
reach the menu, and its troubleshooting table has no entry for `#UD` or invalid
instructions at all. It relies on `FEX_SMCCHECKS=full`, `FEX_HIDEHYPERVISORBIT=1`,
`FEX_MULTIBLOCK=1` and a set of FH6-specific FEX options. Measured against this
tree:

| Option | Android | This tree |
|---|---|---|
| `FEX_FH6_FASTUD` | `1` | absent |
| `FEX_FH6_UDINPROC` | `0` | absent |
| `FEX_POOL_CLONE` | `1` | absent |
| `FEX_SKIP_SRA_FLUSH` | `0` | absent |
| `FEX_FH6_STATS` | `0` | absent |
| `FEX_SMCCHECKS` | `full` | present |
| `FEX_DYNAMICL1CACHE` | `0` | present |

`FEX_FH6_FASTUD=1` raises `#UD` through the syscall handler instead of the host
signal path, which matters here because this port's host signal path is the part
that has needed the most repair. It does not by itself explain a declined
verdict — the handler ran either way — but it is part of the configuration known
to work, and this tree cannot express it.

### How the game expects to be told about the `#UD`

This is now the crux, and the answer is not "a vectored handler registered by name".

The exe's import table contains **no** vectored-exception API at all, and the string
`AddVectoredExceptionHandler` does not appear anywhere in the 175 MB binary (nor does
`RtlAdd…` or `RemoveVectored…`). The only exception-registration APIs it imports are
`SetUnhandledExceptionFilter` from `KERNEL32.dll` and `UnhandledExceptionFilter` from
`api-ms-win-core-errorhandling-l1-1-0.dll`.

Yet `[veh-chain]` found a handler inside the exe itself (`0x1453CD858`, RVA
`0x53CD858`), so one is registered without a name — resolved by hash, as protections
do. That handler is the `Dr7` harness and it declines, correctly.

Where the walk actually went is visible in `[seh-xlate]`: for the faulting thread it
invoked exactly two handlers, `forzahorizon6.exe+0x5eaa3b8` and then ntdll's terminal
root. `0x5eaa3b8` disassembles to `ff 25 …` — an **import thunk**, i.e. the frame walk
resolved the game's handler to `UnhandledExceptionFilter` and called it, and it
declined. So the game's frame-based and unhandled-filter paths both exist and both
said no; nothing decrypted.

### What is not the cause

Two plausible explanations were tested and rejected, which narrows the search:

- **A fixed 5-byte stub.** `0x537099C` has a textbook MSVC prologue with an `/GS`
  cookie load exactly 5 bytes in, which invited the theory that the trap is a constant
  5-byte prefix the handler skips. Across all 4,538 `EA`-starting functions only
  **one** has a recognisable prologue at `+5` (and at `+1`…`+9` the counts are 0–12 of
  4,538). So it is encryption, not a fixed stub that can be stepped over.
- **A failed DLL load.** The game's process window has exactly two `[dll-missing]`
  entries, `Kerberos.dll` and `MSV1_0.dll`, both authentication-related and irrelevant
  to the protection. The 42 `c0000135` and 16 `c000007b` failures in the session all
  belong to Steam's webhelper and `SDL3.dll`.

### The allocation shape just before death

Between module load and the fault the game issues a storm of failed allocations —
28,416 attempts, sampled into 523 log lines — of exactly one shape:

```
[alloc-fail] ml814 #28416 status=c0000018 hint=0x70512c1000 size=0x1001000 type=0x3000 protect=0x40
                              | STAGE=fixed-map err=3
```

`type=0x3000` is `MEM_COMMIT|MEM_RESERVE`, `protect=0x40` is `PAGE_EXECUTE_READWRITE`,
the size is 16 MB + 4 KB, and `err=3` is Mach's `KERN_INVALID_ADDRESS` at the hinted
address. The hints step by `0x40040000`, so this is the protection probing for a free
16 MB RWX slot. Failing a hinted `VirtualAlloc` whose address is taken is correct
Windows behaviour, so the failures themselves are not a bug — and the probing does
succeed twice (`0x704b2b0000`, then `0x70692d0000`).

The successful one is worth noting, because it is the last thing in the log before the
fault and this port deliberately refuses `PROT_EXEC` on it:

```
[guest-rwx] #1 0x70692d0000+0x100c000 prot=rwx — anonymous guest memory, EXEC is FEX bookkeeping; applying rw- instead
Add SMC interval: 70692D0000 - 706A2DA000
```

That downgrade is architecturally sound here (FEX reads guest bytes and never executes
them at the guest VA), so it is recorded as a correlation to rule out rather than
presented as the cause.

### The emulator was announcing itself to the protection

The encipherment is confirmed structural, not incidental. Of 414,805 `.pdata`
function starts, 4,538 begin with `EA`, but only **247 distinct 5-byte prefixes**
cover all of them and the most common covers **2,693** — and neighbouring functions
carry byte-identical 13-byte prefixes. Per-function encryption cannot produce that;
repeated ciphertext under repeated plaintext is the signature of a **block cipher in
ECB mode**, applied over roughly the first 8–11 bytes of each prologue (the distinct-
prefix count is flat at 8 bytes and jumps by 9× at 12). So the file holds ciphertext,
the protection must decrypt it at run time, and it declined.

That reframes the question. A protection declines for a reason, and FEX was handing it
an unusually loud one. `FEX_HIDEHYPERVISORBIT=1` is in this game's environment and was
doing what it advertises — clearing `CPUID.1[31]`, the "a hypervisor is present" bit —
but the `0x40000000` range was **not** gated on it:

```
CPUID.4000_0000h  eax = 0x40000001, signature "FEXIFEXIEMU"
CPUID.4000_0001h  eax[3:0] = 2   ->  "the host architecture is AArch64"
```

while leaf 1 said no hypervisor existed. No real machine answers both ways, so the
inconsistency was itself the fingerprint — and a stronger one than the bit it was
trying to hide, because emulator detection asks these leaves precisely because they are
trivial to read. An anti-tamper that sees `FEXIFEXIEMU` and `AArch64` reaches an
unambiguous verdict and stops decrypting, which is exactly the observable: ciphertext at
a prologue, unchanged, with no `#UD` handler willing to decrypt it.

`ml1253` gates the whole range on `HideHypervisorBit`, so with the option on both leaves
answer all zeros — the shape a real CPU gives an unimplemented leaf — and with the
option off nothing changes. This makes the emulator stop volunteering that it is an
emulator; it does not weaken, skip or disable anything the game checks. It is the same
class of fix as the hotpatch import thunks: make the ARM64EC runtime behave the way
native x64 Windows does.

## ⛔ RETRACTED (2026-11-15 11:53) — `ml1253` was never validated

**The section below is wrong and is kept only to record the mistake.** It claimed the
11:04 run proved that hiding the hypervisor leaves made the protection decrypt. That
run never executed a single instruction of the game:

```
[jit-pool] L"...\libxess.dll": no JIT-pool copy for executable section .text
00e8:err:process:NtTerminateProcess ... exit_code=0xc0000135     <- STATUS_DLL_NOT_FOUND
```

`libxess.dll` is a static import, so the loader failed and the process exited before its
entry point ran. There was no `#UD` because there was no execution — not because the
protection decrypted. Every `[seh-xlate]` line in that log belongs to `rpcrt4`, `sechost`,
`kernel32` and `kernelbase`, i.e. Wine's own modules from earlier processes; none is the
game. The "99 s to 24 threads at IPC 3.39" is Wine's services and Steam's webhelper.

The measurement that settles it is the protection's own probing, which is present only
when the game runs:

| Run | `libxess.dll` | `[alloc-fail]` | `c000001d` |
|---|---|---|---|
| 11:04:31 | EXHAUSTED — load fails | **1** | 0 |
| 11:17:59 | pool `0x16bc7e000` | **507** | 10 |
| 11:37:38 | pool `0x16776a000` | **507** | 10 |

Absence of a fault in a process that never ran is not evidence of a fix. The `#UD` at
RVA `0x537099C` has been present in **every** run that reached the game's code, before
and after `ml1253`.

## Next blocker: the JIT pool cannot fit `libxess.dll`

The process now dies for an ordinary reason, and not a crash:

```
[jit-pool] EXHAUSTED (image 0x71ea600000+0x4a3b000): want=0x4a40000 bump=0x1b768000/0x33818000
           tail_resv=0x10000000 freelist=0
[pool-capacity] failed_want=0x4a40000 entries=0 free_bytes=0x0 main_virgin=0x7898000 ...
[jit-pool] L"...\libxess.dll": no JIT-pool copy for executable section .text -- the load fails
00e8:err:module:import_dll Loading library libxess.dll (which is needed by ...forzahorizon6.exe) failed
[Wine ntdll/server] process_exit_wrapper(-1073741515)      <- STATUS_DLL_NOT_FOUND
```

`libxess.dll` is a **static** import of the exe, so the load must succeed. It needs
`0x4a40000` (74 MB) **contiguous**. The pool is one 824 MB span that the app splits with
an 8 MB hole (the main thread's stack) at offsets `0x1F000000..0x1F818000`, and the head
has already bumped to `0x1b768000`:

| region | bytes |
|---|---|
| below the hole: `0x1F000000 - 0x1b768000` | 59 MB |
| above the hole up to `pool_limit` (`0x23818000`) | 67 MB |
| **largest contiguous run available** | **67 MB** |
| **requested** | **74 MB** |

So 126 MB is genuinely free and still unusable: the hole splits it into 59 + 67, and
`pool_limit` is `jit_pool_size - ios_jit_tail_reserved`.

### The tail took 256 MB because region C was too small to do its job

The interesting part is *why* the tail reservation reached its full 256 MB cap. Two
128 MB FEX code buffers were carved into the main pool:

```
[jit-pool] tail EC_CODE rx=0x177818000 size=0x8000000 tail_resv=0x8000000  head_used=0x9534000
[jit-pool] tail EC_CODE rx=0x16f818000 size=0x8000000 tail_resv=0x10000000 head_used=0xba44000
```

(`0x177818000` and `0x16f818000` are pool offsets `0x2B818000` and `0x23818000`.) Region C
— which exists precisely so code buffers *don't* come out of the image pool — served only
`0x4000` + 16 MB, and then reported

```
[pool-low] region C has 0x3ffc000 of 0x5000000 left, not enough for carve 0x8000000:
           it goes to the pool tail (freed C carves are still reused first)
```

Region C was 80 MB (`pool-low-margin = 128` left only `218 - 128 = 90` MB of the free run
below the window, rounded down to 80 MB) while `ios_pool_code_cap` permits a **128 MB**
buffer. One buffer could never fit, so both fell through into the pool and permanently
consumed 256 MB of image room.

`pool-low-margin = 48` gives region C 160 MB — one 128 MB buffer plus the 16 MB one, with
58 MB of the run still free. The tail then reserves 128 MB instead of 256, `pool_limit`
rises to `0x2B818000`, and `libxess`'s 74 MB lands above the hole at
`0x1f818000..0x24258000` — 117.75 MB under the limit. (The observed failure was 10.25 MB
short of `0x23818000`, not the 12.5 MB first estimated: the extent is `0x1f818000 +
0x4a40000` = `0x24258000`, and `tests/host/check-fh6-pool-geometry.py` pins every value
here by running the allocator's own helpers.)

A 96 MB big-image slot (`MADEIRA_POOL_BIG_SLOT_MB`) looks like the obvious answer and is
*not* safe here: it widens the effective hole to `0x25818000`, and the second 128 MB tail
carve then moves from `0x23818000` down to `0x17000000` — below a head cursor already at
`0x1b768000`, inside the region the bump is walking through. The bump check tests only
`pool_limit` and the holes, so it would run into a live code buffer. That test asserts this
too, so a future change cannot quietly reintroduce it.

## Conclusion

Three blockers have been retired. The ARM64EC import-slot mis-route is not
present in a current run. The licence gate is real and is now satisfied: with
Valve's client authenticated, the client itself starts the game. And the pool is
no longer a limit, once sized for a Dock session that has already spent 186 MB
on Valve's own image copies.

The live blocker is the protection's decision, and it is now measured rather than
inferred: it is reached, it is asked to decrypt `forzahorizon6.exe+0x537099C`,
and it leaves the bytes untouched. The only structural difference from every
platform this title is known to run on is that the image is loaded 5.4 GB away
from the base it was built for.

Nothing here requires modifying the game, and doing so is excluded: the
protection is meant to run exactly as shipped.

## Next measurement

With the image at its preferred base, `[ud-decrypt]` is the whole verdict:

- `DECRYPTED` — the protection accepted the environment and wrote plaintext; the
  next blocker is whatever executes afterwards.
- `BYTES UNCHANGED` — relocation was not the objection either, and the remaining
  suspects are the ARM64EC session itself (an ARM64EC host running pure-x64 guest
  code is not the Proton arrangement) and the platform rewrites of module
  `.text`.

## 2026-11-15 11:37 — the Android FEX preset changes nothing measurable

This entry first claimed the preset re-broke decryption. **That was wrong, and the
mistake is worth keeping**: it compared the 11:37 run against the 11:04 run, which
(see the retraction above) never executed the game, so it had no `#UD` for reasons that
have nothing to do with any environment variable.

The run that settles it is 11:17, which had **no** `env.FEX_*` line at all and behaves
identically to 11:37:

| Session | `env.FEX_*` | `[alloc-fail]` | `c000001d` |
|---|---|---|---|
| `11:17:59` | none | 507 | 10 |
| `11:37:38` | the full Android preset | 507 | 10 |

Same fault, same address, same count. So the preset is neither a fix nor the cause, and
the environment it sets is not what the protection reads. It has been removed from
`f19a86ea48b779e2.cfg` anyway — not because it hurt, but because it was never shown to
help, and a shorter environment is one less variable. The file records this.

Nothing here weakens what the protection checks, and `FEX_HIDEHYPERVISORBIT=1` remains
FEX's default behaviour on this host. What is now out of the sandbox is the claim that
the hypervisor leaves were ever the reason for the decline: `ml1253` is still a
reasonable change, but it has no measurement behind it.

### Correcting the size of the enciphered set

The record above counts 4,538 functions "beginning with `EA`". `EA` is only one of
the byte values that cannot start an x64 instruction, so that number undercounts
what has to be decrypted. Testing every `.pdata` function start against the full
set of x64-invalid first bytes gives:

```
.pdata functions: 414805
unexecutable entry byte: 22758 (5.5%)
first byte: 0xEA×4538, 0xCE×1625, 0xD6×1623, 0xD5×1599, 0x60×1328, 0x16×1252
pages containing a bad entry: 10017
  pages where EVERY function is bad : 229
  pages where only some are bad     : 9788
```

5.5 % of functions, scattered over 10,017 pages of which only 229 are fully
unreadable. That is per-function encipherment, not whole-page encryption, which is
consistent with the ECB-over-the-prologue reading (and rules out "the section is
encrypted and gets decrypted in one pass", since either pass would have to touch
10,017 pages). It also sets the bar for any future claim that decryption
partially happened: it must show plaintext at some of these 22,758 entries.

### No protector in the import table, and no TLS callback of its own

Two mechanisms that could have decrypted the image before the entry point are
absent, so the decryptor has to live in the exe's own plaintext code and run from
there:

- the import table is 38 DLLs — Microsoft CRT, PlayFab, DirectX, AMD, Bink, XeSS,
  Steam — with no vendor DLL among them;
- the TLS directory has exactly two callbacks, `0x5a658c0` and `0x5a65e98`, and
  both are the CRT's own (`cmp edx,2 / jne`, `mov rax,rsp`), in the same
  `0x5a65xxx` block as the entry `0x5a66394`.

All three references to `SetUnhandledExceptionFilter` are at `0x5a664f3`,
`0x5a668f4` and `0x5a669c8` — after the entry `0x5a66394`, in the CRT's `__scrt`
path — so the filter is installed late in CRT startup rather than by the loader.
Whether that code had run by the time of the fault is not established, and the
frame walk does reach an `UnhandledExceptionFilter` import thunk at `0x5eaa3b8`,
so the filter path was exercised; what the log cannot show is whether a *guest*
filter had been registered by then.

## Known defect, not yet exercised: the x64-stub test is blind to the hotpatch shape

`build/wine-patches/0001` gives every x64 import thunk the hotpatch prologue
(`48 8d a4 24 00 00 00 00` then `ff 25 rel32`). `arm64x_check_call` was taught
that shape (`.Lhotpatch`), and `sync_hotpatched_thunks` exists to keep the pool
copy of those thunks in step with the file. Two functions that also parse these
stubs were not taught it, and the mismatch is the described shape of a mis-routed
EC import slot:

- `arm64ec_iat_slot_is_x64_export` (`wine/dlls/ntdll/arm64ec_x64_export_iat.c`)
  recognises a stub only when `image[rva] == 0xff && image[rva+1] == 0x25`. With
  the hotpatch prologue the export's first byte is `0x48`, so the test misses it
  and returns "not an x64 export stub".
- `arm64ec_redirect_ptr` decodes `ff 25` at offset 0 and the 14-byte fast-forward
  at offset 0, then falls through to `xlate_ios_jit(ptr)` — which for a stub that
  begins with the prologue returns the **pool alias** of x64 bytes.

Together: a slot whose target is an x64 export stub keeps getting redirected to a
JIT-pool address holding emulated x64 code, which is exactly what an ARM64EC
caller must never be handed. The run so far does not exercise it — the 11:37
session logs `[x64-iat]` **zero** times (no slot was ever classified as an x64
export stub), so there is no measurement to fix against yet.

The 0x90000000 / `ucrtbase.dll+0x90f1c` fault reported against this tree is the
signature this predicts (`adrp x8; ldr x16,[x8,#0x898]; blr x16` where the slot
holds a pool address). What is missing is a run that reaches it: the current
blocker is the `#UD`, and the session that clears the `#UD` is the one to read
`[x64-iat]` and `[iat-sync]` from. Fixing this without that log would be guessing
between widening the predicate (keep the stub, ml943's intent) and decoding the
prologue in `arm64ec_redirect_ptr` (follow through to the real target) — the two
differ in what the guest executes, and the second changes a hot path that the CEF
work already found booby-trapped.

## 2026-11-15 11:53 — the decryptor is never registered, and never writes

With the pool fixed, the 11:17 and 11:37 runs both reach the game's own code and both
die at the same `#UD`. Three measurements now describe that state precisely, and
together they rule out "the protection ran and declined":

1. `[veh-add]` — the registration log added for exactly this question — prints **one**
   line in each session, and it is the anti-debug harness that `[veh-chain]` sees at
   dispatch time:

   ```
   [veh-add] ml1252 #1 func=62F86DCE80000000 module=0000000000000000 ? order=first
   ```

   One registration, in a session that passes through the protection's allocation
   probing. A decryptor that was registered and removed would leave a second line,
   because the probe sits in `add_vectored_handler`, not in the chain. So the
   protection never registers an in-process exception handler beyond the `Dr0`-`Dr7`
   harness.

2. `BYTES UNCHANGED` and no `[Add SMC interval]` anywhere in the exe's
   `0x140000000+0xb3c0000` — the protection never writes a code page. So no decryption
   pass ran and failed; none was ever attempted.

3. The last thing before the fault is the protection probing for a staging area: 506
   requests of `size=0x1001000` (16 MB + 4 KB), `type=0x3000`
   (`MEM_COMMIT|MEM_RESERVE`), `protect=0x40` (`PAGE_EXECUTE_READWRITE`), at hints that
   step by `0x10001000` starting at `0x14c3c3000` — the page just above Madeira's
   192 MB executable window. 505 of 506 fail with `STAGE=fixed-map err=3`.

   That first hint is where a native x64 process would succeed immediately. Here the
   pool's own reserved runs sit exactly there (the doc's `0x148000000+598MB` and
   `0x16ddc0000+290MB`), so the protection walks through ~8 GB of Madeira's
   reservations before it finds anything, and gets two blocks to work with.

The consistent reading is that the protection's own loader stage does not reach the
point of installing its exception handler in this process, and the enciphered
prologues are simply never decrypted. Nothing observed supports "it checked and said
no": there is no registration to remove, no write to revert, and no verdict to read.

### What the next build has to answer

Both remaining questions are invisible in the current logs, so they need instrumentation
rather than another inference:

- **Was the staging area usable?** The 16 MB RWX blocks that *did* succeed are the ones
  the decryptor would live in. Whether the protection then saw them as executable is a
  `VirtualQuery`-visible property, and this port currently answers `rw-` for them (the
  `[guest-rwx]` line says so). Reporting the protection the guest *asked for* while the
  host mapping stays non-exec would close that difference without changing what executes.
- **Do the registrations include a removal?** `[veh-add]` logs the encoded pointer, so
  its `func=` value cannot be attributed to a module. Logging the decoded value and the
  removal path turns "one registration" into "this function, from this module, added and
  not removed".

## 2026-11-15 12:01 — the one handler is the anti-debug harness, and it declines by design

A clean rerun (12:01:54, same 28 build, no `env.FEX_*`) reproduced the state exactly:
`c000001d` = 10, `[alloc-fail]` = 507, fault at `0x14537099C`. That makes the counts in
this document a measurement rather than a one-off, and it let the chain entry be
identified without a rebuild.

The single handler `[veh-chain]` reports, `0x1453CD858`, is `forzahorizon6.exe+0x53CD858`,
a 5-byte jump to the real body at `+0x53D9270`. Disassembled, that body:

- reads the `ContextRecord` pointer and does `cmp byte ptr [rax + 0x70], sil` — offset
  `0x70` is `AMD64_Dr7` in the ARM64EC `CONTEXT`, i.e. the debug-register check;
- loads a lazily-initialised pointer at `+0xab88560`, calls it, stores its return into a
  flag byte, and branches on that flag before anything else;
- xors the exception code with the immediate `0xf58ad36680ab1cf9` before testint it, so
  `c000001d` is not compared in the clear.

So the earlier reading is right and now has a mechanism: this handler is the protection's
anti-debug and switch harness. It is reached and returns `CONTINUE_SEARCH` because it was
never meant to decrypt anything — the decryptor is a *different* component that never
appears in the chain (`[veh-add]` = 1, `[veh-remove]` = 0).

### The staging block is not the problem

Compared with the earlier reading of the 506 failures, the interesting part is the one
that **succeeds**, and it succeeds immediately before the handler is registered:

```
[alloc-fail] ml814 #28416 ... hint=0x70512c1000 size=0x1001000 type=0x3000 protect=0x40
[guest-rwx] #1 0x706d2d0000+0x1010000 prot=rwx — anonymous guest memory, EXEC is FEX bookkeeping; applying rw- instead
D EC Add SMC interval: 706D2D0000 - 706E2DE000
[veh-add] ml1252 #1 func=...  order=first
E EC Invalid instruction in entry block: 14537099C
```

A 16 MB RWX block is granted and announced to FEX as an SMC interval, the handler is
installed, and only then is the enciphered entry reached. So the protection's loader does
get a staging area here; what it does not do is decrypt.

### The debugger is not the reason it declines

Madeira's Mach debugger detaches at `12:01:45.416`, long before the fault, so the `Dr7`
check cannot be reading a Madeira-induced value. That refutes the one "we broke it"
hypothesis this shape supported, and it means the declining decision is made on data the
protection reads about the process, not on the debug registers.

### What the next build measures

Two things are now cheap and decisive, and both are in the build that is compiling
(`ml1254`/`ml1255`):

- `[veh-add]`/`[veh-add] REMOVED` now report the **decoded** pointer and its module. The
  old line passed `RtlEncodePointer( func )`, so every registration printed
  `module=...0 ?` — the one field that would name the harness's own module was always
  unreadable.
- `[uef]` reports every `SetUnhandledExceptionFilter` call (filter, its module, its
  caller), and `UnhandledExceptionFilter`'s verdict: `BeingDebugged`, `top_filter`, and
  what the filter returned. The unhandled filter is the other chain a decryptor could
  register on, and nothing has ever looked at it.

## 2026-11-15 14:34 — the handler is the game's, and Dr7 is the next lever

Build 28 with the decoded `[veh-add]` (ml1254 ntdll in the bundle, stock kernelbase
after a WCP overlay of ARM64EC kernelbase onto system32 killed wineboot in 0.8s
with `c000007b`).

```
[veh-add] ml1254 #1 func=00000001453CD858 module=0000000140000000 L"forzahorizon6.exe" order=first
[veh-chain] handler 00000001453CD858 -> 0 (CONTINUE_SEARCH)
[ud-decrypt] BYTES UNCHANGED (eae96be61448897c)
```

That is the body at RVA `0x53D9270`: it matches `STATUS_SINGLE_STEP` /
`STATUS_BREAKPOINT` (the xor constants decode to `0x80000004` / `0x80000003`),
copies `Dr0`-`Dr3` out of the exception CONTEXT, and for a `#UD` only continues
if `Dr7` is set. Wine's ARM64EC path memsets the x64 CONTEXT and drops
`CONTEXT_AMD64_DEBUG_REGISTERS`, so `Dr7` is 0 and the handler declines.

ml1256 stores `Dr0`-`Dr7` in the per-thread cpu-area blob and writes them back
after every ARM→x64 conversion (Set/GetContext, NtContinue, exception
dispatch). Pushed as ntdll in the bundle only.

## 2026-11-15 14:38 — Dr7 was never armed; the decline is a Wine export fingerprint

ml1256 was live. 25 `[x64-dr] SET` lines, every one all-zero: those were
`NtContinue` of a context we ourselves had tagged `CONTEXT_AMD64_DEBUG_REGISTERS`
after filling zeros. The `#UD` at `0x14537099C` still had `dr7=0 valid=1`. The
VEH declined, `BYTES UNCHANGED`. Staging still succeeded (`[guest-rwx]
0x70702e0000+0x1004000`, SMC interval set). No other-thread SET.

So missing `Dr7` is not why this `#UD` is declined. The same handler body at
`0x1453D9270` is more than a debug-register harness:

1. Exception-code xor `0xf58ad36680ab1cf9` then `*2` matches
   `STATUS_SINGLE_STEP` (`0xeb15a6cc015639fa`), `STATUS_BREAKPOINT`
   (`0xeb15a6cc015639f4`), `STATUS_PRIVILEGED_INSTRUCTION`
   (`0xeb15a6cc815638de`, RIP word `0x6cf3`), and `#UD`
   (`0xeb15a6cc815639c8`).
2. For `#UD` it first looks for `UD2` (`0F 0B`) at RIP and skips two bytes.
   Encrypted entries begin with `EA`, so that path is not taken.
3. The `EA` path needs a decrypt-map pointer. If that global is null, it
   returns `CONTINUE_SEARCH`. That is the 14:38 verdict.
4. First-time init calls `0x1453E2A50`, which FNV-1a's every loaded module's
   export names (offset `0x811c9dc5`, prime `0x1000193`, ASCII folded) looking
   for `0xb2dc38a8e4baecd`. That value is exactly `wine_get_unix_file_name` in
   kernel32. Windows does not export it. Finding it sets the flag that skips
   the Windows-only gadget/map setup (`jne 0x1453cb01b`).

Dr7 only feeds the `#UD` path when that flag is 0. On Wine it is 1, so Dr7 is
ignored. Hiding the named export (same-length rewrite to
`xine_get_unix_file_name` in kernel32 and in shell32's import of it, via
`tools/wcp/hide-wine-exports.py`) makes the PEB walk see what Windows has.
That is not decrypting their functions; it is not advertising a non-Windows
API. `[uef]` kernelbase is on sysx64 for the same launch, so the unhandled
filter chain is logged if the flag change is not enough.

## 2026-11-15 14:59 — `#UD` gone; raw `syscall` hits a null ntdll dispatch slot

Hiding `wine_get_unix_file_name` worked. No `c000001d`, no `[ud-decrypt]`.
The game installed its CRT unhandled filter
(`forzahorizon6.exe+0x5A669D0`) and then issued a real Windows `syscall`
(`0F 05` at `0x14551012A`, Wine number `0x50` = `NtProtectVirtualMemory`).
FEX raises `STATUS_EMULATION_SYSCALL`; Wine's `dispatch_syscall` is the
honest path.

The process then AVs at `arm64x_check_call` (`ntdll+0x572d4`,
`ldr x16,[x11]`) with `x11=0`. `[nullfp-probe]` names the load:
`ntdll+0x61ca8` reads CHPE `dispatch_call` at rva `0xd2ea0`, and both the
PE view and the child's pool copy are 0. `arm64ec_process_init_dispatchers`
logged `SKIP ntdll re-patch` — that skip assumed ntdll's slots were filled
elsewhere. They are not, on a child pseudo-process's private ntdll copy.

ml1258 fills ntdll's CHPE slots the same way as every other ARM64EC module,
but without `NtProtect` of ntdll `.data` (that protect is what the skip was
avoiding: iOS IAT-sync rewriting a live ntdll pointer). Look for
`ntdll re-patch (no NtProtect)` and `ntdll hybrid dispatch_call rva=... pe=`
non-NULL, then `[ec-syscall]`.

## 2026-11-15 15:49 — CHPE fill worked; FEX then clobbers ntdll .data

ml1258 loaded. Child ntdll logged `ntdll re-patch (no NtProtect)` and
`dispatch_call rva=d0b90 pe=00000001630FB2C4` (non-NULL). Twelve raw
syscalls ran, including `nr=50` (`NtProtectVirtualMemory`) at
`0x14551012C` — the instruction that killed 14:59.

Then the game `VirtualProtect`'d ntdll `.data` itself
(`0x71F3372000+0x2000`, `PAGE_EXECUTE_READWRITE`). Wine forwarded that
to FEX as "this page is now x64 code". FEX copied the PE view (on-disk
zeros) over the pool copy ARM64 ntdll actually reads, wiping
`pBeginSimulation` at rva `0xd2ea0`. The next `dispatch_emulation` did
`ldr x11,[ntdll+0xd2ea0]; blr check_call` with `x11=0`.

`0xd2ea0` is not the CHPE `dispatch_call` slot (`0xd0b90`); it is a
compiler-generated load of `pBeginSimulation` inside inlined
`dispatch_emulation`. The 14:59 probe named the same rva because that
run never got far enough for the CHPE fill to matter, and crashed on
the first syscall's return path through the already-zero slot.

ml1259 still performs the guest `NtProtect` (Denuvo is allowed to change
ntdll's protection) but does not tell FEX that a PE **data** section is
now executable. Look for `[exec-data] SUPPRESSED` on that ntdll `.data`
protect, then more `[ec-syscall]` after it.

## 2026-11-15 15:54 — FEX notify skip fired; unix protect still zeros the page

`[exec-data] SUPPRESSED via=cur-pre` on `ntdll.dll` rva `d2000` prot=40,
then `[exec-req]` succeeded, then the same `x11=0` crash at
`pBeginSimulation` (`rva 0xd2ea0` still 0 in PE and pool). Twelve
syscalls had already used that pointer, so the live pool page was good
until `syscall_NtProtectVirtualMemory` itself. ml1260 snapshots the live
ARM64 page around `pBeginSimulation` and writes it back after the
protect. Look for `[exec-data] save ... pBeginSimulation=` non-NULL and
`restore pBeginSimulation=` the same value.

## 2026-11-15 16:00 — preserve memcpy used a 32-bit page mask

ml1260 loaded (`SUPPRESSED via=save`) then AV READ of `0x63176000` in
ntdll `memcpy` (`ntdll+0x65448`), called from
`syscall_protect_preserving_ntdll_data`. Guest RIP was still the
NtProtect hp_target; we never reached unix protect or the save log.
`0x63176000` is the live pool page `0x163176000` with the top 32 bits
cleared: `~0xfffUL` is 32-bit on LLP64. ml1261 uses `~(ULONG_PTR)0xfff`.
Look for `[exec-data] save n=8192 live=0000000163176000 pBeginSimulation=`
non-NULL, then more `[ec-syscall]`.

## 2026-11-15 16:08 — this is Denuvo's protect, not a failed check

ml1261 save/restore logged `pBeginSimulation=0000000163595600` then the next
`dispatch_emulation` loaded 0 from the same slot. The guest
`VirtualProtect(ntdll .data, PAGE_EXECUTE_READWRITE)` is Denuvo making that
page runnable, the same thing DroidDeck runs under `FEX_SMCCHECKS=full`. We
do not skip it and we do not hide it from FEX.

DroidDeck has one mapping and `mprotect`s in place, so live ARM64 ntdll
statics survive. iOS IAT-sync copies the PE file (zeros) over the pool copy
those statics live in. ml1262 writes the FEX hooks back through the existing
8-byte `unix_ios_sync_pe_write` path (the loader's CHPE slot path) after the
protect, and forwards the exec notify so FEX can SMC-watch the page. A unix
skip of that PE→pool memcpy sits in `virtual_ios.c` for the next IPA; the
guest protect still applies either way.

## 2026-11-15 16:16 — JIT pool swallowed 0x140000000; Wine never started

After a full Madeira quit for ml1262, the 896MB pool did not fit. Census:

`0x12547c000+552MB` (swallows `0x140000000`), `0x14d9b8000+514MB`,
`0x16e378000+284MB`. Occupants at `0x147d00000` and `0x148000000+4MB`
left `windowHeld=false`, so `pool-pair` was skipped. Shrink used the
overlapping 552MB hole (544MB at `0x12547c000`, BAD POOL), then the
guest 64G window, then "The JIT memory landed at an address Madeira
cannot use."

ml1263 pairs above `0x140000000` even when the window is not held
(514+284MB), shrinks from the largest non-overlapping hole, and plugs
holes that swallow the executable window so first-fit cannot land there.

## 2026-11-15 16:27 — pool + ntdll `.data` held; `#UD` with empty VEH

b29 placed an 800MB pair at `0x14c000000+544MB` / `0x16f500000+256MB`,
`windowHeld=true`. FH6 loaded at `0x140000000`. Child CHPE
`dispatch_call rva=d0b90 pe=00000001630FB2C4`. Twelve raw syscalls
including `nr=50`. Guest `VirtualProtect` of ntdll `.data` RWX:
`[ntdll-data-sync] SKIP PE→pool copy` and
`restore pBeginSimulation=0000000163595600` both sides.

Then `#UD` at `forzahorizon6.exe+0x537099c` (`ea e9 6b e6…`, the
encrypted prologue). `[veh-chain] EMPTY (0 handler(s))` — the game
never registered a decrypt VEH. b29's IPA restored stock kernel32
(`wine_get_unix_file_name` visible). Hide it again in the farm copies
and the WCP overlay; look for a non-empty VEH on the next `#UD`.

## 2026-11-15 16:35 — kernel32 unix hide live; still 0 VEH

WCP overlay `ml1264-hide-wine-exports` was on device (`wine=0 xine=2`
in mapped kernel32). Pool, CHPE, ntdll `.data` skip, and `nr=50` all
held. Zero `[veh-add]` lines: `RtlAddVectoredExceptionHandler` was
never called. The documented hash is still
`wine_get_unix_file_name`; kernel32 was clean. Remaining Wine-only
names on the same PEB walk: ntdll `wine_get_version` /
`wine_get_build_id` / `wine_get_host_version`, kernel32
`wine_get_dos_file_name`, and matching import strings in dxgi/d3d12.

ml1265 rewrites every same-length pair to `xine_*` (not `wine_server_*`),
ships unstripped ntdll with a mapped-image `[wine-export]` count of
those needles, and overlays kernel32/shell32/dxgi/d3d12/user32/dbghelp
so import names match the hidden exports. GameConfigs `env.FEX_*`
stays reverted. Look for `[wine-export]` unix=0 on kernel32/ntdll and
a non-empty `[veh-add]` before the next `#UD`.

## 2026-11-15 16:51 — unix gone from kernel32; still Wine staging, still 0 VEH

ml1265 ntdll probe: only `xtajit64.dll` still had `wine_get_version`
(FEX's `GetProcAddress` needle). kernel32/ntdll did not log, so the
unix string was gone from those mapped images. The game still took the
Wine path: 28k failed 16MB maps, then `[guest-rwx] 0x70722e0000+0x1004000`
and an SMC interval — the same staging 14:38 used before it registered
the Dr7 VEH. This launch jumped from staging to the encrypted `#UD` at
`0x14537099C` with **no** `[veh-add]`. CRT UEF at `+0x5A669D0` did
install. `nr=50` and ntdll `.data` skip/restore held.

Hiding `wine_get_version` was a miss: FEX sets `IsWine` from
`GetProcAddress(ntdll, "wine_get_version")`. ml1266 restores that export,
keeps only unix/dos hidden, and FNV-1a's every PEB module's **export
directory** for `0xb2dc38a8e4baecd` at iat-sync, ntdll `.data` exec, and
empty VEH so the remaining hit names the DLL. `[veh-add] enter` logs even
if the heap insert never happens.

## 2026-11-15 17:00 — unix-hits=0; FEX xrems ntdll `.data` after the honest protect

Census at iat-sync (6 mods), ntdll `.data` exec (85), and empty VEH (85):
**unix-hits=0**. Zero `[veh-add] enter`. This is the Windows path: no
Dr7 VEH, decrypt gadgets on ntdll `.data`. Guest
`VirtualProtect(.data, PAGE_EXECUTE_READWRITE)` returned success, FEX
`Add SMC interval: 71F3372000-71F3374000`, then hook restore
`unix_ios_sync_pe_write` mprotect'd the page without EXEC and FEX
`[iOS-xrem] via=protect` dropped the interval. Then the 16MB staging
alloc and `#UD` at the still-encrypted `EA` prologue.

ml1267 skips the post-notify restore (hooks already restored post-unix)
so the SMC interval Denuvo armed stays. Look for Add SMC on ntdll `.data`
**without** a following `[iOS-xrem]` of the same range, then either a
decrypt VEH or no `#UD`.

## 2026-11-15 17:05 — pair 560 MB, C 16 KB short; libxess never loads

ml1267 did not run. The child died `NtTerminateProcess exit_code=0xc0000135`
while importing `libxess.dll` / `MSVCP140.dll`. No ntdll `.data` protect, no
census-after-protect, no `#UD`.

Holes with the window held: `0x12bf64000+320MB 0x14c000000+253MB
0x1619a8000+148MB 0x16b600000+330MB`. Pair `A=0x14c000000+240MB
B=0x16b600000+320MB` = 560 MB (16 MB grain dropped 13+10 MB). The 148 MB run
between them was held PROT_NONE (179 MB of the 262 MB gap). RX span
`[0x14c000000,0x17f600000)` 822 MB, hole offsets `[0xf000000,0x1f600000)`.

Region C was 272 MB (`0x12f000000`, margin 48 on the 320 MB run below the
window). Sequence: 4 KB + 16 MB + 128 MB from C, then the 16 MB freed, then

```
[pool-low] region C has 0x7ffc000 of 0x11000000 left, not enough for carve
           0x8000000: it goes to the pool tail
[jit-pool] tail EC_CODE rx=0x177600000 size=0x8000000 tail_resv=0x8000000
```

Image room = A 240 + (B 320 − tail 128) = 432 MB. 17:00 reached libxess at
`used=0x248fe000` (580 MB) of an 816 MB pair. 17:05:

```
[jit-pool] EXHAUSTED (image …libxess.dll): want=0x4a40000
           bump=0x2b5c4000/0x33600000 tail_resv=0x8000000
[pool-capacity] … main_virgin=0x3c000 c_virgin=0x7ff8000 c_image_virgin=0x7bf8000
```

`c_image_virgin` is ~124 MB, but `MADEIRA_POOL_LOW_IMAGES` caps overflow at
16 MB, so the 74 MB copy cannot go to C. `env.FEX_*` stays reverted.

GameConfigs (no IPA): `pool-mid=1` takes the 148 MB run; `pool-page-fit=1`
keeps the 13+10 MB the grain dropped; `pool-low-margin=32` leaves C 288 MB so
the second 128 MB carve stays in C (`0x8ffc000 > 0x8000000`). Image room
becomes 240+148+320 = 708 MB with tail_resv=0. Look for `[pool-split] pool-mid`
and libxess `used=` without EXHAUSTED, then the ml1267 SMC keep.

## 2026-11-15 17:10 — libxess fits; restore loop never ends

Cfg applied (`pool-mid=1 pool-page-fit=1 pool-low-margin=32`). Pair
`A=0x14c000000+562MB B=0x16fa0c000+261MB` = 824 MB, 7 MB hole, C 334 MB,
`tail_resv=0`. `libxess.dll` loaded at `used=0x2070a000/0x34000000`. Child
CHPE, `nr=50`, ntdll `.data` EXEC skip all held. unix-hits=0.

Then `00e8` stuck in `syscall_protect_preserving_ntdll_data` at
`ntdll.dll+0x5e744` (`str x10,[x27]; cbz x8, loop`). ml1267 inlined
`ios_restore_fex_hooks` and clang dropped the 21-iteration bound, so the
RX-pool stores ran off the end of ntdll `.data` (fault-class 7.3M hits
walking `0x163198000`+, `wine-x18-exc` hot). No `restore via=post-unix`, no
Add SMC, no `#UD`. 17:00's non-inlined restore completed in one step.

ml1268: `DECLSPEC_NOINLINE` plus a local `n = 21` so the loop cannot run
away. Unstripped ntdll overlay. Look for `restore via=post-unix … n=21`,
Add SMC on `71F3372000-71F3374000` without `[iOS-xrem] via=protect`, then
either a decrypt VEH or no `#UD`.

## 2026-11-15 17:20 — restore bounded; SMC still xrem'd; empty VEH `#UD`

ml1268 held: `restore via=post-unix … n=21`, unix-hits=0, libxess loaded,
`[ntdll-data-sync] SKIP`, `skip post-notify restore`. Then in order:

```
[exec-req] #2 addr=71F3372000 size=2000 new_prot=40 -> status=00000000
Add SMC interval: 71F3372000 - 71F3374000
skip post-notify restore (keeps FEX SMC)
[iOS-xrem] via=protect … 0x71f3372000-0x71f3374000
```

ml1267's skipped second restore was not the xrem. The 16 MB staging scan
then succeeded (`[jit-pool] anon RWX 0x706f2d0000`, Add SMC
`706F2D0000-70702E0000`), `[veh-chain] EMPTY`, `#UD` at
`forzahorizon6.exe+0x537099c` (`ea e9 6b e6…`), `exit_code=0xc000001d`.

ml1269 (FEX): a non-exec protect notify of a small range that is already
an RWX/SMC interval does not drop that interval. Host mprotect without
EXEC is the dual-map, not the guest dropping execute. Look for
`[iOS-xrem] SUPPRESSED SMC keep` on `71F3372000-71F3374000`, build-id
`rev=ml1269`, then either gadgets on ntdll `.data` or a decrypt VEH
before the next `#UD`.

## 2026-11-15 17:34 — SMC keep held; gadgets still never decoded

ml1269 loaded (`rev=ml1269 compiled Nov 15 2026 17:26:45`). Restore `n=21`,
unix-hits=0, libxess loaded. In order:

```
[exec-req] #2 addr=71F3372000 size=2000 new_prot=40 -> status=00000000
Add SMC interval: 71F3372000 - 71F3374000
skip post-notify restore
[iOS-xrem] SUPPRESSED SMC keep 0x71f3372000-0x71f3374000 notify_prot=0x4
(~28k 16MB alloc-fails)
[guest-rwx] #1 0x70712e0000+0x1004000
Add SMC interval: 70712E0000 - 70722E2000
Invalid instruction in entry block: 14537099C  bytes=ea e9 6b e6…
[veh-chain] EMPTY
NtTerminateProcess exit_code=0xc000001d
```

SMC keep did what it advertised. No `[veh-add]`. No compile of
`0x71F3372xxx`. Terminate GPRs still hold the 14:38 xor constant
(`f58ad36680ab1cf9`) and the `EA` byte: the Windows-path handler body
ran as SEH, the decrypt-map pointer was null, CONTINUE_SEARCH.

iOS never grants W+X on a file-backed PE page (unix ml999). The guest
`VirtualProtect(ntdll .data, PAGE_EXECUTE_READWRITE)` is therefore host
RX; x64 stores Mach-emulate into the pool copy; FEX compiled the PE VA
and decoded the still-RX file bytes. DroidDeck has one mapping — the
stored bytes are the fetched bytes. ml1270 (FEX): when a PE VA is a
guest RWX/SMC interval and has a pool alias, decode and SMC-validate
from the pool copy. ntdll dumps PE vs pool 16 bytes and
`NtQueryVirtualMemory` at ntdll-data-exec and empty-veh.

Look for `rev=ml1270`, `[ios-smc-fetch]` of `71F3372…` with pool bytes
that are not the PE file view, then either a decrypt VEH or no `#UD` at
the still-encrypted `EA` prologue. `[iOS-prot] protect … prot=0x4` names
who restated the page as PAGE_READWRITE after the honest RWX. Do not
re-add GameConfigs `env.FEX_*`. Do not strip ntdll. Do not hide
`wine_get_version`.

## 2026-11-15 17:51 — ml1270 loaded; Query reports 0x80; gadgets never compiled

ml1270 loaded (`rev=ml1270 compiled Nov 15 2026 17:43:11`). Restore `n=21`,
unix-hits=0, SMC keep held, JIT pair 831 MB / peak 543 MB. In order:

```
[exec-req] #2 addr=71F3372000 size=2000 new_prot=40 -> status=00000000
Add SMC interval: 71F3372000 - 71F3374000
query via=ntdll-data-exec Protect=80 AllocProtect=80  (PAGE_EXECUTE_WRITECOPY)
bytes pe= pool= 16×00 at +0
[iOS-xrem] SUPPRESSED SMC keep … notify_prot=0x4
(~28k 16MB alloc-fails)
[guest-rwx] #1 0x70712e0000+0x1004000
Invalid instruction … 14537099C  bytes=ea e9 6b e6…
[veh-chain] EMPTY
census via=empty-veh   (no exec-data dump — ios_fex_hooks_pe was NULL)
NtTerminateProcess exit_code=0xc000001d
```

Zero `[ios-smc-fetch]`: guest RIP never entered `0x71F3372xxx`, so the
pool-fetch alias never engaged. Dual-map fetch remains correct for when
they do JMP; it was not this launch's blocker.

Wine `get_vprot_flags(PAGE_EXECUTE_READWRITE, image)` stores
`VPROT_EXEC|READ|WRITECOPY`, so `NtQueryVirtualMemory` reports `0x80`
even after a successful guest `VirtualProtect(..., 0x40)`. Windows after
that protect reports `PAGE_EXECUTE_READWRITE` (`0x40`). The empty-veh dump
pointer lives in the same 8KB (`ios_fex_hooks_pe` rva `0xd3f00`) Denuvo
writes, so the post-write dump did not run.

ml1271 (PE ntdll): `NtQueryVirtualMemory` remaps that honestly
exec-protected ntdll `.data` page from `0x80`/`0x08` to `0x40`, matching
Windows. Dump pointers live next to `ios_fex_arena_*` (first `.data`
page, outside the 8KB). Look for `query-win32 … Protect=80->40`, empty-veh
bytes at `+0` / `+ea0` that are not 16×00, then `[ios-smc-fetch]` of
`71F3372…` or a decrypt VEH before the next `#UD`. Do not re-add
GameConfigs `env.FEX_*`. Do not strip ntdll. Do not hide
`wine_get_version`.

## 2026-11-15 17:59 — ml1271 ntdll loaded; libxess EXHAUSTED before Denuvo

ml1271 ntdll was on the session bundle (`query-win32` strings present).
FEX still `rev=ml1270`. Child died in `loader_init` importing
`forzahorizon6.exe`, `exit_code=0xc0000135`, before any ntdll `.data`
protect. Cause:

```
[game-cfg] … pool-low-margin=32 pool-mid=1 pool-page-fit=1
[pool-low] region C 0x1399b0000+102MB (runs 120MB + 102MB)
[jit-pool] tail EC_CODE … tail_resv=0x8000000
[jit-pool] tail EC_CODE … tail_resv=0x10000000
[jit-pool] EXHAUSTED … want=0x4a40000 bump=0x1bcc8000/0x34000000 tail_resv=0x10000000
Loading library libxess.dll … failed (error c0000017)
```

Pair A=502 MB + B=321 MB (824 MB), 7 MB stack hole. C 102 MB cannot hold a
128 MB FEX carve, so both 128 MB buffers took the pool tail. Remaining
contiguous: 58 MB in A to the hole, 65 MB in B after the tail. libxess
wants 74 MB. 17:10 had C 334 MB and tail_resv=0.

GameConfigs (not `env.FEX_*`): `MADEIRA_POOL_BIG_SLOT_MB=80` and
`MADEIRA_POOL_BIG_SLOT_BELOW=1` reserve 80 MB immediately below the hole
for one ≥64 MB image. An upper slot is unsafe (widens the hole so the
second tail carve walks into the bump). Look for `[pool-big] … below the
hole`, libxess `used=` without EXHAUSTED, then ml1271 `query-win32` /
empty-veh bytes / `[ios-smc-fetch]`. Do not re-add `env.FEX_*`. Do not
strip ntdll. Do not hide `wine_get_version`.

## 2026-11-15 18:05 — libxess loaded; Query 0x40; gadgets still never stored

Big-slot cfg applied (`[pool-big] slot [0x1a8e4000,0x1f8e4000) (80 MB) below
the hole`). `libxess.dll` placed in the slot and loaded. FEX still
`rev=ml1270`. ml1271 wrap live. Restore `n=21`, unix-hits=0, SMC keep held.
In order:

```
[exec-req] #2 addr=71F3372000 size=2000 new_prot=40 -> status=00000000
query via=ntdll-data-exec unixProtect=80 guestProtect=40  (80->40)
bytes +0 16×00 PE and pool; +eb0 live FEX hooks both views
Add SMC 71F3372000-71F3374000
[iOS-xrem] SUPPRESSED SMC keep … notify_prot=0x4
(~28k 16MB alloc-fails)
[jit-pool] anon RWX 0x706f2d0000 size=0x1010000
Add SMC 706F2D0000-70702E0000
(emulated stores into staging, 395k hits at 0x706f2d0000)
Invalid instruction … 14537099C  bytes=ea e9 6b e6…
[veh-chain] EMPTY
query via=empty-veh unixProtect=8 Region=1e000  (8->40)
bytes +0 still 16×00 PE and pool; +eb0 hooks intact
NtTerminateProcess exit_code=0xc000001d
```

Lower 80 MB slot did what it advertised. Query wrap reported 0x40 at
ntdll-data-exec; Denuvo never Query'd through the wrap (only two
`query-win32` lines, both from our dump). Empty-veh dump ran (sticky
survived). Zero `[ios-smc-fetch]`: RIP never entered `0x71F3372xxx`.
No `[guest-rwx]` this launch; staging still mapped.

The Windows-path block at `0x1453caf8e` is: find `48 8B` at a scanned
ntdll pointer, `VirtualProtect(page, 0x2000, 0x40)` (BOOL via `setns` on
NTSTATUS, so our success is theirs), then `mov qword ptr [rax], gadget`.
That 8-byte store is the decrypt-map pointer, not executable thunks at
`+0`. Four dump offsets of zeros did not prove the qword was never
written — and unix IAT-sync on the WRITECOPY restore (skip is EXEC-only)
would copy PE zeros over the pool copy of it. Mach STR emulation uses
`ios_jit_anon_alias_lookup`, not the PE→pool image table, so a store
into file-backed RX ntdll `.data` has no RW alias.

ml1272: ntdll skips that 8KB WRITECOPY restore (keep guest EXEC; census
the 8KB for PE/pool/split qwords); Query remaps only `0x80` not `0x08`.
FEX `rev=ml1272` completes SMC stores to the pool RW alias and
`NtWrite`s the PE view (`[ios-smc-store]`). Look for `keep-exec skip
restore`, census `split=` or extra `pe_nz` beyond the FEX hooks, then
`[ios-smc-store]` of `71F3372…` or a decrypt VEH before the next `#UD`.
Do not re-add `env.FEX_*`. Do not strip ntdll. Do not hide
`wine_get_version`. Do not use an upper big-slot.

## 2026-11-15 18:52 — ml1272; decrypt pointer stored at pWow64PrepareForException

ml1272 loaded (`rev=ml1272 compiled Nov 15 2026 18:14:28`). libxess in the
80 MB slot. unix-hits=0. Query wrap 80→40. SMC keep held. In order:

```
[exec-req] #2 addr=71F3372000 size=2000 new_prot=40
Add SMC 71F3372000-71F3374000
keep-exec skip restore new_prot=4
census keep-exec pe_nz=24 (was 23) first_pe=510
(~28k 16MB alloc-fails)
[guest-rwx] #1 0x70692d0000+0x100c000
Add SMC 70692D0000-706A2DA000
Invalid instruction 14537099C  bytes=ea e9 6b e6…
[veh-chain] EMPTY
unixProtect still 80 Region=2000
NtTerminateProcess exit_code=0xc000001d
```

Zero `[ios-smc-store]`: the 8-byte store did not fault. Census first_pe moved
from `e68` (hooks) to `510` — rva `0xd2510` is ntdll
`pWow64PrepareForException`. Denuvo writes its decrypt gadget there, which
Windows `KiUserExceptionDispatcher` calls. ARM64EC prepare_exception reads
the pool copy of that pointer (still NULL), so it skipped the x64 thunk and
ran ARM64 `dispatch_exception` with an empty VEH.

ml1273 (PE ntdll): copy the PE slot into `pWow64PrepareForException` after
the store so the existing x64-thunk path runs the guest hook; dump `+510`
and first-pe bytes; log `[ki-path]` for `#UD`. Look for
`pWow64PrepareForException=00000001454f21b9` (or similar EXE address),
`[ki-path] … x64-THUNK`, then either a decrypt VEH or no `#UD` at the
still-encrypted `EA` prologue. Do not re-add `env.FEX_*`. Do not strip
ntdll. Do not hide `wine_get_version`.

## 2026-11-15 19:34 — ml1273; hook pointer live, x64 ntdll stub never ran it

ml1273 ntdll loaded. unix-hits=0. libxess in the slot. keep-exec copied PE
`+0x510` into the live pointer:

```
pWow64PrepareForException=00000001454F21B9 from pe+510
keep-exec +510 pe=b9 21 4f 45 01 00 00 00  (and pool too)
[guest-rwx] #1 0x70702e0000+0x1004000
Invalid instruction 14537099C  bytes=ea e9 6b e6…
[ki-path] … x64-THUNK (guest hook runs) (patched=0 wow64=00000001454F21B9)
[veh-chain] EMPTY
BYTES UNCHANGED (eae96be61448897c)
exit_code=0xc000001d
```

Zero FEX compiles of `1454F21B9`. Wine ARM64EC `KiUserExceptionDispatcher`
returns `EXP+#KiUserExceptionDispatcher` (an x64 stub that `call`s that
pointer) to `ExitToX64`. ntdll is hybrid, so ExitToX64's EC bitmap treats
the stub as ARM64EC and does not enter the JIT; the stub never `call`s the
gadget. Empty VEH is expected on the Windows path — decrypt is the KiUser
hook, not a vectored handler.

ml1274 (PE ntdll): call `0x1454F21B9` through `ExitToX64` with RCX=rec
RDX=x64 context (Windows KiUserExceptionDispatcher), then ARM64
`dispatch_exception`. Look for `[ki-path] calling pWow64PrepareForException=`
and `returned` with Rip bytes no longer `ea e9 6b e6`, or a further fault
inside the gadget. Do not re-add `env.FEX_*`. Do not strip ntdll. Do not
hide `wine_get_version`.

## 2026-11-17 20:18 — the KiUser hook runs, and it is not the decryptor

ml1274 (ntdll sha `94a3c462…`, `wow64=00000001454F21B9`) was live. The x64
call through `ExitToX64` worked exactly as designed:

```
[ki-path] calling pWow64PrepareForException=00000001454F21B9 ExitToX64=00000001635A55C4
          rec=000000706C9EFD50 ctx=000000706C9EF4D0 Rip=000000014537099C bytes=eae96be61448897c
[ki-path] pWow64PrepareForException returned Rip=000000014537099C code=c000001d bytes=eae96be61448897c
[veh-chain] EMPTY (0 handler(s))
[ud-decrypt] BYTES UNCHANGED (eae96be61448897c)
```

FEX compiled and ran the gadget: the call returned through the gadget's own
epilogue, and `[ki-path] … returned` printed after it. So the hook is not
blocked any more — the store Denuvo made into ntdll `.data +0x510` is now
honoured by the dispatcher, which is what Windows does.

### The 8-byte store is a pre-dispatch callback, not a decrypt map

The 18:05 entry guessed that the `mov [rax], gadget` store *was* the decrypt
map. The gadget (`0x1454F21B9`) forwards to the body at `0x1453D9270`, which is
the same harness the Wine-path VEH pointed at (`0x1453CD858` → `jmp +0x53D9270`):

- `(ExceptionCode ^ 0xf58ad36680ab1cf9) * 2` of `0xc000001d` is
  `0xeb15a6cc815639c8` **exactly** — the `#UD` arm is entered, no doubt left.
- that arm compares the word at `ctx->Rip` with `0x0F0B` (`UD2`) and skips two
  bytes when it matches (our entries start `EA`, so it does not), then branches
  on `ctx->Dr7 != 0` and finally looks `ctx->Rip` up in a range map rooted at
  `forzahorizon6.exe+0xab885b8` (object) / `+0xab885c0` (tree):
  `cmp [node+0x20], rip`, children at `+0x0`/`+0x10`, end flag at `+0x19`.
- a NULL object pointer returns `(wine_flag == 0)` and CONTINUE_SEARCH; a miss
  in the tree goes to the `0x1453DA482` arm, which also ends in
  CONTINUE_SEARCH after taking a map lock.

The hook returned without any fault inside `0x1453D9EAB`, so the map header was
readable and its entries were sane pointers — the decline is the lookup, not a
half-initialised table.

### Two more things this run rules out

- `[x64-dr]` shows only the two reads at fault time (`dr0=0 dr7=0 valid=0`) and
  the log has **no** `NtSetContextThread` at all: nothing ever arms `Dr0`-`Dr3`
  in this process, so the single-step arm of the harness is not what Windows
  would use here either.
- `forzahorizon6.exe` is at its preferred base this time (`[main-exe]
  virtual_map_module = 0x0`, `ml988 … CLAIMING`, `ImageBase=0x140000000`,
  `TransferAddress=0x145a66394`), so the relocated-image theory is off the
  table for this crash.

ml1275 adds `[dec-map]`: at the hook call it dumps the eight qwords at
`exe+0xab885b8`, the object/root pointers, the `wine-flag` byte, and walks the
tree with the guest's own comparisons, marking a `MATCH`. Look for
`root is not a pointer -- the map was never built` (the table is still raw
RVAs) versus a walk whose keys bracket `0x14537099C` without a `MATCH`.

## 2026-11-17 20:34 — the decrypt map is a real structure, read at the wrong depth

ml1276's probe ran at the hook call and printed the protection's own globals:

```
[dec-map] code=c000001d rip=000000014537099C obj=00000070725E8040 root=00000070725E80A0
[dec-map] table 00000070725E8040 00000070725E80A0 0 00000070725E0990 0 0 00000070725E0920 0000000140000000
[dec-map] wine-flag ptr=00000070725E0B40 value=00
[dec-map] node[0]=00000070725E0CA0 key=0 end=01 left=self right=self
```

The cells are live HEAP pointers (not the raw RVAs still visible in the file image),
so the initialiser at `0x1453CAE60..0x1453CBF80` did run: it allocates the two map
objects (`st rax -> exe+0xab885b8` at `0x1453CB0B9`, `exe+0xab885c0` at
`0x1453CB115`) and the Wine-detection flag cell (`exe+0xab88560`). `wine-flag = 0`
confirms the Windows branch was taken, which is also why the ntdll gadget store
happened.

The `node[0]` line is a measurement artefact, not a result: the guest dereferences
twice (`r9 = [cell]; rdx = [r9]; rcx = [rdx+8]`), so `0x70725E0CA0` is the map
CONTAINER and the header is `*(container+8)`. ml1277/ml1278 walk it at the right
depth, count the keys, compare them with the faulting RIP, and print the hook's own
return value (`x0`) plus the initialiser's progress slots (`ctx+0x00`, `ctx+0x90..`).

### What the harness actually does with an `EA` entry

Reading the arms of `0x1453D9270` disambiguates the stub kinds by first byte:

- `0x17` at `Rip`: look up `(TEB.ClientId.UniqueThread, Rip)` in the object at
  `exe+0xab88558` and **rewrite `ctx->Rip`** to the recorded target
  (`mov [ctx+0xf8], rbx`, then `eax = 1`).
- `0x07` at `Rip`: the same shape through the `r15d = 3` path on the map at
  `exe+0xab885b8`.
- `0xEA` (ours): `lower_bound(Rip)` in the map at `exe+0xab885c0`; a hit loads the
  record (`[node+0x140]`) and redirects `ctx->Rip` the same way, a miss falls through
  to `0x1453DA482`, inserts the RIP with value `-1`, and returns
  `(wine_flag == 0)` — i.e. `1`, which is why the wrapper took its clean epilogue and
  returned to us.

So the map is a **redirect table for the protection's own entry stubs**, keyed by RIP,
and the encrypted `EA` prologue is a stub whose real body was supposed to be
registered there. Nothing in the fault path can decrypt without that registration,
and the only writer of the table in this image is the protection's own loader — so
the question ml1278 answers is whether the table has entries at all, and whether
`0x14537099C` is among them.

### ml1278 answers it: both maps are empty, and that is a timing result

The 20:34 run (ml1278, unstripped ntdll, `sha256 a0710234…`) walked the tree at the
right depth for the first time:

```
[dec-map] code=c000001d rip=000000014537099C ctx.Rip=000000014537099C
[dec-map] wine-flag ptr=000000706DAD0B40 value=00
[dec-map] obj:  obj=000000706DAD8040 cont=000000706DADC690 head=000000706DADC690 isnil=01
[dec-map] obj:  RIP not registered (all keys below it)
[dec-map] root: obj=000000706DAD80A0 cont=000000706DAD0CA0 head=000000706DAD0CA0 isnil=01
[dec-map] root: RIP not registered (all keys below it)
[ki-path] hook returned x0=000000706C75FD50 (0 = declined)
```

`isnil=01` on both headers means neither map has a single node: the initialiser ran
(it allocated the objects and the `wine_flag` cell) but nothing has been *inserted*
yet. So `pWow64PrepareForException` behaved exactly as written — the harness is not
broken, it is unpopulated — and the fault is not "the hook refused", it is "the
protection had not finished unpacking when the game called a function whose prologue
is still `EA`".

The frame handler that ran next is `forzahorizon6.exe+0x5eaa3b8`, a table of
`jmp [rip+…]` thunks; it declined, VEH was empty (`[veh-chain] ml1251 EMPTY`), and the
process died `0xc000001d`. The ordering is the bug.

### The ordering is the store emulator: 179561 stores at 8.4 µs each

Same run, before the fault:

```
[fault-class]   pc=0x16390eb68 blockRIP=0x71f332b067 hits=195878 page=0x706f2d0000
                stride=32 restarts=0 pages>=64
[jit-pool] anon RWX 0x706f2d0000 size=0x1010000 → used=0x1dd34000/0x34000000
                NEW off=0x1cd24000 tid=00e8 peb=0x101038000 rev=ml625
[fault-cost] ml685 emulated-store faults=179561 total=1501 ms avg=8363 ns
```

The protection asked for 16 MB + 64 KB of `PAGE_EXECUTE_READWRITE` and filled it
32 bytes at a time from the guest's own ntdll `memcpy` (`pc=0x16390eb68`). That size
is a multiple of 64 KB, so `ios_guest_anon_rwx_view_ok()` classified the block as a
Mono-style *code chunk*, `mprotect_exec()` backed it with a JIT pool slot, and every
store became a Mach fault into the emulator: ~2 ms per KB, ~4.3 s for the fill.

On Windows the same fill is a plain `memcpy`. The protection unpacks on one thread
while the game's CRT initialisers run on another, and the main thread reached a
still-encrypted function ~4 s ahead of the unpacker. The 1501 ms is the whole gap.

### ml1283: an 8 MB+ anonymous RWX allocation is data, whatever its low bits say

`IOS_GUEST_RWX_DATA_MIN` (8 MB) is the discriminator the 64 KB-modulo test was
standing in for. Mono's code chunks are 1 MB and V8's are 256 KB — no runtime
allocates code in one RWX block this large, while a protector's unpack staging is.
A page FEX has compiled from is still armed (`GetTrapProt -> PAGE_EXECUTE_READ`) and
still traps the first write, so SMC invalidation is unchanged; what is skipped is
per-store emulation of a page FEX has never translated.

`[guest-rwx] ml1283 %p+0x%lx DECLINED plain RW: <gate>` now says outright why a
large request still landed on the pool (`MADEIRA_GUEST_RWX_DATA off`, `EC_CODE
request`, `no arm64ec_view`, `already alias-backed`, or the view's `protect`/
`valloc`/size), so a repeat cannot be silently attributed to this policy.
### ml1286/ml1287: the `#UD` hook declines on the opcode, and the FEX fix never loaded

The 21:02 run settled what the `0xC000001D` at `0x14537099C` actually is, and it
was not what the previous three probes assumed.

**The hook was never declining.** `[ki-path] hook returned x0=<rec>` was read as
"0 = declined", but the game's thunk at `0x1454F21B9` pushes `rax` at `0x1454F21C3`
and pops it at `0x1454F222F` before `ret`, so the caller's `rax` is restored on
every path. `x0 == rec` is what a *successful* run leaves, not a refusal.

**The hook's real contract.** `r14` is a `{rec, ctx}` pair, not the record: the
thunk calls the body with `rcx = ~(rsp+8)` and the body's `not r14` (taken only
when `[[0x14ab88560]] == 0`) undoes it, so `[r14] = rec` and `[r14+8] = ctx`.
The body hashes `(ExceptionCode ^ 0xf58ad36680ab1cf9) * 2` and branches on the
result:

| constant | exception code | arm |
|---|---|---|
| `0xeb15a6cc015639f4` | `0x80000003` | breakpoint / single-step shim |
| `0xeb15a6cc015639fa` | `0x80000004` | single-step shim |
| `0xeb15a6cc815639c8` | `0xc000001d` | the encrypted-prologue arm |

The `0xC000001D` arm is at `0x1453d9df3` and does this:

```
1453d9e0a: mov rax, [rcx+0xf8]          ; ctx->Rip
1453d9e1a: mov edx, 0xb0f
1453d9e1f: cmp word ptr [rax], dx       ; REQUIRES 0F 0B = UD2
1453d9e22: jne 0x1453d9eab              ; else decline
1453d9e28: add rax, 2                   ; resume at Rip + 2
```

Our site holds `ea e9 6b e6 14`, so the arm declines on the **opcode**, not on the
exception code and not on a missing map entry. `.text` holds two stub shapes:
934 sites starting `0F 0B` (UD2, what the arm handles) and 979 starting `EA E9`
(4-byte opcode, out of range for the following `mov`, so these are not jumps either).
Only one site in the image compares against `0xb0f`; nothing compares against
`0x0b0a` or the `EA` form.

The block *before* the arm tests `[ctx+0x70]`, which is `Dr7` (`ctx+0x68..0x78` is
`Dr0..Dr7`, then `EFlags` at `0x7c`) — it is an anti-debug shim, so `Dr7=0` and the
empty decrypt map are both expected and neither is the fault. `[veh-add]` is
compiled in (three call sites) and logged **zero** lines in 15,872, so the
protection never registered a vectored handler at all; it was not added then
removed. No handler in the chain is a decryptor: the only frame handler is an IAT
thunk, and the top filter is MSVC `__CxxFrameHandler`, which returns 0 for anything
that is not `0xe06d7363`.

**`build/{wine,fex}-patches/apply.sh` were skipping the fix.** Both aborted on a
patch that the fork already carries, so `0012-hypervisor-leaves-*` never shipped.
That patch's own note describes this exact symptom: a `0x40000000` leaf answering
`eax = 0x40000001` with signature `FEXIFEXIEMU` while leaf 1 says no hypervisor is
present is a fingerprint no real machine can produce, and anti-tamper that reads it
concludes "emulator" and never decrypts. With `FEX_HIDEHYPERVISORBIT=1` (already in
the FEX component's `environment`) that range now returns zero.

`build/fex-patches/apply.sh` was also **destructive**: `stack_applied()` reversed
patches to probe and restored them with `|| true`, so one failed restore left a tree
that was neither the pin nor the series and silently dropped the `ml1230` blocks
from `Module.S`. It is removed; a patch that no longer applies is now reported and
skipped, with `MADEIRA_PATCHES_STRICT=1` to make that fatal.

**`push-fex-to-device.sh` was not reaching the bundle.** Its bundle candidates all
prepended the wrong container id, so every write failed silently and only the
component path was updated — which `arm64ec-windows/xtajit64.dll` shadows. The
21:20 session therefore ran the 20:47 bundle DLL while the script reported success.
`APP_REL` is now tried first and every copy is read back and hash-checked.
Note that `[build-id] rev=` cannot detect this: it is a hand-maintained literal in
`Module.cpp`, which a `CPUID.h` change does not recompile, so a correct build still
prints the previous revision and date. Hash the bundle copy instead.

## The shipped FEX cannot currently be rebuilt (ml1288)

`dockhost.exe` is the first x86-64 process up and it is what launches the game, so a
`pc=0` crash there blocks every launch. Builds made from the current FEX tree crash it:

```
[x9-probe] x9 is not a thunk shape ExitToX64 knows
err:seh:segv_handler SEGV at pc=0x0 addr=0x0
err:seh:segv_handler   __os_arm64x_check_call=0x0 (not set or bad)
```

`x9` is a plain x64 target in `dockhost.exe`'s own `.text` (base+0x8120). It fails the
thunk shape tests, `ios_ec_entry` correctly misses because the image is `0x8664`, and
`ios_ffs_no_bypass` emulates -- but during `process_attach` no thread has a
`CpuStateFrame`, so `enter_jit` reads an all-zero CPU area and `br x16` jumps to NULL.
This is the failure patch `0004` documents as already fixed by `ml1220`/`ml1230`; those
labels and `ios_ec_entry` are present in the tree, so the guard itself is not missing.

What is established:

* `FEX` HEAD is `12ed8a268` (all commits dated 11-15, none after the good build).
* The build is deterministic: two builds of one tree give one hash (`8770dab9...`).
* A fresh configure is not the cause: the CMake caches of the original and the
  regenerated build directory are identical (76 entries, no diff).
* The patches are not the cause: `0006`/`0011` fail `git apply` but their markers are
  present in HEAD, and skipping them leaves the tree as `HEAD + 0012`.
* HEAD alone (`8770dab9`), HEAD + `0012` (`2816faeb`), and the rebuild after the stash
  (`cc91eff8`) all load on device (verified by hash) and all crash the dock the same way.
* The shipped `xtajit64.dll` (`34632810`) differs from a build of this tree in 34.6% of
  its bytes. Same size, same flags, same source base, so it was **not** produced by
  `build/fex-arm64ec/build.sh` from `12ed8a268`. It is an older artifact that
  `package-ipa.sh` copied out of `app/Madeira/arm64ec-windows/`.

Consequences:

* `34632810` is restored to all three device bundle copies and to
  `app/Madeira/arm64ec-windows/` and `.runtime-cache/windows/files/`, which the 21:18
  build had overwritten with the broken module. Verify with
  `shasum -a 256` on the bundle path, not on `[build-id]`.
* `0012` (hypervisor leaf hiding) is therefore **untested**: it cannot be evaluated
  until a FEX build matches the shipped behaviour, because any build we can currently
  make never reaches the game.
* Next step is to find which source state produced `34632810` -- most likely the FEX
  tree as it stood before the SMC commits (`062205f2b`/`583fbd00e`/`12ed8a268`) were
  built into the shipped module, or with the pre-`IOS_PE_TO_POOL_TO` form of
  `ios_ec_entry`.
## Correction to ml1288: the dock crash is not a FEX regression (ml1290)

The `ml1288` section above is superseded. It read the `dockhost.exe` `pc=0` as caused by a
rebuilt FEX. It is not:

* The shipped `xtajit64.dll` (`34632810`) was restored to all three device bundle paths and
  read back by hash; the crash is **byte-identical** -- same `x9=0x111098120`, same `pc=0`,
  same `addr=0`, same `callee+0x38`. A build cannot be the cause of a fault the known-good
  build also takes.
* The `ml1288` claim that "the good session had no dock crash" compared a *game* log
  (`madeira-last-game-log.txt`) against *app* logs. `dockhost` writes to the app log. That
  comparison was invalid and is what made the regression look real.

Two other explanations were also disproved:

* **`EmulatorData[2]` was not NULL.** `ThreadInit` logs
  `EnterEC=0x12f9b0108` for `teb=0x71fffa0000 area=0x111250000`, i.e.
  `ChpeV2CpuAreaInfo->EmulatorData[2]` was populated, so `enter_jit`'s
  `ldr x16,[x17,#0x40]; br x16` could not have gone to NULL. At the fault `x16=0x14e321900`,
  a valid JIT address.
* **`__os_arm64x_check_call=0x0` is not a signal.** Every module logs
  `check_call=0x000000014DB47354`; the zero is reported for `dockhost.exe`, a pure x64 image
  (`Machine=0x8664`) that legitimately has no ARM64EC metadata.
* **`[jit-gate]` absence proves nothing.** The `enter_jit` route stamp writes 14 raw bytes to
  fd 2, and the marker appears in **zero** logs -- including sessions where the game ran and
  emulated x64 code continuously. fd 2 there is not `madeira-log.txt`, so the marker cannot be
  used as evidence either way.

What the crash actually looks like: `dockhost.exe` is the launch host
(`starting the host for app 2483190; Valve's client authenticates and authorizes the launch`).
Thread `0038` logs the SEGV and then never logs again, and **no further process is spawned** --
no `steam.exe`, no `steamwebhelper`, no game. The UI sits at "Starting Madeira Dock..."
indefinitely, which is consistent with the host dying mid-handshake.

`x9 = 0x111098120` = `dockhost.exe + 0x8120`, whose bytes in the rebuilt image are
`56 57 48 83 ec 28 48 8b 05 43 38 00 00 83 38 02` -- a genuine x64 function
(`push rsi; push rdi; sub rsp,0x28; mov rax,[rip+0x3843]; cmp dword ptr [rax],2`), which is
exactly what must be *emulated*, not branched to. The `[x9-probe]` verdict
"AArch64 code (not an x64 thunk)" is a wrong heuristic in a `dprintf`-only diagnostic; it
cannot affect routing.

Build-infrastructure notes found while packaging:

* `runtime-components.py verify` fails on `dock` unless `HOST_CC` names a real host clang.
  `build-runtime-component.sh` runs `build/madeira-dock/build.sh --check`, whose test build
  uses `clang` from `PATH`, and `setup-llvm-mingw.sh` has already put the mingw clang first --
  so it fails with `'assert.h' file not found`. `HOST_CC=/usr/bin/clang` fixes it, and the
  full dock suite then passes (including *launch-start-when-ceg-already-prepared*).
* `app/Madeira/aarch64-windows/d3d11.dll` no longer matches the shipped IPA at identical size,
  so the tree has drifted. Do not run `runtime-components.py build windows` to "fix" it without
  first checking that it does not overwrite the good `arm64ec-windows/xtajit64.dll`.

Open: `dockhost.exe` is loaded from the **bundle**, not from the prefix, so pushing a rebuilt
copy into `arm64ec-windows/` takes effect on the next launch with no reinstall. That is the
next experiment: the fresh build is `5f7b663f9463ec0b`, and the device copy before this was
never verified against it.
## The dock crash blocks the game, and it is in DllMain (ml1291)

Two facts settled by comparing launches:

* `dockhost.exe` is rebuilt clean (`5f7b663f9463ec0b`, Dock's own suite passing) and pushed
  to all four `arm64ec-windows/` bundle paths with hash read-back. The crash does not change,
  so a stale Dock binary is not the cause either.
* Every launch so far -- including the preserved `madeira-log.prev.txt` -- has
  `dockcrash=2` **and zero game spawns** (`[phase] spawn` lists only dockhost, services,
  conhost and rpcss). No `steam.exe`, no `steamwebhelper`, no game, and none of the host's
  report stages (`probe-start-bits`, `session-authenticated-online`, `ceg-request`, ...)
  ever appear. The Dock report (`C:\madeira-dock.txt`) is never written, so the starting
  screen sits on "Starting Madeira Dock…" (docs/MADEIRA_DOCK.md, the status table).
  This corrects the guess that the crash might be survivable: it is the blocker.

`x9 = dockhost.exe + 0x8120` is **DllMain**:

```
140008120: push %rsi; push %rdi; sub $0x28,%rsp
140008126: mov 0x3843(%rip),%rax      # 0x14000b970
14000812d: cmpl $0x2,(%rax)
140008130: je ...
140008132: movl $0x2,(%rax)
140008138: cmpl $0x1,%edx             # fdwReason
14000813b: je ...
14000813d: cmpl $0x2,%edx
```

So the fault is taken during **process attach's DllMain walk** -- the window `Module.S`
already documents as having no `CpuStateFrame` yet. That makes the guard placement below the
prime suspect rather than the emulator itself.

Guard placement, in the current tree:

```
ios_ec_entry_miss:
  ldp x4, x23, [sp], #16
  b ios_ffs_no_bypass          <-- skips ios_thunk_reject entirely
```

`ml1220`'s "FEX is uninitialised, so do not emulate" guard lives in `ios_thunk_reject`. The
`ios_ec_entry` miss edge branches straight to `ios_ffs_no_bypass`, which is past that guard,
so a fault that arrives via `check_target_ec` -> `ios_ec_entry` -> miss never gets the
protection the comment claims. This is consistent with the crash being byte-identical in the
shipped `34632810` too: the bug is old, not a rebuild artefact.

Caveat, recorded so it is not over-read: at the fault `x16=0x14e321900` and
`[cpu-area] ThreadInit-done tid=0x38 ... EnterEC=0x12f9b0108` show that a valid dispatcher
*was* published for that thread. So "ED2 is NULL" is not established -- the emulator was
entered and then faulted at guest `pc=0`, which is why the next step is instrumentation
(`[cpu-area]` + a slot decode in `build/ntdll-unix/signal_arm64_ios.c`, `ml1290`) rather than
a blind patch to the guard.
## Bisect: FEX and PE ntdll are exonerated; the app binary or the prefix is left (ml1292)

Every committed `xtajit64.dll` and `ntdll.dll` is recoverable with
`git show <commit>:app/Madeira/arm64ec-windows/<file>`, so the guest stack can be bisected
with a push and a relaunch and no rebuild. Hashes per commit:

```
051835e  xtajit=b4f12015 ntdll=f756d580   11-15 12:30   (f756d580 is 1.5MB -- see below)
a7f7bef  xtajit=3ae2dff3 ntdll=20e43e9a   11-15 16:48
03c0422  xtajit=382c1119 ntdll=683a26dd   11-15 17:27
0fdd16c  xtajit=e6931987 ntdll=937edcc0   11-15 17:44
a1187a9  xtajit=34632810 ntdll=6eda4406   11-15 18:14
c6b8dd2  xtajit=34632810 ntdll=001de7db   11-15 18:57
3934444  xtajit=34632810 ntdll=94a3c462   11-15 19:37
06b437a  xtajit=34632810 ntdll=572c8f9a   11-17 20:31
ae7091c  xtajit=34632810 ntdll=b7eff7dd   11-17 20:32
17435bc  xtajit=34632810 ntdll=a0710234   11-17 20:39
```

`b29` (built 11-15 16:23) shipped `xtajit=b4f12015 ntdll=46bd300a`, i.e. the FEX from
`051835e` and an ntdll that is in no commit after it -- b29 is the last pre-FH6 build.

Results, holding the app at `b31` (HEAD) throughout:

| `xtajit64.dll` | `ntdll.dll` | dock |
|---|---|---|
| `34632810` (HEAD) | `a0710234` (HEAD) | crash |
| `b4f12015` (b29) | `a0710234` (HEAD) | crash |
| `b4f12015` (b29) | `46bd300a` (b29) | crash |

So neither guest PE is the cause: the fault stays `pc=...fc70`, `addr=0xfffffffffffffc70`,
`[cpu-area] ED0=0x0`, then the `pc=0` cascade, with both stocks in place. What is left is the
**app binary** (`libntdll_unix.a`, `build/ntdll-unix/virtual_ios.c`) or the **Wine prefix**,
which is why the next test is a full `b29` install: a stock app that still stalls means the
code was never the problem.

If it is the app, the twelve `wine` commits after b29 are the bisect range, and two are
prime suspects because they change how FEX's own hooks are restored:

* `b633c163` (17:02) *do not restore FEX hooks after Denuvo's ntdll .data exec protect* --
  `ios_finish_ntdll_data_preserve` now sets `ios_fex_hooks_live = FALSE` and returns without
  calling `ios_restore_fex_hooks`, relying on post-unix having already done it. That ordering
  is Denuvo-specific; a plain x64 process such as `dockhost.exe` never arms the ntdll `.data`
  interval, so it is the case least likely to satisfy the assumption.
* `f2c8a65c` (17:16) *keep ios_restore_fex_hooks out of line* -- the previous inlined loop
  lost its trip count and became `str; add #8; b` over the RX pool copy of ntdll `.data`
  (7.3M SIGBUS stores, 59MB+ smashed). The fix is correct, but it documents that this area
  can corrupt arbitrary memory, which matches the wild-pointer faults
  (`0xfffffffffffffc70`, `0xffffffffffffff50`, `gregs[RSP]=0`) better than a NULL-slot call
  does.

Also corrected: the 1.5MB `app/Madeira/arm64ec-windows/ntdll.dll` is `051835e`'s committed
content (`n 1572864`), not a stripped-file accident, and the `d3d11.dll` mismatch is
`package-ipa.sh`'s `hide-wine-exports.py` rewriting `app/Madeira/*-windows/*.dll` in place
(git holds `f1cfc568`), not repository drift.
## The Dock stall is not a regression: stock b29 fails identically (ml1293)

`Madeira-0.2.0-b29.ipa` (the last pre-FH6 build, `[build] v0.2.0 (29)`) was installed and
launched. It crashes the Dock exactly as `b31` does -- `pc=...fc70`,
`addr=0xfffffffffffffc70`, the same `pc=0` cascade, the same infinite fault loop, and the same
`dockhost.exe-09d95efb7c42a67b` module. `allow-jit` reads `false` on all four launches, so
that is not the difference either.

That closes the bisect. No component of the FH6 work is responsible:

| `xtajit64.dll` | `ntdll.dll` | app | dock |
|---|---|---|---|
| HEAD `34632810` | HEAD `a0710234` | b31 | crash |
| b29 `b4f12015` | HEAD `a0710234` | b31 | crash |
| b29 `b4f12015` | b29 `46bd300a` | b31 | crash |
| b29 `b4f12015` | b29 `46bd300a` | **b29** | crash |

The Dock path is simply a part that has been broken for at least as long as b29; it was never
exercised by the direct library launches that were working. It is a separate bug, not damage
from the Denuvo/SMC work.

### Root cause

During `dockhost.exe`'s DllMain process-attach, the guest thread runs with an uninitialised
CPU area. The instrumentation shows both halves:

```
[cpu-area] teb=0x71fffa0000 ChpeV2CpuAreaInfo=0x110820000
           ED0=0x0 ED1=... ED2=... ED3=...      <- ED0 is the CpuStateFrame, and it is NULL
[rsp-forensics] x23(SRA RSP)=0x400007 gregs[RSP]=0x0
```

`ED0` NULL and `gregs[RSP]=0` are the same fact seen twice: there is no frame, so RSP reads as
zero. The first stack store in the callee then computes `0 - 0x390` and faults at
`0xfffffffffffffc70` (`x20` = that value, faulting instruction `str w8,[x20]`), which cascades
to `pc=0` and then into the repeating `0x10eb1a8b4` / `0xffffffffffffff50` loop. The starting
screen reads that loop as "Still starting Madeira Dock…" because the host never writes
`C:\madeira-dock.txt`, so no report field ever arrives.

`x23` holding `0x400007` -- the same value as `rax` -- is the register-aliasing signature
`Module.cpp` describes for the broken `SpillStaticRegs` ("State.gregs[REG_RSP] never spilled
before CompileBlock"). That workaround's own logs (`[FEX-iOS] DispatcherPatch`) are dead
channels (ml1216/ml1217), so it cannot be confirmed or refuted from a log; it needs a
LogMan-side counter.

This is case (a) in `IosLogCPUArea`'s taxonomy: **ThreadInit never ran for this thread before
its DllMain was emulated.** The fix belongs there -- make the CPU area and CpuStateFrame exist
before the process-attach walk is emulated -- not in the `x9`/`ios_ec_entry` dispatch route
that earlier notes blamed. Patching that route cannot help: the fault is a stack store with a
zero RSP, which arrives regardless of how the target was reached.
## Where the Dock investigation stands (ml1296)

**Pending one relaunch.** `94c941ae` is on all four bundle paths. It adds the first two
diagnostics this area has ever had on a working channel:

* `[area-state] init-enter | init-set | fail-nostate | fail-callret`
* `[dispatcher-patch] enterEC=… patched=N already_ok=M`

Read `[dispatcher-patch]` first. `patched=0 already_ok=0` means the dispatcher holds no
`SpillStaticRegs` site at all, so RSP is never spilled — that is the fix to write. Non-zero
means the workaround fires and the fault is elsewhere.

### The logging trap that cost three cycles

`LogMan::Msg::EFmt` **works** from this module; `LogMan::Msg::DFmt` is the **no-op**. The
evidence: `IosLogCPUArea` uses `EFmt` and its `[cpu-area]` lines are in every log, while both
attempts at `DFmt` printed nothing. Note this contradicts what the `ml1216`/`ml1217` comments
in `Module.cpp` assert about *all* of this file's logging being dead — those comments are
about `log_hex` (which writes through `WriteFile(hStdError)` / raw `write(2)`), not about
`LogMan`. Before adding a diagnostic here, copy the exact `LogMan` form from a line that
already appears in `madeira-log.txt`.

### What is settled

* Not a regression: stock `b29` fails identically (`ml1293`).
* Not FEX or the PE `ntdll`: bisected to stock and still fails (`ml1292`).
* The `CpuStateFrame` is **intact**, not clobbered. `x28=0x7c00801140` at the fault equals the
  frame published at `ThreadInit-done`. An earlier `ED0=0x0` reading in `ml1294`/`ml1295` was
  misleading — that field only has meaning on the teardown path.
* The real defect: `gregs[RSP]=0` **inside a live frame**, with `x23` (SRA's RSP) holding
  `0x400007` — the same value as `rax`, i.e. the register-aliasing signature `Module.cpp`
  documents for broken `SpillStaticRegs`. The first stack store then computes `0-0x390` and
  faults at `0xfffffffffffffc70`, cascading to `pc=0` and a repeating `0xffffffffffffff50`
  loop that the UI reads as "Still starting Madeira Dock…".
## Cleanroom audit (ml1297): the tested artifact never contained the fix

The ml1296 "pending one relaunch" plan was wrong, and the reason matters more than the
result: **every device test that was supposed to produce `[area-state]` and
`[dispatcher-patch]` ran a binary built before the `DFmt` → `EFmt` change.** The
instrumentation was present as source and as string literals, but the emitted calls were
`DFmt`, which `MSG_LEVEL = INFO` compiles out entirely (`if (MSG_LEVEL < DEBUG) return;` —
`DEBUG > INFO`, so the body, including the format call, is dead code).

Evidence, all offline:

* `Source/Windows/ARM64EC/Module.cpp` mtime `23:03:20`, `Bin/libarm64ecfex.dll` `23:03:28`,
  and `find build-arm64ec -name '*.o' -newer Module.cpp` returned **0 objects**. The link
  ran, the compile did not: the build was mid-flight when the file was edited, so ninja
  linked objects produced from the pre-edit source.
* `strings` finds `[area-state]` / `[dispatcher-patch]` in the old DLL, which is why a
  strings check "confirmed" the instrumentation and cost a relaunch. Their presence proves
  only that the literals exist, not that a logging call references them.
* Rebuilding the same source changed the hash: `94c941ae` → `42c6f147`.

So the absence of `[area-state]` was never evidence about `ThreadInit` — it was evidence
about the build. The `[cpu-area] ThreadInit-done` line that *did* appear comes from an
`EFmt` call that predates this work, which is exactly why it was the only survivor.

**Rule for this area:** before trusting any FEX-side log line, confirm the running artifact
by hash against a freshly built `Bin/libarm64ecfex.dll`, not against the app bundle copy,
and confirm the object is newer than the source.

### `ninja` will silently skip the rebuild

`ninja -C build-arm64ec` reported `no work to do` for `arm64ecfex` while `Module.cpp` was
newer than the *object* but older than the *DLL*. Ninja's mtime check on the final link
output wins, so an edit that lands between compile and link is invisible forever. After
editing `Module.cpp`, `touch` it and rebuild, or check the object mtime explicitly.

### `ninja` default target is broken

`ninja -C build-arm64ec` (all) fails in `FEXOfflineCompiler.exe`, which links `libFEXCore.a`
without the `Source/Windows/ARM64EC` objects and therefore cannot resolve `IosSubfloorEnum`,
`ios_fex_mono_*`, `IosJitSMCFetch`, `FEXCore::DualMap::WriteOffset`, and similar. This is
not a regression in the emulator: build the target instead.
`ninja -C build-arm64ec arm64ecfex` is the only correct invocation.

### Packaging drift

`dist/Madeira.ipa` held `f6baa4f3` for `xtajit64.dll` while `app/Madeira/arm64ec-windows/`
held `94c941ae` — the IPA was older than the bundle it was supposed to contain, so
installing the IPA and pushing the DLL tested two different emulators. The IPA has been
repacked (build 30). Built artifacts and the IPA now agree at `d97aa74f`, which also adds
`[area-state] init-post-crt` -- the first checkpoint after `InitCRTThread`, and therefore the
first one whose silence actually means ThreadInit was not entered.

### Checked and found correct

* The `SpillStaticRegs` patcher's seven hardcoded `stp` words decode exactly as claimed,
  and the register mapping matches `Arm64Emitter.cpp`'s ARM64EC `SRA` table: RAX=x8,
  RCX=x0, RDX=x1, RBX=x27, **RSP=x23**, RBP=x29, RSI=x25, RDI=x26, R8=x2, R9=x3, R10=x4,
  R11=x5, R12=x19, R13=x20, R14=x21, R15=x22. The patcher is not corrupting the spill.
* `SpillStaticRegs` emits from `GPRSpillMask` defaulting to `~0U`, so a *correct* build
  spills all eight pairs including RSP. A missing RSP spill therefore implies either a
  mis-emitted site or a mask that dropped it — it cannot be the mask's default.
* The Wine cross-link pass removes and recreates every `sys32` symlink, so the bundle copy
  does reach the prefix (`[WineProc] Cross-linked 0 non-colliding files` refers only to the
  other arch and is benign).
* `7644eadb6`'s `enter_jit` frame fix is sound. Its root cause is worth remembering: the
  path enters with `sp ≡ 8 (mod 16)` because of `str x30,[sp,#-8]!`, and pairing with SP as
  a writeback base requires 16-byte alignment.

### Workspace hygiene applied

* `Reference/` (176 MB `forzahorizon6.exe`) is now git-ignored; it was untracked and one
  `git add -A` from entering the repo.
* `FEX/build-arm64ec.old.40099` removed. A `find` for `libarm64ecfex.dll` matched it before
  the live build directory, which is how a stale hash can be "verified" by accident.
## Cleanroom audit (ml1298): the component FEX has been overriding the bundle

The bundle was never the emulator the device ran. An **enabled FEX component** is installed in
LiveContainer:

```
Components/FH6-iOS-1.4-fex-fex   name=ml1289  versionCode=41  enabled=true
  layout: ${system32}/xtajit64.dll <- files/lib/wine/aarch64-windows/libarm64ecfex.dll
```

`madeira_apply_wcp_components` links that file over `${system32}/xtajit64.dll` *after* the
bundle's own pass, replacing it — `push-fex-to-device.sh` documents this explicitly, and also
writes the LiveContainer bundle copy because that is the file that actually loads. The session
log confirms the link fires: `[wcp] 2 enabled package(s): 8 links, 0 failed` (1 FEX link + 7
wine links).

That component held `cc91eff8`, a **14 Nov** build whose `strings` contain none of
`area-state`, `dispatcher-patch`, or `init-post-crt`. So:

* Every `[area-state]` / `[dispatcher-patch]` absence is explained twice over — the component
  FEX predates the instrumentation entirely, and the bundle copy that did contain it was never
  loaded.
* **The `ml1292`/`ml1293` bisect is invalid.** Stock `b29` and HEAD both reported the same
  `dockhost` fault because both runs executed the same `cc91eff8` component module. That
  "proves" nothing about a regression; it only proves the component was installed. Any FEX-side
  change landed after 14 Nov never ran on device.
* Pushing `xtajit64.dll` into the bundle directory — which is what earlier verification did,
  hashing the bundle path and reading "verified" — leaves the loaded emulator unchanged.

Always push FEX through the component (`tools/wcp/push-fex-to-device.sh`), which now writes all
five bundle copies *and* the component entry. It is the component that decides.

### Verifying which module actually loaded

`Module.cpp:1140` emits, through `EFmt`:

```
[build-id] xtajit64 rev=ml1272 compiled Nov 17 2026 23:17:46
```

The `compiled` timestamp is unique per build and is the only trustworthy answer. If it does not
match the build just pushed, nothing in that DLL ran and the run's crash is not evidence about
it. (The `rev=` tag is stale at `ml1272` and should be bumped; the timestamp is what matters.)

### State after ml1297

Component `FH6-iOS-1.4-fex-fex` is now `ml1297`, versionCode 42, `sha256 d97aa74f…`, enabled,
and its file carries `area-state`, `dispatcher-patch`, `init-post-crt` and `build-id`.
## First honest measurement (ml1299): SpillStaticRegs is NOT broken

The 18 Nov 19:25 run is the first one whose artifact was verified on device:
`[build-id] xtajit64 rev=ml1272 compiled Nov 17 2026 23:17:46` matches the pushed
`d97aa74f`. What it printed:

```
[area-state] init-enter   tid=0x38 area=0x10d010000 ED0=0x0        ED1=0x0 ED2=0x0
[area-state] init-post-crt tid=0x38 area=0x10d010000 ED0=0x0        ED1=0x0 ED2=0x0
[area-state] init-set     tid=0x38 area=0x10d010000 ED0=0x7c00801140 ED1=0x0 ED2=0x0
[dispatcher-patch] enterEC=0x126044108 scan-bytes=8192 patched=0 already_ok=17
```

**`patched=0 already_ok=17`.** The dispatcher holds 17 `SpillStaticRegs` sites and every one
of them already emits the correct `stp`. Nothing was patched, so nothing was broken. Guest RSP
*is* spilled. The theory that has driven this investigation since ml1288 — "FEX emits 7 stale
`madd` where 7 `stp` should be, so `gregs[REG_RSP]` is never spilled" — is **refuted**.

Consequences:

* The ~200-line patcher in `Module.cpp` has never fired on any verified build. It is dead
  code that scans 8 KB at every `ThreadInit`, and it has repeatedly supplied a false
  explanation for a real crash. It should be reduced to a reporter (log the counts, never
  write), or removed.
* `x23 == rax == 0x400007` in the ml1296 notes is *not* evidence of a skipped spill. RSP being
  zero has another cause.

### What the crash actually looks like

`ThreadInit` runs cleanly for `dockhost.exe` (tid `0x38`), publishes a valid frame
(`ED0=0x7c00801140`), and **no failure path runs** — there is no `fail-nostate`, no
`fail-callret`, no "thread state unavailable". So nothing in `ThreadInit` cleared the frame.

The guest state at the fault is nevertheless empty:

```
[x86_live] RAX=0x157566000 RCX=0x10ac30000 ... RSP=0x0
[x86_live] State.RIP=0x0 callret_sp=0x7c01001000
[x86_stk]  live_rsp=0x0 out of range — RSP not yet established
```

`callret_sp` is valid, so the frame itself is sound — `RIP` and `RSP` inside it were simply
never populated. Order of events:

1. `BUS #1: pc=0x157975d74 addr=0x0 insn=0xf90003e0` — a **write to address 0**, inside
   `libarm64ecfex.dll` (pool pc maps to PE `0x71fce79d74`), *before* any x86 code executes.
2. `SEGV #1: pc=0x10f35d64c addr=0xfffffffffffffc70` — the known `0-0x390` stack store.
3. `SEGV #2: pc=0x0 addr=0x0`, then `setup_exception: virtual_handle_fault failed`.

Also decisive, by absence: **`[jit-gate]` never printed.** `enter_jit` publishes its route
before doing anything else, so the crashing entry did *not* come through `enter_jit`. The
`x9`/`ios_ec_entry` dispatch route that the ml1288 notes blamed is therefore not the path
being taken.

So the open question is now narrow and testable: an ARM64EC → x64 dispatch arrives with a null
target and a null stack. The next instrumentation belongs at the EC dispatch entry — log the
target the native code requested, the code-map result, and the RIP/RSP FEX derived from it —
and it must print *before* `enter_jit`, since that is not where this arrives.
## ml1301: the gate faulted on alignment, not a null address

`ml1300` made the `enter_jit` gate test SP before spilling. It still printed no `[jit-gate]`,
and the fault moved from `enter_jit+0x4` to `enter_jit+0x34`. That offset is only reachable
through the `b.hs` taken when SP *passes* the 0x1000 test, which forced a re-read of the
exception rather than another theory:

```
BUS #1: pc=0x14e179da4 addr=0x0 ... insn=0xf90003e0 si_code=1
```

**`si_code=1` is `BUS_ADRALN`, not an address fault.** The `addr=0x0` is the handler's
placeholder, and equal to the immediate in `str x0, [sp]` — the same coincidence that
misleadingly "confirmed" a null SP in ml1296. Disassembling the loaded build settled it:

```
002a: 180119da0: d10103ff   sub  sp, sp, #0x40     <- the b.hs target (SP passed 0x1000)
002b: 180119da4: f90003e0   str  x0, [sp]          <- FLT, BUS_ADRALN
```

So SP is a **real stack that is only 4-byte aligned**. A 32-bit x86 caller can legitimately
hand us `sp ≡ 4 (mod 8)`, and ARM64 stores require natural alignment. ml1231 already fixed one
alignment fault here (16-byte `stp`), and this is the same defect one class down: any spill
through SP faults regardless of the address, which also means the gate could *never* have
reported — it always wrote through SP before writing the tag.

### Why the fix is to not use the stack at all

Guarding on the SP *value* cannot help: the address is fine, the alignment is not, and testing
alignment would only let the gate tag the failure without ever reporting the route. So the gate
now saves `x0-x5` and the incoming SP to a static slot (`IosJitGateSave`) and restores from
there — no stack use, no alignment requirement, report in every case. Verified in the linked
image: `enter_jit` contains no SP-relative store.

Single-slot, so a concurrent second entry could lose a saved value. That only affects the
diagnostic's `x0-x5` payload, never the process, and is preferable to never reporting.

### Verification must use `rev=`, not only the timestamp

`build-id`'s timestamp is `__DATE__`/`__TIME__` of **`Module.cpp`**. A `Module.S`-only change
does not touch it, so the `Nov 17 23:17:46` string persisted across a real rebuild and made a
correctly-deployed binary look stale. `MADEIRA_REV` is now bumped per deploy and must be read
alongside the timestamp: `ml1301 compiled Nov 18 2026 19:37:48`.

### Where this leaves the dock crash

The `enter_jit` gate is no longer part of the crash. ml1301 should print a route tag, and the
first `blr x16` into `enter_jit` from `ntdll.dll+0x81f5c` is the transition to watch. If the tag
arrives with SP at 4 mod 8, the defect is an x86 → ARM64EC entry that does not realign the
stack, and the fix belongs where that ABI boundary is crossed — not in the JIT.
## The dock crash is fixed (ml1301), and it was the gate all along

The ml1301 run is the first with a working `enter_jit` gate, and it settles the whole thread:

```
[build-id] xtajit64 rev=ml1301 compiled Nov 18 2026 19:37:48
[jit-gate] 0                     (x295,583)
BUS faults: none
```

* **No BUS/SEGV at all.** The crash that has blocked the dock since ml1288 does not occur.
* The screen advanced from `Still starting Madeira Dock…` to **`Loading Steam...`**, with
  `dockhost.exe` setting its own unhandled-exception filter (`[uef] ml1255 set #1`).

What the faulting instruction actually was:

```
180119d6c: str x30, [sp, #-0x8]!    <- the push every dispatch path does
180119d70: enter_jit:
180119d70: sub sp, sp, #0x40        <- the gate's frame
180119d74: str x0, [sp]             <- FLT: BUS_ADRALN when SP is 4-byte aligned
```

The `enter_jit` *gate itself* was the crash. It spilled `x0-x5` through SP before writing its
tag, so whenever the dispatch handed it a 4-byte-aligned SP -- which a 32-bit caller can
legitimately do -- the spill faulted, the tag was never written, no `[jit-gate]` line appeared,
and the downstream `0-0x390` store, `pc=0x0`, and the repeating `0xffffffffffffff50` loop all
followed from that first fault. ml1231 fixed the 16-byte `stp` variant of this; the 8-byte
`str` variant survived until ml1301 removed the stack dependency entirely.

So the entire `SpillStaticRegs` / `gregs[RSP]=0` line of reasoning -- ml1288 through ml1299 --
was chasing damage produced by the diagnostic itself. `patched=0 already_ok=17` was the real
answer all along: the emitter was always correct.

### ml1302: the gate now reports once

295,583 `write(2)` calls in four minutes, and 5.9 MB of log. A syscall in the path of every JIT
entry can turn a slow load into a stalled one, so the gate reports the first entry and then
costs three instructions. `x9` (the target the dispatcher asked for) is recorded too.

### Current frontier: `Loading Steam...`

`Steam` is where it stops now. Mapped and running at that point: `steamclient64.dll`,
`tier0_s64.dll`, and an `IPC:CSteamEngine` thread. The engine thread samples at 0% CPU in a
wait state, and `enter_jit` stops being entered, so the next investigation is what that thread
is waiting on -- not FEX, and not the dock.
## ml1302 run: dock clean, Steam reached, then backgrounded

The one-shot gate did its job — 1 line instead of 295,583, and a 10k-line log instead of 613k:

```
[build-id] rev=ml1302 compiled Nov 18 2026 19:44:11
[jit-gate] 0
BUS/SEGV: none
```

`dockhost.exe` completed and the screen advanced to `Loading Steam...`. **The dock stage is no
longer the blocker.**

### What ended the session

Not a crash. Madeira's own summary says *"up to when Madeira went to the background"*, and the
log agrees:

```
19:46:48  [bg-run] keeping Madeira running in the background for: game
          (game 10 min, downloads 60 min, CPU held under 50% of one core)
```

So a run that looks stuck at `Loading Steam... 11s` may simply be **backgrounded**: iOS
suspends it, the log stops, and `enter_jit` stops being entered. Check for that line before
reading a stall as a hang.

`steamerrorreporter64.exe` was spawned and then `[proc-gate] REFUSING spawn … (steamerrorreporter
gate)` — deliberate, so Steam's error dialog cannot cover the screen. It is a symptom worth
noting, not the cause of the stop.

### Where Steam got to

`Steam/logs/connection_log.txt`, `configstore_log.txt` and `appinfo_log.txt` were all written
at 19:46:

```
[2026-11-18 19:46:27] Client version: no bootstrapper found
[2026-11-18 19:46:27] Loaded store 'install' from config\config.vdf successfully
[2026-11-18 19:46:27] Connectivity test: Starting test, fetching 'http://test.steampowered.com/204'
```

and then nothing — the connectivity fetch never completed, because the session was backgrounded
21 seconds later. For contrast, the **17 Nov 21:02 session did log on successfully**
(`Logged On`, `U:1:1189646074`), so the Steam login path has worked before and is not the thing
to fix first.

### Memory is near the ceiling and worth watching

```
[footprint] phys=1575 MB (peak 1581) internal=1568 MB
[jit-pool] used=0x9bcc000/0x34000000          (156 MB of 832 MB)
[no-footprint] pool-RW-alias: ALL 4 variants refused — pool stays jetsam-counted
```

The pool is not the bulk of it (156 MB used); the ~1.5 GB is guest memory. But the exemption
still does not apply: every variant returned `ownership failed kr=4`, and the `plain` variants
report `entry covers only 16384 of 554762240 bytes (partial)` — a 16 KB entry for a 529 MB
region, which is the real reason ownership is rejected. `kr=4` is the consequence, not the
cause. If the dock/Steam stages start getting killed rather than backgrounded, fix the partial
entry first.
## The dock works end to end (ml1302, 18 Nov 19:57)

The stage this document opened on -- `dockhost.exe` dying in `DllMain` and the UI hanging on
"Still starting Madeira Dock…" forever -- is finished. The same day's later run:

```
[dock-report] session-requested-app-entitled=1
[dock-report] session-requested-app-listed=1
[dock-report] session-subscription-count=490
[dock-offline] Valve's client can log this account on offline: saved
[dock-report] launch-client-error=0
[dock-report] session-auth-test-result=0
[dock-report] probe-result=0
[dock-report] shutdown-complete=1
[madeira-dock] host finished (result 0)
```

and then `forzahorizon6.exe` is created, mapped into the pool (`0x70732c0000+0xb3c0000`), loads
85 modules, installs its own unhandled-exception filter, and starts executing. The screen passes
`Loading Steam...` and the game runs its own code.

`Madeira Dock stopped / exited before a game window appeared` is a consequence of what follows,
not a dock failure: the dock returned 0 (success) and the game died before presenting a window.

### What stops the game: Denuvo never decrypts

```
[exc] ml811 code=c000001d addr=000000707863099C        (STATUS_ILLEGAL_INSTRUCTION)
[ud-decrypt] EC handler declined at 000000707863099C: BYTES UNCHANGED (eae96be61448897c)
wine: Unhandled illegal instruction at address 000000707863099C
```

The runtime bytes are **byte-identical to the on-disk image** for that RVA:

```
RVA 0x537099c, .text, file offset 0x536ff9c
on disk : eae96be61448897c 241055488bec4883
in memory: eae96be61448897c ...
region entropy 7.82 bits/byte (Denuvo-encrypted section)
```

So the page was never decrypted. The protection declined to decrypt its own code, the game
executed ciphertext, took an illegal-instruction fault with no valid x64 text window to unwind
through (`[guest-insn] no registered x64 text window`), and terminated with `0xc000001d`. No
missing Windows API accounts for it -- the surrounding `fixme:` lines are unrelated stubs.

This is not an emulation defect in the dock, FEX's dispatcher, or the memory manager. It is the
title's own anti-tamper refusing to run in this environment, and it is a licensing/DRM boundary
rather than a bug to engineer around.

### So the honest status

Everything Madeira owns in this path now works: dock, service manager, Steam launch, PE loader,
ARM64EC emulation, and the pool. What remains is outside the emulator.
## The delivery bug behind "best-effort": native SP is not the guest SP (ml1304)

`[mach-deliver]` picks the faulting thread's TEB by testing whether the faulting SP
lies inside that TEB's stack. That test was written for faults in **native** code,
where the ARM64 SP is the thread's stack. FH6's fault comes from FEX's translated
x86, where the ARM64 SP is the **JIT's** stack; FEX keeps the guest's RSP in its
CpuStateFrame (x28: `+0x18` RIP, `+0x40` RSP — what `[rsp-trunc]` already reads).

The two are wildly different, and the native one is not even plausible:

```
[rsp-trunc]    guest_rip=0x707b5f099c  rsp=0x7081e3fe08   <- inside the TEB stack
[guest-state]  rsp=0x7081e3fe08 rbp=0x7081e3fe60
[mach-deliver] sp=0x71f29f0000                            <- native, outside it
```

`0x71f29f0000` is the **load base of `kernelbase.dll`** in that session
(`[jit-pool] image 0x71f29f0000+0x2f0000 (kernelbase.dll)`). In the previous session
the same field read `0x71f29b0000`, which was kernelbase's base *there*. A module
base, not a stack: so no containment test could ever pass.

Consequences were all in the delivery, not in emulation:

- the TEB was chosen by the ml378 "best-effort" path instead of by containment;
- the frame was placed at `SP_sig(&uc) & ~15`, i.e. at a module base;
- `save_context` wrote that value into `CONTEXT.Sp`, so **the game's own handler ran
  with `Rsp` = a module base** rather than the guest's stack, then declined.

ml1304 reads the guest RSP out of the CpuStateFrame and adopts it when the native SP
is outside the thread's stack and the guest's is inside it. This is safe because the
delivery overwrites SP with the exception frame regardless (`SP_sig(&uc) = frame_addr`),
so the value only feeds frame placement and the handler's `CONTEXT.Rsp` — precisely
the two things that were wrong.

## The cheaper lever this turned up: export-name hashing

`tools/build/package-ipa.sh` already carries the note that settles the shape of this
bug:

> FH6 hashes kernel32 export names for `wine_get_unix_file_name`. Windows does not
> export it; leaving the Wine name makes the game **skip decrypt VEH setup**.

The run reports the same thing from the other side:

```
[wine-export] ... census via=empty-veh mods=85 unix-hits=0 other-wine=19
[wine-export] ... census via=ntdll-data-exec ... other-wine=19
```

`via=empty-veh` is the census firing with **no decrypt VEH installed**, and 19
Wine-identifying exports were still visible to the guest. If the gate is export-name
hashing, then a faithful Windows ABI surface — hiding names Windows does not have —
is what lets the protection take its normal path, and it needs no app rebuild: those
are PE exports in the pushed DLLs.

> **CORRECTED 2026-11-21 00:30 — the opposite was measured.** Hiding
> `wine_get_unix_file_name` is what *kept* the decrypt VEH from being installed at
> all: with the name hidden `[veh-add]` printed zero lines and the chain was empty,
> and with the name present the protector registered `0x1453CD858` on the first
> launch. Both working references are Wine and both export it. The rename is now
> opt-in (`MADEIRA_HIDE_WINE_EXPORTS=1`), and "hide more Wine names" is not a
> direction to pursue. See the 2026-11-21 00:30 section at the end of this file.
## The export-name check, recovered exactly (and closed)

`tools/wcp/hide-wine-exports.py` described the check as "FNV-1a's every loaded
module's export names and looks for `0xb2dc38a8e4baecd`". The first half is right and
the constant is real, but the function is not standard FNV-1a 64: FNV-1a 64 of
`wine_get_unix_file_name` is `0x1bdc07c70c6e46ad`, not that constant. Anyone trying to
re-derive the check from that description will conclude the premise is wrong.

It is an FNV-1a with **32-bit constants in a 64-bit accumulator**, over the
**lowercased** name, stopping at NUL or non-ASCII:

```
mov    r13d, 0x811c9dc5
loop:
  movsx  edi, byte [rbx]        ; inc rbx
  cmp    dil, 0x7f ; ja  bail    ; non-ASCII ends the string
  test   dil, dil  ; je  end     ; NUL ends it
  or     edx, 0x20               ; A-Z -> a-z, other bytes unchanged
  xor    rdx, rsi
  imul   rsi, rdx, 0x01000193    ; h = (h ^ c) * 0x01000193
  cmp    rsi, r14
```

at RVA `0x53e30a2`..`0x53e3142`, inside the VEH at `0x53D9270`. With that function
`wine_get_unix_file_name` hashes to `0xb2dc38a8e4baecd` exactly, so the rename to
`xine_get_unix_file_name` (hash `0x6a3373b64979fc54`) does defeat this check -- and the
run agrees: `unix-hits=0`.

### Nothing left to hide

Two more 60-bit constants sit in the same function with the same shape
(`0x0103832b93855b60` at RVA `0x53E0E66`, `0x0ed0cce49a3270ac` at RVA `0x53E1885`), so
the check exists in three copies. Hashing **every export name of every bundled DLL**
(182,299 names across `arm64ec-windows`, `aarch64-windows`, `i386-windows`,
`syswow64`) against all three constants yields **no match at all** -- including no
match for `wine_get_unix_file_name`, which we had already renamed.

So the export-name gate is satisfied, and the `other-wine=19` count in the log is our
own census, not a list the protection compares against. Hiding the remaining 19 names
would have bought nothing; `wine_get_version` correctly stays because FEX resolves it.

Note for the next rebuild: `build/wine-pe/build-ntdll.sh` produces an **unrenamed**
ntdll, and the rename is applied afterwards by `tools/build/package-ipa.sh`. Shipping a
rebuilt ntdll without re-running `hide-wine-exports.py` silently restores the trigger.
## ml1304 measured: delivery was not the cause

The ml1304 adoption fires exactly as intended, so the mechanism is verified:

```
[mach-deliver] rev=ml1304 adopted guest rsp=0x706dc3fe08 (native sp=0x71f2f90000 is outside this stack) teb=0x706a4e0000
[unwind-root] ACCEPTING terminal root frame 706dc40000 (== stack hi)
```

`BEST-EFFORT` no longer appears at all, and the terminal root frame is now the
guest's own stack top rather than a module base. So the faulting thread is delivered
with `CONTEXT.Rsp` pointing where the guest's RSP actually was.

**The protection still declines**, at the same RVA (`0x537099c`):

```
[entry-invalid] bytes=ea e9 6b e6 14 48 89 7c 24 10 55 48 8b ec 48 83
[ud-decrypt] EC handler declined: BYTES UNCHANGED
```

Hypothesis falsified: exception delivery was not why the protector declines. That is a
clean negative and it removes the whole delivery thread from the search.

### Two corrections to earlier readings of this log

- **The Steam logon gap is not a regression.** It is 151 seconds in all three builds:

  ```
  L9 (ml1302): 19:54:41 -> 19:57:12 = 151s
  M3 (ml1303): 20:10:33 -> 20:13:04 = 151s
  P6 (ml1304): 20:54:39 -> 20:57:10 = 151s
  ```

  An earlier note in this session claimed the first run did this in 7 seconds; that
  compared `load-client-error` to `probe-result`, a window that starts *after* the
  logon. The 151 seconds is constant and predates every Madeira change in this session.
- **The game's load base varies.** This run it loaded at its preferred base
  `0x140000000` (`forzahorizon6.exe+0x537099c`); earlier runs had it relocated to
  `0x7076280000` (`+0x537099c`). Same RVA, same ciphertext, so the base is not the
  variable that decides decryption.

### The export gate is confirmed satisfied, not merely assumed

The VEH's check is FNV-1a over lowercased export names with 32-bit constants (see the
section above). Hashing every export name of every bundled DLL -- 182,299 names -- and
also the obvious module names (`kernel32.dll`, `ntdll.dll`, ...) against all three
constants it carries yields **no match**. Whatever the remaining two constants target,
it is not a name we currently export, so hiding the 19 visible `__wine_*` names cannot
change this decision.

### Where this leaves the investigation

Both of the session's leading hypotheses are now falsified: the export-name gate is
satisfied, and exception delivery is correct. The protector declines to decrypt for a
reason not yet identified, and nothing about the dock, the loader, FEX dispatch, the
JIT pool, thread setup, or exception delivery is implicated any more. Finding it means
working backwards through the protector's own initialisation, which is open-ended.

### The decryptor is not exception-based, and the fault is damage (2026-11-18)

Reading the protector's own initialiser settled the mechanism question, and it is not
the one the earlier notes assumed.

`forzahorizon6.exe` imports **no** exception-registration API. Its whole ntdll import
list is two functions, `RtlCaptureContext` and `RtlGetDeviceFamilyInfoEnum`, both of
which bind correctly (`[game-iat] ml1305`: `RtlCaptureContext=0x71F3940A70`). It also
carries no `RtlAddVectoredExceptionHandler`, `NtSetInformationProcess`,
`NtCreateThreadEx` or `NtProtectVirtualMemory` **string**, so it cannot reach them by
`GetProcAddress` either -- verified present in the same binary as a control. The
`[veh-add]` probe never fires. There is therefore no decryptor to register: the
"the protection declined the #UD" model cannot be right, because nothing in this
process is capable of handling one.

The faulting bytes confirm it. Only the first **five** bytes are stub, and everything
after them is an intact MSVC prologue with a `/GS` cookie:

```
0x537099c: ea e9 6b e6 14 | 48 89 7c 24 10  mov [rsp+10],rdi
                          55                push rbp
                          48 8b ec          mov rbp,rsp
                          48 83 ec 60       sub rsp,60
                          48 8b 05 ...      mov rax,[__security_cookie]
                          48 33 c4          xor rax,rsp
```

Those five bytes are damage, not work in progress.

### The initialiser runs, finds its arena, and registers nothing

`[dec-map] init-exit` (ml1306) reads the constructor's teardown byte at
`image+0xab88148`. It reports `flag=01` and `arena base=0x70742E0000`: the constructor
ran, allocated its 16 MB+64 KB arena, and recorded it at `ctx+0x98`. Both of its
function maps are still empty (`isnil=01`, `nodes=0`) and neither contains the faulting
RIP. Note that `r15` is a scratch register in that function (`mov r15d,1` happens early,
right after `call 0x535ae50`), so `flag=01` identifies the path taken and is **not** a
failure verdict -- it must not be read as one.

The arena hunt is explicit in the code: `0x53cb278` sets `0x1001000`, `0x53cb293`
calls VirtualAlloc(hint, 16 MB, MEM_COMMIT|MEM_RESERVE, PAGE_EXECUTE_READWRITE), and
`0x53cb2a5` bumps the hint and retries on NULL. iOS answers `KERN_NO_SPACE` for every
hint that collides, which is why the run logs 28,416 `[alloc-fail] STAGE=fixed-map
err=3` lines before one succeeds.

### Falsified this round, so they are not retried

| Suspect | Evidence |
|---|---|
| Import thunk prologues (the `0001` cause) | 0 bare `ff 25` thunks among all 592 imported functions; 164 hotpatch, 428 normal |
| `imagehlp.dll`'s 69 bare exports | the game imports only `MapAndLoad`/`UnMapAndLoad`, both genuine `48 8b c4` prologues |
| Wine-only export names | 0 matches, unchanged |
| ntdll import binding | both slots hold real ntdll addresses |
| Wine detection inside the protector | `[dec-map] wine-flag value=00` — **SUPERSEDED 2026-11-19, this is wrong**: the protector resolves `wine_get_unix_file_name` by FNV-1a over export names and branches on the result. It does detect Wine. See the 2026-11-19 section; it is still *not* the cause, because DroidDeck is Wine and takes the same branch |
| Arena granted as `rw-` instead of `rwx` | `MADEIRA_GUEST_RWX_DATA=0` honours EXEC; maps byte-identical |
| x64 debug registers (`Dr7`) | no VEH exists in this process to consult them |
| our own IAT sync / re-healing | last `[iat-sync]` line predates the game's load |
| the DroidDeck FEX binary, dropped in | hangs: it is built for Linux `mmap`/4 KB pages, not Mach/16 KB |

### Consequence for the next attempt

The remaining hypothesis is that an anti-tamper check fires *before* the stub is
repaired, so the stub is never restored. Because of the above, the check cannot be
about exception handling, imports or arena protection. It has to be found by reading
the initialiser (`0x53cadac`, with the real setup call at `0x53cae94` -> `0x535ae50`)
rather than by instrumenting the emulator, which has now been ruled out as the cause
several times over.

### The FEX_* environment is not the regression (2026-11-18, 22:44 run)

Commit `aa06cce` recorded a controlled comparison on 15 Nov: the 11:04 session had no
`env.FEX_*` lines and produced zero `c0000` faults, decrypted its prologues and stayed
up 99 s, while the 11:37 session -- the same launch plus a FEX preset -- brought the
permanent `#UD` at `forzahorizon6.exe+0x537099C` back. On that basis the preset was
removed, and later work reintroduced `FEX_*` lines anyway.

`tools/wcp/fh6-fex-env.json` was therefore emptied of all twelve `FEX_*` entries,
leaving only `PROTON_NO_NTSYNC`, `PROTON_NO_ESYNC`, `WINE_FAST_YIELD`,
`VKD3D_FEATURE_LEVEL` and `VKD3D_SHADER_MODEL`. The device's `state.json` was read back
to confirm the keys were gone (`FEX_* present: []`), so the component's `applyEnvironment`
is known to have applied the empty set.

The launch reproduced the failure exactly:

```
[dec-map] code=c000001d rip=000000014537099C ... Dr7=0 EFlags=00000242
[dec-map] wine-flag ... value=00
[dec-map] init-exit flag=01
[dec-map] arena base=00000070732E0000
[dec-map] obj/isnil=01, root/isnil=01, nodes=0
[ud-stub] c000001d at 000000014537099C is not UD2 (opcode eae9)
[veh-chain] ml1311 EMPTY -- 0 handler(s)
```

The fault is byte-identical to every run before the change, within one second of the
module loading. **The environment was not the difference.** Either the 15 Nov
observation had another cause, or a platform change since then re-broke what the
environment merely coincided with. Either way the `FEX_*` preset is not the lever, and
the emptied `fh6-fex-env.json` is retained only because it is the configuration that
was measured to work, not because it fixes anything.

Note for the next reader: `init-exit flag=01` does **not** mean "a check rejected us".
`r15` is scratch in that function and `mov r15d,1` executes at `0x53cae99`, immediately
after `call 0x535ae50`, long before any teardown. The byte only shows the constructor
passed that point.

### The arena is followed immediately by the fatal call, and no VEH can exist (2026-11-18)

Two facts from the 22:44 run close off the "the decryptor declines the #UD" model for
good, and point somewhere else.

First, the binary cannot register a vectored handler under **any** name. Checked as raw
byte strings in `forzahorizon6.exe`: `RtlAddVectoredExceptionHandler`,
`AddVectoredExceptionHandler` (the kernel32/kernelbase alias), `RemoveVectored*` and
`RtlInstallFunctionTableCallback` are all **absent**, as are
`NtSetInformationThread`, `NtQueryInformationProcess` and `NtSetInformationProcess`.
`SetUnhandledExceptionFilter`, `IsDebuggerPresent`, `OutputDebugString` and
`CreateToolhelp32Snapshot` are present. So there is no registration API it could reach
statically or by `GetProcAddress`, and a handler therefore cannot be installed *at all*
in this process -- the `[veh-chain] EMPTY` line is not a failure to install, it is the
only possible state.

Second, ordering. The protector's initialiser walks 28,416 rejected hints (~1.07 GB of
walk per logged batch, `KERN_NO_SPACE` each time) and then succeeds:

```
[valloc] base=0x70732e0000 size=0x1004000 type=0x3000 prot=0x40 tid=00f0 | req_hint=0x70732e3000
ILL at pc=0x12bdb44e8   (L1 entry: host=0x12c338954 guest=0x14537099c)
```

The **very next** protected activity after the arena appears is a call into
`image+0x537099c`, and `pWow64PrepareForException` reports the bytes there as
`eae96be61448897c` -- still ciphertext. Nothing decrypted on the way in.

Together: the protector allocates its arena, calls protected code, and never decrypted
it. That is not an exception-handling bug in Wine, FEX or the KiUser path; those are
being exercised correctly, on a fault that should never have been reachable. The
decryption step between "arena allocated" and "first protected call" is what is missing,
and it is a decision made inside the protector.

The strongest remaining platform-fidelity suspect is the hint walk itself: on Windows
that loop would succeed almost immediately, and here it rejects 28,416 consecutive
hints before finding 16 MB. Whether the protector derives anything from where the arena
lands is not yet known, but it is the one input that is wildly unlike Windows.

### The 28,416 failed hints are normal Mach behaviour, not a Madeira bug (2026-11-18)

The fragmented address space looked like the most Windows-unlike input in the trace, so it
was measured directly on this Mac, which has the same 16 KB page size as the phone:

```
host page size = 16384 (0x4000)
VM_FLAGS_FIXED  0x110000000  -> kr=0 ok
VM_FLAGS_FIXED  0x140000000  -> kr=0 ok
VM_FLAGS_FIXED  0x180000000  -> kr=3 KERN_NO_SPACE
VM_FLAGS_FIXED  0x200000000  -> kr=3 KERN_NO_SPACE
VM_FLAGS_FIXED  0x300000000  -> kr=3 KERN_NO_SPACE
VM_FLAGS_FIXED  0x600000000  -> kr=3 KERN_NO_SPACE
VM_FLAGS_FIXED  0x7c00000000 -> kr=0 ok
```

Every one of those rejected ranges is completely unoccupied, and
`VM_FLAGS_FIXED|VM_FLAGS_OVERWRITE` succeeds at all of them. So XNU refuses fixed mappings
across most of the address space on principle, and only a few bands are mapable. The
protector's walk from ~5 GB upward is therefore doing exactly the right thing, and the
platform's refusal pattern -- not a defect in `virtual_ios.c` -- is why it needs tens of
thousands of attempts before it lands on a usable band.

Two conclusions:

- The hint walk is **not** the discriminator. It should not be chased further, and
  `VirtualAlloc` must not be changed to "succeed at some other address" to shorten it: on
  Windows a hinted `MEM_RESERVE` that is unavailable fails, and pretending otherwise would
  be a lie the protector could notice.
- What the protector does next is unaffected by how long the walk took, as far as anything
  observed here can tell.

> **Revised 2026-11-19.** The measurement below is right, the mechanism stated for it is
> not: the refusing bands are *occupied* — a 1.8 GB and a 55 GB read-only system
> reservation (`tag=32`), plus our own JIT pool immediately above the image and our RW
> pool near the end of the walk. `0x70512c0000` accepts a plain fixed map; `0x180000000`
> does not. So the space is not "refused on principle", and a large share of the walk is a
> layout difference we create. The conclusion `VirtualAlloc` must not be changed still
> holds. See the 2026-11-19 section.

This also removes the last mechanism-level hypothesis that could be tested without reading
the protector. What remains is the protector's own decision, between a successful arena
allocation and its first call into protected code -- and that is a decision made inside
anti-tamper code, not in the platform shim.

### The zero-code call trace that has not been tried (2026-11-18)

The next-measurement section above says the initialiser has to be read. Before that, there is
a cheaper instrument that requires no build at all: Wine's own debug channels. A `.wcp`
component already carries environment into the launch (`[wcp]` / `applyEnvironment`), so
`WINEDEBUG` can be set per-component. The launch currently sets `WINEDEBUG=-all`; a run with

```
WINEDEBUG=+syscall
```

would log every syscall the game thread makes between module load and the fault, and

```
WINEDEBUG=+relay=forzahorizon6
```

would log every imported call it makes. Either narrows "what did the protector ask the OS"
to a list, in one relaunch, with no rebuild and no new probe.

Two caveats, both to be established rather than assumed: `relay` needs the channel compiled
into this Wine, and the volume can be enormous — the fault arrives about a second after the
module loads, but that second contains thousands of calls. Start with `+syscall` alone, and
only for the window after `[steam-start]`.

### Both caveats were then checked in the tree (2026-11-19), so this is ready to run

`+syscall` **is** live on the ARM64EC path, which was the real risk — the hook could have
existed only for the x86 and 32-bit ARM signal paths:

| What has to be true | Where it is |
|---|---|
| The channel exists and its TRACE is not compiled out | `wine/dlls/ntdll/unix/syscall.c:40`, `trace_syscall` / `trace_sysret` at `:294` and `:310` |
| The iOS signal path calls it | `build/ntdll-unix/signal_arm64_ios.c:17577`, `:17694` (`ldr w11, [x18, #0x380]` → `trace_syscall`) |
| Every thread enables it from `WINEDEBUG` | `build/ntdll-unix/thread_ios.c:1602` and `server_ios.c:6710`: `thread_data->syscall_trace = TRACE_ON(syscall)` |

So a run with `WINEDEBUG=+syscall` will produce `SysCall  NtAllocateVirtualMemory(...)` /
`SysRet   ... retval=...` lines from the game thread. `+relay` is a different matter: it
needs the module's spec built with relay support, which has not been checked, and it would
also fire for every import of every DLL.

**The volume control is the log throttle, not the channel.** iOS groups debug lines by their
first 96 characters with digits/hex folded and drops a group past `MADEIRA_LOG_THROTTLE`
lines in 10 s (default 1000) —
`build/ntdll-unix/loader_ios.c`, `[log-throttle]`. Syscall lines fold to one group per
syscall name, so a hot syscall is exactly what gets truncated. For this experiment set

```
env.WINEDEBUG = +syscall
env.MADEIRA_LOG_THROTTLE = 0
```

in `madeira.cfg` (both are plain `env.NAME = value` lines read before the loader starts), or
the same two keys in a component's `environment`. `0` keeps every line; expect a large log
and relaunch afterwards without it.

`tools/fh6-trace.sh` does that edit on the device and is the way to run this:

```
tools/fh6-trace.sh on      # save any existing WINEDEBUG, write the two lines, read back
tools/fh6-trace.sh show    # what the device actually has right now
tools/fh6-trace.sh off     # remove them and restore the user's own WINEDEBUG
```

It saves a pre-existing `env.WINEDEBUG` to a sidecar before replacing it, because deleting
someone's `err+all,fixme-d3dcompiler` on the way out would change every later run silently.
`tests/host/check-fh6-trace.py` exercises the transform on local files, including that
restore and the `env.WINEDEBUGLOG`-is-not-`env.WINEDEBUG` case.

Two ordering facts that make this actually work, both verified, because either could have
silently defeated the run:

- The bridge sets its own `WINEDEBUG` default at `WineProcessBridge.m:1704`
  (`err+all,err-virtual,fixme-d3dcompiler`) with `overwrite=1`, but the `env.*` lines are
  exported **after** it and also use `overwrite=1`, so the config wins. A default set last
  would have made this experiment produce nothing while looking like a negative result.
- `MADEIRA_ENV_LOCKED` is opt-in and empty by default (`madeira_env_is_locked`,
  `:410`), so `WINEDEBUG` is not among anything a host blocks unless it asks.

`MADEIRA_DEBUG_VERBOSE=1` is the shortcut: `:1687` already includes `trace+syscall` in that
preset. It also turns on `trace+file`, `trace+process`, `trace+loaddll`, `trace+loadorder`,
`trace+win`, `trace+user32`, `fixme+all` and `warn+module`/`warn+file` — useful together if
the question is "what did it do at all", too noisy if the question is only the syscall list.

Why this ordering matters: the whole point is to learn what the protector asks the OS after
the arena is granted and before the undecrypted call. That is one relaunch, and the answer
is a list.


## Platform change, 2026-11-19: ntdll iteration no longer needs an app rebuild

The iteration loop for this investigation was asymmetric in the worst possible place. Every
probe that produced evidence here — `[dec-map]`, `[game-iat]`, `[ud-stub]`, `[ki-path]` —
lives in `wine/dlls/ntdll/`, which is the PE half of ntdll. A `.wcp` maps files to
`system32` and ntdll was not resolved through the prefix, so the loader always took the
bundle's `arm64ec-windows/ntdll.dll`. That meant each probe needed a rebuild and a full
reinstall, and `486d167` had already burned a dozen builds on a stale loader before that was
noticed.

`ios_prefix_ntdll()` in `build/ntdll-unix/loader_ios.c` now makes the session and its
ARM64EC child prefer `<prefix>/drive_c/windows/system32/ntdll.dll`, falling back to the
bundle. The bridge symlinks that prefix file to the bundle at every session start, so by
default the same bytes are mapped — the two cases only differ when something replaced the
file on purpose, which a `.wcp` can now do.

Two consequences for this document's method:

- The `+syscall` / `+relay` experiment below now needs only an environment change (already
  a component field), and any follow-up probe in `wine/dlls/ntdll/` is one package push.
- `[ntdll-src]` in the session log states which ntdll loaded. Read it before interpreting any
  probe output: the failure mode this replaces was a probe that never ran being read as a
  negative result.
- The unix half (`build/ntdll-unix/*.c`) is still statically linked and still needs a rebuild.
  Do not mistake the two halves.

## 2026-11-19 — the static read, done locally, and the slowness theory falsified

`Reference/forzahorizon6.exe` is in the working tree (gitignored, 184 MB) and is the
**same build** the device faulted on: `sha256 b8c18ec8…`, and file offset
`0x536ff9c` (= rva `0x537099c`) holds `eae96be61448897c`, byte-identical to what
`pWow64PrepareForException` reported at fault time. So the "the initialiser has to be
read" step no longer needs a device, and everything below is reproducible:
`tools/pe/find-protected-entry-refs.py`, `tools/pe/disasm-pe.py`,
`tests/host/check-fh6-refs.py` (which SKIPs when the binary is absent).

### 1. The protected entry has exactly one static caller

Scanning `.text` for `E8`/`E9` rel32 targets, 8-byte absolute values and RIP-relative
references finds **one** reference to `0x537099c`, and it is a call:

```
0x536d6b4  sub rsp, 0x28
0x536d6b8  cmp byte ptr [rip+0x581aa56], 0     ; guard at rva 0xab88115
0x536d6bf  jne 0x14536d6f6                     ; already done -> return
0x536d6c1  mov byte ptr [rip+0x581aa4d], 1     ; the SAME byte (verified, not assumed)
0x536d6c8  mov ecx, 0x18
0x536d6cd  call 0x1454f24e4                    ; operator new(0x18)
0x536d6d7  test rax, rax
0x536d6da  je   0x14536d6f1                    ; alloc failed -> skip to the protected call
0x536d6e1  movups [rax], xmm0 / mov [rax+0x10], rcx
0x536d6eb  call 0x1453cadac                    ; construct the object
0x536d6f1  call 0x14537099c                    ; <-- faults, ciphertext
```

Nothing takes the address of the entry (`0x14537099c` as a qword: zero hits), so there
is no indirect path in. The ordering question therefore has exactly one place to read,
and it is a **one-shot lazy global initialiser** — the guard read and the guard write
resolve to the same single byte, so this is deterministic and not a racy pair of flags.

### 2. CORRECTED: the last call before the fault IS the decryptor, and it runs

An earlier revision of this section said `0x1453cadac` "is not a decrypt helper"
and that its body only sets a frame and stores a vtable, so "no step in between
could write plaintext". **That is wrong**, and it was wrong in the direction that
mattered: it made the container thread look like a side quest.

`0x1453cadac` asks for a **0x1310-byte frame** (`mov eax,0x1310` / `call
__chkstk`) and then does all of the following before it returns, at which point the
very next instruction is the faulting call:

```
0x536d6eb  call 0x1453cadac        ; the initialiser
0x536d6f0  nop
0x536d6f1  call 0x14537099c        ; <-- faults, still ciphertext
```

Inside it, in order:

1. **parses the container** (`0x1455103ac`, the marker scan plus `0x1454fb85c`);
2. looks up **directory entry 2** with `0x145510334(obj, 2, &ptr, &len, &third)`;
3. publishes that entry's first 8 bytes to a global at **rva `0xab88550`**
   (`0x53cbf7b` dereference, `0x53cbf7e` store);
4. looks up entries 4 and 0 — entry 0 decides whether the object survives, and
   entry 4 is a flag the caller tests;
5. enumerates sections with characteristics **`0x60000020`**
   (`CNT_CODE | MEM_EXECUTE | MEM_READ`) via `0x1453dcb24` at `0x53cc10c`.

Step 5 is the point of the whole function: it is selecting executable sections to
decrypt. So the sequence at the fault is not "construct an object, then call
protected code" — it is "**parse the key container, publish the key, find the code
sections, and then fail to have decrypted them**".

The direction of causation therefore reverses. The `#UD` at `0x537099c` is the
**symptom**; the failure of the container parse at the front of this function is the
**cause**. Everything downstream is conditional on it:

* parse fails -> entry lookups return false -> `[rbp+0x2b8]` stays null, so the
  `0x53cbf7e` store never happens and `0xab88550` stays zero;
* entry 0 missing -> `0x53cc015` destroys the object and returns with no table;
* no table -> no section list -> nothing decrypted -> ciphertext at the entry.

`tests/host/check-fh6-decrypt-chain.py` pins every joint of this chain with the
instruction bytes, so the claim cannot drift again.

### CORRECTED: the two parse sites are one parser run twice, and a failure is silent

An earlier revision of this doc described `0x53cbbe8` as "parse #1, a PE section of a
loaded module" and `0x53cbf11` as "parse #2, the file", with the first able to
pre-empt the container. The bytes do not support that framing:

* **both** call sites resolve to the same function, `0x1455103ac` (verified by
  decoding both rel32s, not by eye);
* **both** pass the same object, `rcx = &obj` at `rbp+0x360`;
* **both** take their success branch to the same label, `0x53cbf28`.

So this is one container parser invoked on two different *buffers* — first a
module-resident buffer obtained via `0x1454f6080`, and then, if that yields nothing,
the file at `[rbp+0x970]`. There is no rival parser.

The second correction matters more for diagnosis. A failed **file** parse does not
stop anything:

```
0x53cbf16  test al, al
0x53cbf18  jne  0x1453cbf28      ; success
0x53cbf1a  mov  edx, 0xffffff9d  ; failure: a status code
0x53cbf1f  or   rcx, -1
0x53cbf23  call 0x1454f4818      ; a reporter -- which simply returns
0x53cbf28  ...                   ; execution arrives here either way
```

`0x1454f4818` ends in a plain `ret`, so a failed parse is **completely silent**: no
distinct exception, no different exit code, no log line the fault can be attributed
to. That is the third silent failure in this function, alongside the section-decrypt
`VirtualProtect` skip and the tag rejection, and it closes off "the fault proves the
parse failed" as an inference. Only the state at rva `0xab88550` can tell them apart.

### The call is unconditional, so the decrypt has to be a synchronous side effect

One more joint decides how the whole failure should be read, and it is easy to get
backwards:

```
0x536d6c8  mov  ecx, 0x18
0x536d6cd  call 0x1454f24e4            ; operator new(0x18)
0x536d6d7  test rax, rax
0x536d6da  je   0x14536d6f1            ; <- alloc failed: jump STRAIGHT to the fault
0x536d6eb  call 0x1453cadac            ; the initialiser, whose result is never read
0x536d6f0  nop
0x536d6f1  call 0x14537099c            ; the protected entry
```

`0x1453cadac`'s return value is **never examined**. Both branches converge on
`0x536d6f1`. So the initialiser cannot decline; the call happens either way, and the
only way it can succeed is if the initialiser already published the plaintext
*before returning*. The decryption is a side effect, not a return value.

That has a practical consequence for diagnosis: **a container that fails to decrypt
is indistinguishable, at this call site, from one that was never read.** Both leave
the entry as ciphertext and both produce the identical `#UD`. So the fault tells us
nothing about *why*; it only tells us that nothing was published in time. Any
evidence has to come from inside `0x1453cadac`, which is why the key global at
`0xab88550` is the right thing to read on a device rather than the fault itself.

The initialiser also runs exactly once: the guard byte is read at `0x536d6b8`
(`cmp byte [rip+0x581aa56],0` -> rva `0xab88115`) and written at `0x536d6c1`
(`mov byte [rip+0x581aa4d],1` -> the *same* rva `0xab88115`). Verified by
arithmetic, not assumed.

### What `Fanatec.Devices.bin` actually is, and why it is not device data

The name is misleading and worth settling, because it was tempting to conclude from
it that the container is peripheral support rather than a key store.

The install ships three files with that stem: `Fanatec.Devices.dll` (127,960 bytes),
`Fanatec.Devices.winmd` (4,608 bytes, WinRT metadata for the activatable class
`Fanatec.Devices.FWheel`) and `Fanatec.Devices.bin` (**11,389,071 bytes**). Three
facts rule out the .bin being device data:

1. **The DLL never mentions it.** `strings` on `Fanatec.Devices.dll` finds no
   `.bin` reference at all, so the device component does not open the file.
2. **The sizes are incompatible.** An 11.4 MB registration blob for a wheel driver
   whose implementation is 128 KB is not a shape that exists.
3. **The exe contains no `Fanatec.Devices.bin` literal.** A full-image string scan
   finds `Fanatec.Devices.dll` and `Fanatec.Devices.FWheel` in the embedded WinRT
   activation manifest in `.rsrc`, but no `.bin` path. The path the initialiser
   opens is built at runtime; the file is identified by content, not by name, which
   is exactly why a marker scan over all 2,519 install files is the right discovery
   mechanism and why it returns exactly one hit.

So the container is a payload wearing a device file's name next to a device
component that does not use it. That is consistent with a key store, and it is the
reason the marker — not the filename — is authoritative.

The marker relation was also verified **directly against both shipped files**, not
just from the code. Scanning backwards from `len-0x20` for up to `0x2000` steps, each
file yields exactly one match, at the very end, and it reproduces the documented
numbers:

| | local (3 Nov) | device (28 Sep) |
|---|---|---|
| file size | 11,389,071 | 11,365,102 |
| marker offset `m` | `0xadc7f7` | `0xad6a56` |
| `m[+8]` (length) | `0xadc7ef` = 11,388,911 | `0xad6a4e` = 11,364,942 |
| payload start `(m-8)-m[+8]` | `0x0` | `0x0` |
| decoded size = length - 0x58 | 11,388,823 | 11,364,864 |

Both match `tools/fh6-container-check.py` and the doc's earlier figures, and both
compute a payload start of zero — the container spans the whole file from offset 0.
The two files also share a byte-identical 0x28-byte marker tail, including
`m[+0x10] = 0xfe273a55909090c4`, so the marker is a **format constant**, not
per-file authentication: only `m[+8]` varies, and `m[-8]` is its checksum.

### The patch decryption is an integer-only LCG, and its seed is the KEY

This is the link that was missing between "the initialiser enumerates code sections"
and "the entry stops being ciphertext". It is now decoded, and it is short.
`0x53cc212` looks up **directory entry 3**, loads the multiplier as a literal, and
walks the records:

```
0x53cc22c  mov  edx, 3                       ; directory entry 3
0x53cc238  call 0x145510334                  ; -> pointer, count
0x53cc23d  movabs rbx, 0xda942043da942043    ; MULT, a compile-time literal
```

Per record `r` (0x15 handled at `0x53cc26c`, 0x16 at `0x53cc480`):

| field | meaning |
|---|---|
| `r[+0x30]` | record type, must be `0x15` or `0x16` |
| `r[+0x08]` | length |
| `r[+0x10]` | destination RVA, made absolute by `+ [rva 0xab885f0]` |
| `r[+0x18]` | integrity value, must equal `~r[+0x20]` |
| `r[+0x20]` | the value that is inverted for that comparison |
| `r[+0x31]` | the payload, `length` bytes |

Then:

```
memcpy(module_base + rva, r + 0x31, length)      ; 0x53cc28d
acc = (length ^ KEY) * MULT                      ; 0x53cc2b8 / 0x53cc4b9
for each whole qword of the destination:         ; 0x53cc2d2
    dest ^= acc ; dest += 8 ; acc *= MULT
for each remaining byte:                         ; 0x53cc2ec
    dest ^= acc & 0xff ; acc >>= 8
```

**The three globals are one address**, which is the cleanest possible confirmation
that this is a single mechanism rather than three coincidences:

```
0x53cbf7e  mov [rip+0x57bc5cb], rax   -> rva 0xab88550   stores directory entry 2
0x53cc2b8  xor rax, [rip+0x57bc291]   -> rva 0xab88550   seed for type 0x15
0x53cc4b9  xor rax, [rip+0x57bc090]   -> rva 0xab88550   seed for type 0x16
```

So the `KEY` published from directory entry 2 **is** the patch-decryption key. The
model that had to be inferred from structure is now an equation:
`plaintext = record_data XOR LCG(length ^ KEY)`, and the only unknown left is the
container contents.

Two consequences, both important:

1. **This is platform-independent arithmetic.** 64-bit multiply, xor, shift, and a
   `memcpy`. No AES, no dispatch, no protection subtlety in the keystream. Given the
   same record data the phone and Windows produce identical bytes, so this step
   cannot fail because of an emulated instruction or a CPU-feature difference.
2. **The on-disk `.text` bytes are a tripwire, not ciphertext.** `memcpy` runs
   before the XOR, so the record data replaces whatever was at the destination. The
   `ea e9 6b e6 14` at the faulting entry is never decrypted; it is overwritten.
   Testing `LCG(on_disk_stub, len)` and expecting a prologue is a category error.
   It was made once here and is now pinned as a test so it is not made again — and
   the prologue the earlier revision quoted (`48 89 7c 24 10`) is simply the
   *untouched original bytes at +5*, which the 5-byte tripwire displaces.

`tools/fh6-patch-decrypt.py` implements the loop exactly and validates 25 of its own
properties, including the three-site identity, that the seed mixes in the length (so
a stream is not a prefix of a longer one), and that the cipher round-trips.
`tests/host/check-fh6-patch-decrypt.py` pins the record layout and the loop against
the instruction bytes.

### The complete chain, and what it means for the fault

Putting the three sections above together, the failure is not mysterious any more:

```
Fanatec.Devices.bin
   -> marker scan (0x1455103ac), Salsa20 body decode (0x1454fb85c)
   -> directory table (payload base = table+0x308)
        entry 0 : gate -- if missing, the object is destroyed at 0x53cc015
        entry 2 : first qword -> global rva 0xab88550  = KEY
        entry 3 : patch records
   -> for each record: memcpy(base+rva) + LCG(length ^ KEY, MULT)
   -> the 0xEA 0xE9 tripwires in .text are replaced by real code
   -> 0x536d6f1 calls 0x537099c, which now executes
```

Every step is integer-only and driven by file bytes. There is no step here that can
differ between Android and iOS *given the same inputs*. That narrows the remaining
causes to the ones that are about inputs and reachability rather than arithmetic:

* the container is not reached, or not reached with the file's real bytes;
* **parse #1 (`0x53cbbe8`) succeeds first and pre-empts the file entirely**;
* the destination pages are not writable when the `memcpy` and `xor` run
  (`0x53cc28d` writes to `module_base + rva` with no `VirtualProtect` of its own).

The third is the one that looks most like a platform-fidelity bug and is the next
thing to check, because it is the only step whose success depends on our memory
protection semantics rather than on arithmetic.

**Corrected while checking it:** an earlier working note in this session claimed the
gadget write at `0x53cafe7` "runs even when VirtualProtect fails". That is backwards,
and the code is worth stating correctly because it decides whether a protection
failure is silent. `0x1454f6530` converts an NTSTATUS with `setns`
(`0x54f6568`: `test eax,eax` / `setns cl` / `mov eax,ecx`), so it returns **1 on
success**, matching the note at `0x1453caf8e` above. The sequence is therefore:

```
0x53cafa4  ebx = 3                     ; three attempts
0x53cafae  sub rbx, 1
0x53cafc9  call protect(rva, 0x2000, 0x40, &old)
0x53cafce  test eax, eax
0x53cafd0  jne  0x53cafe2              ; SUCCESS jumps straight to the write
0x53cafd2  flush instruction cache     ; only reached on FAILURE
0x53cafda  if (rbx > 0) retry
0x53cafdf  sub rbx, 1                  ; exhausted -> rbx = -1
0x53cafe2  if (rbx <= 0) skip the write
0x53cafe7  mov [page], gadget          ; the decrypt-map pointer
```

So the write is gated on the protect **succeeding**: a failure is retried three times
and then the patch is *skipped*, and the instruction cache is never flushed for it.
If our `NtProtectVirtualMemory` returns a failure for these pages, the protector
silently does nothing and the entry stays ciphertext — which would look exactly like
the `#UD` we have. That makes "does our protect succeed at these addresses" the
sharpest remaining device question, and it is answerable by logging the return value
at `0x53cafd0` rather than by inferring from the fault.

### The decoder is `0x1454fb85c`, and its entire key schedule comes from the file

The `.pdata` entry for the call site names the real decoder: **`0x1454fb85c`**, 340
bytes, and it is entirely self-contained. Reading it whole settles the key question
that blocked an offline decryption:

```
0x54fb89d  cmp  r8, 0x59                 ; <-- refuse under 0x59 bytes
0x54fb8b0  mov  rdx, [rcx+0x5b0]         ; the per-object cipher context
0x54fb8be  call 0x1454f8630              ; copy it into this frame
0x54fb8e0  call memset(rsp+0x41, 0, 0x59f)
0x54fb8e5  movups [rbp+0x160], [rbx]        ;  buf[0x00:0x10]
0x54fb8ef  movups [rbp+0x170], [rbx+0x10]   ;  buf[0x10:0x20]
0x54fb8fa  movups [rbp+0x140], [rbx+0x20]   ;  buf[0x20:0x30]
0x54fb905  movups [rbp+0x150], [rbx+0x30]   ;  buf[0x30:0x40]
0x54fb91f  call 0x1454fb640              ; init #1, rsi = rsp+0x40
0x54fb935  call 0x1454fb708              ; init #2, rdx = rbp+0x140
0x54fb941  lea  r8, [r14-0x40]           ; ct_len  <-- fourth witness
0x54fb945  lea  rdx, [rbx+0x40]          ; ct      <-- the 0x40 skip
0x54fb95f  call 0x1454f9ca4              ; decode
```

**The `cmp r8, 0x59` gate is the clincher.** It refuses anything shorter than 0x59
bytes, and 0x59 is exactly `0x40 + 0x10 + 8 + 1` — header, skipped prefix, nonce, and
one byte of payload. The earlier budget derivation did not assume this number; it is
now a fourth independent witness to it, and the `rdx = rbx+0x40` / `r8 = r14-0x40`
pair states the 0x40 split literally.

The frame arithmetic is what makes the key readable. The function does
`lea rbp,[rsp-0x808]` after six pushes and then `sub rsp,0x908`, so **`rbp = rsp+0x100`**.
Therefore `[rbp+0x160]` and `[rsp+0x260]` are the same slot — and init #1, called with
`rsi = rsp+0x40`, reads `[rsi+0x220]`, which **is** `[rsp+0x260]`. That is how the
file's first bytes reach the cipher key. Resolving all four copies through it:

| cipher field | source |
|---|---|
| `ctx+0x210` | `buf[0x20:0x30]` |
| `ctx+0x220` | `buf[0x30:0x40]` |
| **`ctx+0x230`** (arg 6, the KEY) | **`buf[0x00:0x10]`** |
| **`ctx+0x240`** (the key's other half) | **`buf[0x10:0x20]`** |
| `ctx+0x270` (arg 5, the nonce/input) | `buf[0x20:0x40]`, via init #2 |

So, with no runtime secret and no per-process randomness anywhere:

```
KEY32   = file[0x00:0x20]     -- the first 32 bytes of the container
NONCE32 = file[0x20:0x40]     -- the next 32 bytes
IV      = file[-8:]           -- a constant, cdcdc3cc123a57fc
K1   = HSalsa20(key=KEY32,   in=NONCE32[0x00:0x10])
K2   = HSalsa20(key=K1,      in=NONCE32[0x10:0x18] || 0^8)
plain = Salsa20Stream(K2, IV) XOR ct[0x10:]
```

This is why every earlier attempt failed. They used `hdr[0x20:0x40]` as the stream key
when it is only the *input* to the derivation, used a zero IV, and skipped the 0x10.

`0x145983840` is **HSalsa20**, not a Salsa20 keystream block. Its closing stores are
`[rcx]=s0, +4=s5, +8=s10, +0xc=s15, +0x10=s6, +0x14=s7, +0x18=s8, +0x1c=s9` — the
HSalsa20 extraction order, with no feed-forward add.

### The derive is X25519, not a Salsa20 KDF

Tracing the dispatch chain all the way down corrects the earlier reading. There are two
separate dispatch tables, and the earlier note pointed at the wrong one:

| pointer at | vtable | slot 0 |
|---|---|---|
| rva `0x900f2c0` | `0x900f3b0` | **`0x597a470` — the derive** |
| rva `0x900f2c8` | `0x900f3c0` | `0x597be10` — the Salsa20 **keystream generator** |

`0x597be10` is not the derive. Reading its body shows what it really is: it copies 8
bytes from its input pointer, zero-fills the next 8, copies a 32-byte key, then emits
64-byte blocks and increments an 8-byte counter, i.e. `keystream(out, len, iv8, key32)`.

`0x597a470` is the derive, and its body is unmistakably **curve25519**:

```
0x597a4e5  and  al, 0xf8          ; scalar clamp, byte 0
0x597a511  byte [rbp+0x9f] = al   ; byte 31 = (b & 0x3f) | 0x40
0x597a52d  mov  ecx, 0xfe         ; 254 -- the ladder walks bits 254..0
0x597a591  movzx edi, [rbp+rax+0x80] ; extract ladder bit
0x597a987  jns  loop
...
0x597a799  imul rdi, rax, 0x1db42 ; 121666, curve25519's (a-2)/4 constant
0x597a9f5  call 0x145984700       ; x2 * z2^-1 -> the 32-byte output
```

The clamp (`k[0] &= 0xf8`, `k[31] = (k[31] & 0x3f) | 0x40`) is the standard X25519
clamp; the `0x3f` mask clears bit 255 and the `| 0x40` sets bit 254, which is identical
in effect to RFC 7748's `& 127 | 64`. The `0x1db42` = 121666 literal is the giveaway.

So, with `scalar = file[0:0x20]` and `u = file[0x20:0x40]`, step one is a curve
multiplication. Step two is easy to miss and was missed at first: `0x145970250` does not
return the ladder's output. It feeds it through **one more HSalsa20 over a 16-byte zero
block**:

```
0x5970250  derive(out, key32, u32):
0x5970276    call [table A]      ; 0x597a470:  temp32 = curve(ladder)(key32, u32)
0x597029f    lea  rdx, [rip+0x18b4a9a]   ; -> rva 0x7224d40, SIXTEEN ZERO BYTES
0x59702a6    mov  rcx, rbx       ; out
0x59702a9    call 0x145983840    ; Ko = HSalsa20(key=temp32, input16 = 0^16)
```

(rva `0x7224d40` really is 16 zero bytes -- an earlier note resolved this displacement
wrongly and landed in `.text`, which is what made it look like a missing constant.)

So the derivation is:

```
T32 = curve25519(clamp(file[0x00:0x20]), file[0x20:0x40])    0x597a470
Ko  = HSalsa20(key=T32, input16 = 0^16)                      0x145970250
K   = HSalsa20(key=Ko,  input16 = file[-8:] || Ko[8:16])     0x1459704e0
plaintext = ct[0x10:] XOR Salsa20Stream(K, iv8 = Ko[16:24])  0x597be10
```

That answers the question the marker scan could not: the "KEY" is a **curve scalar**,
so no encoding of it could ever appear in the image. It is still fully data-supplied
and fully deterministic, so the offline decode remains possible.

### init #2 is what fills the IV slots

An earlier note said `ctx+0x2b0` is written only by the file tail. The order is richer:

```
init #2 (0x1454fb708):
  ctx+0x270..0x28f <- file[0x20:0x40]        ; via the caller's buffer
  ctx+0x2b0..0x2cf <- 0                      ; 32 bytes cleared
  derive(rcx=ctx+0x290, rdx=ctx+0x270, r8=ctx+0x230)   ; 0x14596e110
  ctx+0x2b0..0x2bf <- ctx+0x290[0:16]        ; on success
  ctx+0x2c0..0x2cf <- ctx+0x290[16:32]
```

and only then does the decode wrapper overwrite the first 8 bytes:

```
0x54f9d5e  lea r13, [rbx+0x2b0]
0x54f9d75  ; source = ct + ct_len - 8, dest = ctx+0x2b0, count = 8
```

So the 16-byte HSalsa20 input is `file[-8:] || Ko[8:16]`, and the keystream's 8-byte
IV is `ctx+0x2c0` = `Ko[16:24]`. That is a much tighter constraint than "the tail is
the nonce", and it is what the tool now implements.

### Status: still not reproducing, and the remaining gap is localised

The full chain above, plus a 36-combination sweep over every remaining degree of
freedom (scalar direction, HSalsa20 input choice, HSalsa20 output permutation, stream
IV, nonce/counter order) and four byte-order transforms of the curve output, all land on
the ciphertext's own zero-fraction (~0.4%). So the chain as written does not reproduce
the plaintext, and the wrong link is probably the **curve output convention**, not the
cipher: the Salsa20 and HSalsa20 primitives are textbook and their sigma words are read
literally out of the code (`0x61707865`, `0x3320646e`, `0x79622d32`, `0x6b206574`), while
the ladder's final `call 0x145984700` could emit x/z scaled or byte-ordered in a way
this analysis has not measured. Reconstructing the field helpers
(`0x14597ad80` add, `0x14597b680` square, `0x14597bbc0` mul, `0x145984700` final) is the
way to close it, or executing the code -- see the negative result below.

What is measured, and therefore safe to build on: the shape of the chain, the 20-round
core (`0x14598c570` writes `rounds = 0x14` as its 5th argument and forwards to
`0x14598c200`, which accepts an optional 16-byte sigma override in `r9`), and that the
keystream is generated 64 bytes at a time with an 8-byte IV followed by an 8-byte
counter -- the standard Salsa20 input order, which an earlier draft of the Python tool
had reversed.

**Negative result, recorded so it is not retried:** executing the code under Unicorn is
not available on this machine. `import unicorn` gives 2.1.4, but *every* emulation
fails with `UC_ERR_FETCH_UNMAPPED` -- including a three-byte `xor eax,eax / ret` in a
freshly mapped page -- so it is a broken JIT build, not a mapping error on our side.
`pip install unicorn==2.0.1` fails to build a wheel. `tools/fh6-emulate.py` is left in
the tree with the harness complete so it works if a fixed unicorn appears, but it is
not evidence today.

### The byte budget closes exactly, and the key is derived through a dispatch

Three independent places in the code now agree on the same layout, to the byte:

```
the allocation   0x1454f9cf9  lea rax,[rdi-0x10]    out    = ct_len - 0x18
the shim         0x596e3e8    add rdx,0x10           cipher skips 0x10 in
the nonce        0x54f9d75    add r14,rdi            reads the LAST 8 bytes
```

with `ct_len = file_len - 0x40`. So the container is

```
[0x40 header][0x10 skipped prefix][ file_len-0x58 payload ][8 nonce]
```

and `0x40 + 0x10 + (file_len-0x58) + 8 == file_len` holds for every length. That is
the first time the accounting has closed with no leftover, and it retires the earlier
"0x18 inner prefix" reading: the 0x18 is 0x10 of skipped input plus 8 of nonce, both
consumed, neither emitted.

**The nonce is the last 8 bytes of the file.** Every decryption attempt in this
session fed a zero nonce, so every one of them was testing the wrong schedule
regardless of which key it guessed.

**The containers carry a 16-byte constant trailer.** Both installed files -- which
differ in length by 24 KB and share *no* common prefix at all (0 identical leading
bytes) -- end in the identical 16 bytes:

```
32 32 3c 33 ed c5 a8 03   cd cd c3 cc 12 3a 57 fc
```

occurring exactly once in each file and always flush with the end. Ciphertext cannot
be identical across two independently-keyed files, so these bytes are structure: the
last 8 are the nonce slot, and the 8 before them close the payload. A constant IV is
why the same 8 bytes appear in both.

**The key used for the stream is not `hdr[0x20:0x40]`.** `0x1459704e0` derives a fresh
0x20-byte key first, at `0x5970544`, and that call is a **function-pointer dispatch**:

```
0x5970010  mov rax, [rip+0x369f2b1]   ; -> rva 0x900f2c8   (.data)
0x5970017  jmp [rax]                  ; [0x900f2c8] = 0x900f3c0
                                      ; [0x900f3c0] = 0x597be10  <- the derive body
0x5970020  ... call [rax+8]           ; the second slot, 0x597bfd0
```

Reading `0x597be10` shows the shape plainly: 8 salt bytes read one at a time, 32
bytes pulled from a Salsa20 block output already in hand, zero-padded to a 16-byte
input, then an HSalsa20-shaped core. Integer add/rotate/xor throughout.

This single fact explains **every** failed decryption attempt so far: they all treated
`hdr[0x20:0x40]` as the stream key, and it is only the *input* to a derivation. It does
not reopen the "the cipher cannot vary by platform" conclusion -- there is a dispatch,
but all twelve vtable slots are integer code.

### The `init-exit` flag carries no information at all

rva `0xab88148`, the byte the device log reports as `init-exit flag=01`, is written by
exactly two instructions in the whole image:

```
0x53cb01b  mov [rip+0x57bd126], r13b   ; r13 was zeroed at 0x53cae09  -> stores 0
0x53cd150  mov [rip+0x57baff1], r15b   ; -> stores r15b
```

and `r15d` is re-set to 1 four instructions earlier, inside the same teardown block:

```
0x53cd05b  mov  ecx, 0x5a
0x53cd080  lea  r15d, [rcx - 0x59]     ; 0x5a - 0x59 == 1, unconditionally
```

So the store at `0x53cd150` writes 1 every time the teardown is reached. And the
teardown is not a success path -- it is a **shared epilogue** with nine distinct
predecessors:

```
0x53cd12c <- 0x53cb6b2 jbe , 0x53cb6c5 jmp , 0x53cb729 jbe , 0x53cb73c jmp
             0x53cc068 jbe , 0x53cc07b jmp , 0x53ccf24 jbe , 0x53ccf37 jmp
             0x53cd11d jbe   (+ fallthrough)
```

and the `jmp`s are the cleanup exits -- `0x53cb736 call 0x1454f2548` (free a buffer)
then `0x53cb73c jmp 0x53cd12c` is the shape. `flag=01` therefore means only "the
initialiser got to its epilogue", which the acceptance path, the rejection paths and
every early bail-out all do. It distinguishes nothing, so it should not be collected
again.

Note also what the teardown *does*: `0x53cd0c3` calls `0x1455102a4` on the container
object and `0x53cd0d0` calls `0x1454fea3c` on the file object, then frees four buffers.
That is a real destructor, and it runs on success and failure alike, which is why it
cannot be used as a verdict.

### `.text` is the only section the decrypt filter selects

Applying the documented `0x60000020` (`CNT_CODE|MEM_EXECUTE|MEM_READ`) filter to the
real section table returns exactly one section:

| section | size | characteristics |
|---|---|---|
| **.text** | **104,443,392** | **0x60000020** <-- selected |
| .rdata | 45,561,344 | 0x40000040 |
| .data | 30,342,824 | 0xc0000040 |
| .pdata | 4,977,664 | 0x40000040 |
| .detourc / .detourd / _RDATA / .xbld / .rsrc / .reloc | small | 0x40000040 / 0xc2000040 / 0x42000040 |

So the "code sections" the initialiser enumerates is just `.text`. That is 104 MB
against an 11 MB container, which confirms the container cannot be carrying a
whole-section ciphertext: it carries the repair data for the 979 `EA E9` stubs, and
`.text` is where those live. `tests/host/check-fh6-container-budget.py` pins the
budget, the constant trailer, the section filter, the two flag writers and the
dispatch chain.

### The body's first 0x18 bytes are PARAMETERS, not plaintext, and the IV is at the file tail

Reading `0x1454f9ca4` settles the container's shape by instruction rather than by
inference, and it corrects two things this session had wrong.

```
0x54f9cf3  sub  rdi, r12            ; r12 = 8  ->  rdi = ct_len - 8
0x54f9cf9  lea  rax, [rdi - 0x10]   ; ct_len - 0x18
0x54f9d05  call operator new        ; the output buffer is ct_len - 0x18
0x54f9d7d  al = [r14 + rcx]         ; loops 8x: the LAST 8 bytes of the input
                                    ; are copied into ctx+0x2b0, the nonce slot
```

`ct_len = file_len - 0x40`, so the output is `file_len - 0x58` — the formula the doc
had already derived from two other functions, now confirmed a third time from the
allocation itself. Two consequences:

1. **The 0x18 bytes at file offset `0x40` are consumed, never emitted.** The output
   is 0x18 shorter than the input, so those bytes are parameters. Decrypting "from
   0x40" and reading a descriptor at plaintext offset 0 decrypts the wrong bytes —
   which is what this session's failed attempts were doing.
2. **The stream's IV is anchored to the end of the file.** The last 8 bytes are
   folded into the nonce slot at `ctx+0x2b0`, so the keystream is not simply
   position-from-start. That is why XOR-ing the two installed containers gives pure
   noise (7.997 bits/byte, longest zero run 16 bytes, and that run is just the
   plaintext marker tail they share) even though both are the same format.

### The cipher state is fully determined by the header, and decoding is authenticated

`0x1454f8748` builds the 0x310-byte cipher object, and its seeding is now readable
without guessing:

* it **zeroes** `ctx+0x10..0x20f`, `ctx+0x210..0x2df`, `ctx+0x270..0x2af` and
  `ctx+0x2b0..0x2cf`;
* the `r8b` argument is **0** in the constructor call from `0x1454f887c`, so the
  further derivation block at `0x54f881e..0x54f8853` is skipped entirely;
* init #2 (`0x1454fb708`) then writes `hdr[0x20:0x40]` to `ctx+0x270` and zeroes
  `ctx+0x2b0`/`ctx+0x2c0` (`0x54fb739`, `0x54fb747`, `0x54fb74e`).

So the key slot is header-derived and the nonce slot starts zeroed before the file
tail is folded in. **`0x14553a900` is `memset(ptr, 0, n)`** — `xor eax,eax` /
`rep stosb` / `ret`, with no entropy source in it anywhere. An earlier working note
in this session read it as a random-byte generator and briefly concluded the key was
randomised per process, which would have made the container undecryptable by anyone.
That is now falsified: the state is deterministic.

The significant new fact is at the core, `0x1459704e0`:

```
0x5970529  call 0x145983840      ; the Salsa20/20 block function
0x5970544  call 0x145970010      ; a derive step
0x5970557  call 0x14596fea0      ; <-- a verification call
0x597055c  test eax, eax
0x597055e  je   0x145970579      ; zero -> accept
0x5970560  mov  edx, 0x20        ; nonzero -> select 0x20 bytes of key material
0x597056a  call memset           ; wipe them
0x597056f  mov  eax, -1          ; and return failure
```

**CORRECTION, same day: decoding is NOT authenticated.** An earlier revision of this
section read the call at `0x5970557` as a tag verdict, because a nonzero return memsets
0x20 bytes of key material and returns -1. That reading is wrong. `0x14596fea0` is
three instructions —

```
0x596fea0  mov rax, [rip+0x369f409]   ; -> rva 0x900f2b0
0x596fea7  jmp qword ptr [rax + 8]    ; slot 1 of a SECOND dispatch table
```

— so it is the **stream cipher itself**, and the memset-and-return -1 is its ordinary
error path, not a tag check. There is no authentication anywhere in this decode, so a
failed decode *is* a silent mis-decryption after all, and the only evidence that it
worked is the directory sanity check (offsets in range, counts plausible). Keep the
two dispatch tables straight:

| table | slot 0 | slot 1 |
|---|---|---|
| rva `0x900f2c8` | derive (`0x597be10`) | — |
| rva `0x900f2b0` | — | stream cipher (`0x597f690`) |

`tests/host/check-fh6-container-shape.py` pins every instruction quoted above.

### The directory accessor is decoded exactly

`0x145510334(obj, index, &ptr, &len, &third)`:

```
0x5510334  (r11, rax, r10) = (r8, rdx, rcx)
0x5510342  *r8 = 0 ; *r9 = 0
0x5510350  cmp rax, 0x20                 ; only 32 entries exist
0x5510356  rdx = [rcx + 0x10]            ; the table
0x551035f  r8  = rax + rax*2             ; stride = index * 3 qwords = 0x18
0x5510363  cmp [rdx + r8*8 + 0x10], 0    ; count == 0 -> fail
0x551036b  rcx = [rdx + r8*8 + 8]        ; offset
0x5510370  rdx += 0x308                  ; payload base = table + 0x308
0x5510377  rcx += rdx                    ; pointer = base + offset
0x5510386  rcx = [rax + r8*8 + 0x10]     ; count
0x5510397  rcx = [rax + r8*8 + 0x18]     ; third field
```

That confirms the shape the host-side scorer assumed (32 descriptors of 0x18 at the
start of the decoded buffer, offset relative to `table+0x308`) and it means a
correct decryption has one 64-bit signature: **`0xfdfd7759bd295b75` must appear at
`base + entry2.offset`**, i.e. anywhere in the plaintext. That is a far stronger
oracle than "does this look like a table", and it is the one the offline attempt now
uses.

### Where the key actually comes from, and why "zero key" had to be tested

`0x145510440` calls the decoder as `0x1454fb85c(obj+0x20, ct, len, &out, &size)`, so
the decoder's `[rcx+0x5b0]` is the container object's **`+0x5d0`** — the field the
previous session flagged as "nothing in f1 writes it". Two things are true and both
needed checking:

* the cipher-context constructor `0x1454f887c` **allocates a 0x310-byte object and
  stores its pointer at ctx+0x5b0** (`0x54f88b3` `mov ecx,0x310`; `0x54f88e5`
  `mov [rbx+0x5b0],rdi`). So the field is written after the `memset`, and the key
  source is a real object rather than the zeroed area it sits in.
* `0x1454f8630(ctx, src, 1, 0)` skips the entire 0x2e0-byte key copy when `src` is
  null (`0x54f8657` `test rdi,rdi` / `0x54f865a` `je`), so a null source would have
  silently produced a default-key cipher.

Tested and **ruled out**: a zero key. With key = 32 zero bytes and nonces of zeros,
`hdr[0:16]`, `hdr[0x20:0x30]+hdr[0:8]`, `hdr[0:8]` and the inner prefix, at 64- and
96-bit counters, over the first 64 KiB at ciphertext offsets 0x40, 0x48 and 0x58,
the key `0xfdfd7759bd295b75` never appears in the plaintext, on either container.

So the key material is real and lives in a 0x310-byte built-in object, and the
Salsa20 key schedule is fed from it. Reproducing it means reimplementing
`0x1454f8748` (the base cipher constructor) rather than deriving anything from the
file header — which is the correct next step if offline decryption is picked up
again.

### 2. The last call before the fault constructs an object; it cannot decrypt

`0x1453cadac` is not a decrypt helper. Its body sets a frame, then does
`lea rax,[rip+x]` / `mov [r12], rax` — a **vtable store** — around the initialiser at
`0x1453cae60` that ml1278 already proved ran (it allocates the two maps and the
`wine_flag` cell). So the sequence at the fault is:

> construct the global's object → call protected code

with **no step in between that could write plaintext**. This closes the
"the decryptor ran and declined" model by construction rather than by inference: there
is no decryptor in the caller's path to decline. Whatever publishes those bodies is
elsewhere and had not published by then.

### 3. Two stub families, and the bodies are encrypted with them

`.text` holds **979** sites starting `EA E9` (ours among them, at `0x537099c`) and
**934** starting `0F 0B`. The hook arm ml1286 found requires `0F 0B` at `ctx->Rip`, so
only the second family is handled by it.

Sampled `EA` sites show near-uniform bytes after the stub — their bodies are encrypted
too — so "skip the stub and continue" is not available as a shortcut.

That last claim was re-tested on 19 Nov because it is the single most attractive
shortcut in the whole problem, and an impression is not good enough. Decoding eight
instructions from `+5` at all **979** `EA E9` stubs in `.text` succeeds at **22.7%**,
while the same test at 500 uniformly random `.text` offsets succeeds at **31.4%**.
The stubs score *below* chance. If the bodies after them were intact code the first
number would dominate; instead a stub head followed by ciphertext decodes worse than
random, exactly as expected. `tests/host/check-fh6-decrypt-chain.py` asserts the
inequality, so the shortcut stays falsified rather than merely doubted.

The entry's
ciphertext at `+5` happening to resume into a real prologue
(`48 89 7c 24 10` / `55 48 8b ec` / `48 83 ec`) is specific to this entry, not a general
property. Encryption extent is per function.

### 4. Falsified: the 1501 ms store stall was not what made the main thread win

The ml1278 write-up attributed the ordering failure to the store emulator: 179,561
emulated stores at 8.4 µs is ~1.5 s for the arena fill, so the main thread reached an
unpublished stub "~4 s ahead of the unpacker".

That cannot be the cause, and the evidence was already in the tree. In the 18 Nov 22:44
run the arena took the ml1283 path:

```
[guest-rwx] 0x70732e0000+0x1004000  DECLINED plain RW   <- arena
```

The same run still faulted at `0x537099c` with `eae96be61448897c` unchanged. So with the
per-store emulation gone — and the same arena base as the slow run — the outcome was
identical. **Faster stores do not fix it**, which means the unpacker is not merely
lagging; something else keeps it from publishing. Do not re-run the speed theory.

This also means the next measurement has to look at the unpacker itself, not at timing:
thread ids present after `[steam-start]`, whether a thread is filling the arena, and
whether any map insert happens at all (ml1278's `isnil=01` says none did).

### 5. Falsified: the local exe alone can be run under CrossOver

The obvious local shortcut — run the local exe under CrossOver's x86-64 Wine to get a
working reference run — is blocked before the protector is reached. The exe imports 15
game-local DLLs:

```
amd_ags_x64.dll  amd_fidelityfx_loader_dx12.dll  bink2w64.dll
GFSDK_Aftermath_Lib.x64.dll  libxess.dll  steam_api64.dll
PlayFabCore.dll  PlayFabGameSave.dll  PlayFabMultiplayerWin.dll
PlayFabServices.dll  libHttpClient.dll  WinPixEventRuntime.dll
WinPixEventRuntime / CONCRT140 / MSVCP140_ATOMIC_WAIT …
```

None are in `Reference/`, and a Windows PE cannot start with unresolved imports, so the
process dies in the loader — not at `0x537099c`. CrossOver is installed
(`/Applications/CrossOver GPTK4.app`, x86_64 under Rosetta) and `wine --version` works,
so this becomes viable the moment the full FH6 install is present; the exe alone is not
enough. Worth knowing before anyone spends a session on it again.

### 6. The initialiser path makes no imported API call at all

A byte scan of every `E8` in `0x53cadac..0x53d2000` finds **0** calls into the IAT
thunk region (`rva < 0x10000`) and 498 into the image. So this whole path — the
constructor, the object it builds, the map initialiser — is pure in-image C++ (statically
linked STL); it calls no imported API. That rules it out as the unpacker and rules out
it waiting on one: there is no `CreateThread`, no `WaitForSingleObject`, no
`VirtualAlloc` here to observe.

(Use this scan, not linear disassembly. Capstone started at `.text+0` desyncs on padding
well before this region and then silently reports "0 references" for globals the code
demonstrably writes — it missed `0x53cb0b9` on the first attempt. `tools/pe/xrefs.py`
matches the encodings instead, and `tests/host/check-fh6-refs.py` pins the results.)

The 16 MB + 64 KB arena size is not a literal in `.text` either (`0x1004000` as imm32:
0 hits), so it is computed; searching for it will not find the requester.

### 7. Who touches the redirect maps — a short list for the next breakpoint

`0xab885c0` (the map the `EA` arm would look up) has 6 references in the image:

```
0x53cb115  mov [rip+…], rax   WRITE   the initialiser assigning the new map
0x53cccfa  mov rcx, [rip+…]   read
0x53d9ed0  mov r9,  [rip+…]   read    \ the 0x53d9e.. - 0x53da5 exception arms
0x53d9f20  mov rcx, [rip+…]   read    / (the #UD/#BP dispatch ml1286 mapped)
0x53da566  mov r8,  [rip+…]   read
0x53da5b6  mov rcx, [rip+…]   read
```

`0xab885b8` likewise has 6, and the **only writes** in either global are the two
initialiser assignments (`0x53cb115`, `0x53cb0b9`). Everything else is a read.

That is the useful part: publication is **a method call on the map object** (the object
pointer handed to an insert), not a store to the global. So a probe that watches these
globals for writes will never see the publisher, and will keep concluding "nothing was
inserted". The next device probe should break on the map object's insert (the object at
the address the initialiser stored) rather than on the global.

### 8. Correction: the arena and the fault are the same thread

The ml1278 write-up states as fact that "the protection unpacks on one thread while the
game's CRT initialisers run on another", with the main thread reaching an unpublished
stub ~4 s ahead. The logs do not support the two-thread part. In the ml1251 run both
events carry the same tid:

```
[jit-pool] anon RWX 0x706f2d0000 size=0x1010000 → used=0x1dd34000/0x34000000
                NEW off=0x1cd24000 tid=00e8 peb=0x101038000
[veh-chain] ml1251 #1 code=c000001d addr=000000014537099C tid=00e8
```

Scope this carefully: the `[jit-pool]` line names the thread that allocated/committed the
block, so this proves the **allocator and the faulting thread are the same** and nothing
more — it does not identify the thread that performed the 179,561 stores (those log
aggregates, not tids). But it does retire "the arena belongs to a worker thread": if the
block were a worker's staging buffer, the main thread would not be its allocator.

Combined with §4, the surviving description is narrower and stranger: **one thread
allocates the staging arena, ~5.7 MB of it gets written in 32-byte copies, and that same
thread then calls a stub that was never published.** Do not carry forward the two-thread
race as an explanation; it is neither measured nor consistent with these tids.
## 2026-11-19 — the stock-Wine control run (pillar 6), and what it does and does not prove

Until now every measurement came from the iOS stack, so no observation could separate
"this is how Wine behaves" from "this is how Madeira misbehaves". There is now a control.
`tools/local/fh6-control.sh` runs the exe under CrossOver 26.3.0rc2 (x86-64 Wine under
Rosetta, no ARM64EC, no FEX) in one command, and `tools/pe/make-stub-dlls.py` supplies
the game-local DLLs so the loader can even get as far as the protector.

### The harness, and why it needed building

The exe will not start without the 12 game DLLs it imports, and a Windows PE refuses to
start with an unresolved import. Generating stand-ins is enough: they export the right
names and return 0. Two things had to be right or the result is a lie:

- **The copies from the paused Steam download are not usable.** All of them begin
  `00 00` rather than `MZ` — they are zero-filled placeholders, because the download is
  at 149 of 152.9 GB. Handing those to Wine made it try to `dlopen` a blank file, hit
  `wine_dbg_output: debugstr buffer overflow`, and then die on an
  `EXCEPTION_WINE_ASSERTION` in Wine's own module — a harness artefact that looks
  nothing like the fault under investigation.
- **"the stub was never called" must be verified, not assumed.** A GUI-subsystem process
  has no console, and the first attempt at logging to stderr produced an empty log, which
  reads exactly like "the game never called any game DLL". The stubs now append to
  `stublog.txt`, and the mechanism was validated separately with a purpose-built exe that
  calls `agsInitialize` and `SteamAPI_RestartAppIfNecessary` and produced:

```
stublog: agsInitialize
stublog: SteamAPI_RestartAppIfNecessary
```

So the negative result below is a real negative, not a silent no-op.

### What the protector does on stock x86-64 Wine

```
NtAllocateVirtualMemory -1 0x14c3c3000 01001000 3000 00000040
    size 0x1001000 (16 MB + 64 KB), protect 0x40 (PAGE_EXECUTE_READWRITE)
    GRANTED AT THE FIRST HINT. 0x14c3c3000 = image end 0x14b3c0000 + 0x3000
NtQueryVirtualMemory (0x140000000, info_class=2)      x2   <- MemoryBasicInformation on itself
NtMapViewOfSection handle=0xb8 size=af84000 offset=0       <- the exe's own ~184 MB file, read-only
... ~4 s of silence ...  LdrShutdownProcess ...  exit 157
```

Then: **not one call into any of the 12 game DLLs.** The process never reaches game code,
so the protector does not complete here either.

### The honest conclusion about pillar 6

Stock Wine is **not** a working reference for FH6. It does not boot the game, and it does
not reproduce the iOS fault: it fails quietly with exit code 157 instead of taking the
`#UD`. Any local CrossOver result therefore does **not** transfer to the iOS decision, and
"it works on my Mac" is not available as an argument in either direction. That is worth
knowing before another session spends time on it.

What *does* transfer is the shape of the memory requests, because they are the same code:

| | stock Wine (x86-64, 4 KB pages) | iOS/Madeira (ARM64EC, 16 KB pages) |
|---|---|---|
| arena size | `0x1001000`, `protect=0x40` | `0x1001000`, `protect=0x40` |
| arena hint | `0x14c3c3000` — image end | `0x70512c1000`, `0x6d50fc1000`, `0x70732e3000`, … |
| outcome | granted on the **first** request | **28,416** consecutive rejections |

Same size, same protection, same code — and the hint is in a completely different part of
the address space. On Windows the hint is derived from the image; on iOS it lands in the
`0x6xxx_xxxx_xxxx` / `0x7xxx_xxxx_xxxx` host region, where dyld, CoreAnimation and the JIT
pool hold mappings at 16 KB granularity, so XNU refuses the fixed map (the ml1190 finding:
`VM_FLAGS_FIXED` refusal, not a Madeira bookkeeping bug).

### What this does and does not say about ml1101

ml1101 taught `VirtualQuery` not to call `MEM_FREE` an area that `VirtualAlloc` cannot
return, precisely because a protector that is told "free" and then refused will retry —
the doc's own note records "4000+ failed page-by-page requests". The control run shows the
protector asking a *different* question than the one ml1101 answered: it is not walking
`VirtualQuery` results page by page, it retries the **same 16 MB hint** 28,416 times across
~1 GB. So the remaining question is narrower than "is MEM_FREE honest":

> why does the hint sit in the host region on iOS at all, when on Windows it is computed
> from the image end?

`0x14c3c3000` is `image_end + 0x3000`, i.e. **deliberately just past the image**, not an
allocator's leftover. If the iOS hint were also derived from the image end, the very first
request would land at a place nothing else occupies. Something earlier in the sequence is
returning a high address on iOS and the protector is following it. That is the next thing
to instrument, and it needs the device.

### Reproducing

```
tools/local/fh6-control.sh          # builds stubs, runs, prints the three steps, cleans up
tools/local/fh6-control.sh --keep   # leaves the harness dir in the bottle
```

The script removes its files from the bottle afterwards; a scratch bottle created while
developing this was deleted, so the bottle list is back to `Steam` only.
## 2026-11-19 — the arena hunt, read out of the code

The control run left one question: where does the 16 MB + 64 KB arena hint come from?
It is answerable statically, and the answer is tighter than expected.

`0x1001000` appears **exactly once** in every executable section of the image, at
`0x53cb27a` — inside the same initialiser group that writes the redirect-map globals
(`0x53cb0b9`, `0x53cb115`). The surrounding code is the allocator:

```
0x53cb253  mov  rbx, [rip + 0x57bd396]     ; global 0xab885f0
0x53cb25a  add  rbx, 0x2000
0x53cb261  add  rbx, [rip + 0x57bd390]     ; global 0xab885f8
0x53cb268  and  rbx, rdi                   ; round to the allocation mask
0x53cb26b  cmp  [rip + 0x57bd326], r13     ; one-shot guard (global 0xab88598)
0x53cb272  jne  0x1453cb35f
0x53cb278  mov  r14d, 0x1001000            ; size = 16 MB + 64 KB
0x53cb27e  add  rbx, r14                   ; <-- retry target: hint += size
0x53cb281  mov  r9d, 0x40                  ; PAGE_EXECUTE_READWRITE
0x53cb287  mov  r8d, 0x3000                ; MEM_COMMIT|MEM_RESERVE
0x53cb28d  mov  rdx, r14                   ; size
0x53cb290  mov  rcx, rbx                   ; base = the hint
0x53cb293  call 0x1454f64d4                ; attempt the allocation
0x53cb298  mov  rdi, rax
0x53cb2a2  test rax, rax
0x53cb2a5  je   0x1453cb27e                ; FAILED -> add size and try again
```

and the two globals are not allocator leftovers — they are a `MEMORY_BASIC_INFORMATION`:

```
0x53cb193  call 0x1454f6080                ; fill MBI at [rbp+0x2c8]
0x53cb198  mov  rax, [rbp+0x2c8]           ; MBI.BaseAddress
0x53cb19f  mov  [rip + 0x57bd44a], rax     ; -> 0xab885f0   (written once)
0x53cb1a6  mov  eax, [rbp+0x2d0]           ; MBI.RegionSize   (BaseAddress + 8)
0x53cb1ac  mov  [rip + 0x57bd445], rax     ; -> 0xab885f8   (written once)
```

`0xab885f8` has **nine** references in the whole image and exactly **one** write, at
`0x53cb1ac`. So the hunt is, verbatim:

```c
hint = (mbi.BaseAddress + 0x2000 + mbi.RegionSize) & alloc_mask;
for (;;) {
    if (VirtualAlloc(hint, 0x1001000, 0x3000 /*commit|reserve*/, 0x40 /*RWX*/))
        break;
    hint += 0x1001000;                    /* 0x53cb27e, jumped back to on failure */
}
```

### What that settles, and what it does not

- The start address is **image-derived** (a memory-basic-information query), not a
  side effect of the allocator. On Windows/CrossOver the first attempt therefore
  lands at `0x14c3c3000` and succeeds immediately, exactly as the control run shows.
- The march step is fixed at `0x1001000`. Note the arithmetic this forces: 28,416
  steps × 16 MB + 64 KB is ~456 GB, far more than the "~1 GB" an earlier note
  claimed. So either that count included other requests, or the loop restarts from a
  re-queried base. The "~1 GB" figure should not be quoted again without re-measuring.
- The hint values actually observed on iOS (`0x70512c1000`, `0x6d50fc1000`,
  `0x70732e3000`) sit in the host region, which is **not** what an image-derived
  start produces. So on iOS one of two things is true, and they are cleanly
  distinguishable:

  1. **the start address differs** — the `MEMORY_BASIC_INFORMATION` returned for the
     module is not what Windows returns, and the protector starts marching from the
     wrong place. ml1101 rewrote `VirtualQuery`'s answers on purpose, so this is a
     prime suspect and would be a divergence *we* introduced; or
  2. **the start address is right and the first attempt is refused** — then the bug is
     in our fixed-map path for a 16 MB + 64 KB RWX request just past the image, and
     the march is just how the failure becomes visible.

### The next experiment (needs the device)

Log the two globals (`0xab885f0`, `0xab885f8`) — or equivalently the first `rcx`
passed at `0x53cb290` — on the first entry to this loop, and compare with
`0x14c3c3000`. That single value selects case 1 or case 2 above and costs one run.
It is the cheapest decisive test left in the whole investigation.

### ml1210 — the probe that answers it in one run

Because the arena hint is `(mbi.BaseAddress + 0x2000 + mbi.RegionSize) & mask`,
the deciding number is the `MEMORY_BASIC_INFORMATION` the guest is given for its
own image. `NtQueryVirtualMemory` now prints it for any query inside the image
window, and also for any query whose returned region is 16 MB or larger — the hint
arithmetic adds the region size, so filtering only on the address would print
nothing if the structure feeding it is not the image at all
(`build/ntdll-unix/virtual_ios.c`, `ml1210`, capped at 24 lines):

```
ml1210: MBI q=0x140000000 base=... alloc=... size=... state=... prot=... type=...
```

Then compute `base + 0x2000 + size`, mask it, and compare with `0x14b3c2000`:
that is the value which, plus the `0x1001000` size added at `0x53cb27e`, yields the
`0x14c3c3000` hint stock Wine asks for. (It reconstructs to within 4 KB rather than
exactly — `0x14b3c2000 + 0x1001000` is `0x14c3c2100` — which is fine for this
purpose: a run that prints the image base and a size near `0xb3c0000` is case 2, and
one that prints a base or size pointing anywhere else is case 1.)

- **near `0x14b3c2000`** → the MBI is right and the first fixed map is being
  refused: look at our fixed-map path for a 16 MB + 64 KB RWX request just past
  the image (case 2);
- **anything else** → the structure we return differs from Windows, the protector
  starts marching from the wrong place, and `ml1101`'s rewritten `VirtualQuery`
  answers are the first thing to inspect (case 1). One specific failure worth
  ruling out first: `ml938`/`ml1201` translate the "sub-floor image", so if the MBI
  reports the *real* host base instead of the guest-visible `0x140000000`, the hint
  lands in the host region exactly as observed.

Kill switch: `MADEIRA_NO_TRACE_MBI=1`. The probe is compiled into
`app/Madeira/libntdll_unix.a` (verified by symbol and format string in
`tests/host/check-fh6-mbi-probe.py`, so an edited-but-not-rebuilt source fails the
suite instead of producing a misleadingly silent run).

### Correction: there is no local FH6 install, and there never was

The Steam download on the Seagate volume looks like 149 of 152.9 GB (and
`du` reports 149 GB), but it holds **no game data**:

- `steamapps/appmanifest_2483190.acf` says `"BytesDownloaded" "0"` — Steam has
  written nothing, and `StateFlags 2` means it is still downloading.
- Every file in `steamapps/downloading/2483190/` is a **pre-allocated
  placeholder**. `forzahorizon6.exe` is 176 MB on disk and the first 4 MB are
  all zero; the 12 DLLs beside it begin `00 00` instead of `MZ`. Parsing the
  exe header yields image base 0 and no sections, because it is empty.
- That is why this harness has to generate stub DLLs at all, and why pointing
  anything at that directory produces a loader/`dlopen` failure rather than
  anything about the protector.

So pillar 6 is not "download nearly finished, test the game locally". The
download has to actually run to completion (Steam has to be started and signed
in) before any local FH6 file is real. Until then the only usable local artefact
is `Reference/forzahorizon6.exe`, and the control run has to stub the rest —
which is what it does.

Also worth recording: `Reference/forzahorizon6.exe` (sha256 `b8c18ec8…`,
184,038,360 bytes) is **not** the build Steam currently ships for app 2483190
(the placeholder is allocated for 184,268,248 bytes, i.e. ~230 KB larger). Every
RVA in this document is specific to the reference build; if the owner's device
copy and `Reference/` ever diverge, `0x537099c` and the offsets in
`check-fh6-arena-hunt.py` move with it.

## 2026-11-19 — the 28,416 refusals are ours, not the kernel's (ml1211)

This is the first divergence from the DroidDeck reference that is a bug in our
own code rather than in the game's expectations. It was found without the phone,
from the existing logs plus the binary.

### Step 1 — the arena hunt starts exactly where Windows starts it

The hunt's step is `0x1001000` and the march is exact arithmetic, so the first
request can be recovered from any two counter samples. The logs have two:

```
ml814 #27648 status=c0000018 hint=0x6d50fc1000 size=0x1001000 ... STAGE=fixed-map err=3
ml814 #28416 status=c0000018 hint=0x70512c1000 size=0x1001000 ... STAGE=fixed-map err=3
```

The hint delta is `0x300300000`, and `(28416-27648) * 0x1001000` is exactly
`0x300300000` — so the two samples are consecutive members of one march, and

```
hint(#k) = 0x14b3c2000 + (k-1) * 0x1001000
```

`0x14b3c2000` is `image base 0x140000000 + 0x2000 + image size 0xb3c0000`, which
is precisely the `(mbi.BaseAddress + 0x2000 + mbi.RegionSize)` expression read out
of the binary — and `0xb3c0000` is the image extent the control run reports
(`map_image_into_view ... at 0x140000000-0x14b3c0000`).

**So the `MEMORY_BASIC_INFORMATION` we return is correct.** Case 1 is falsified:
the protector is not marching from a wrong, host-region base. The `ml1210` probe
built earlier in this session is therefore diagnostic only — it would only
confirm a value we can now derive from the logs. No rebuild is needed to settle
that question, which is what it was for.

### Step 2 — but 3 of every 4 hints were refused by our own guard

`map_fixed_area` opened with

```c
if ((UINT_PTR)base & host_page_mask) return STATUS_CONFLICTING_ADDRESSES;
```

On iOS `host_page_mask` is `0x3fff` (16 KB pages). The protector's hint is
aligned to the **guest** page (4 KB), never to the host page — and the retry step
`0x1001000` is *not* a multiple of `0x4000`, so the low 14 bits rotate through
`0x2000, 0x3000, 0x0000, 0x1000, ...`:

| attempt | hint | `& 0x3fff` | old guard |
|---|---|---|---|
| 1 | `0x14b3c2000` | `0x2000` | refused |
| 2 | `0x14c3c3000` | `0x3000` | refused |
| 3 | `0x14d3c4000` | `0x0000` | passed |
| 4 | `0x14e3c5000` | `0x1000` | refused |

On a 4 KB-page host the same expression is always zero, so **this guard never
fires on Windows, on x86-64 Wine, or on Android/DroidDeck.** That is the whole
divergence: the identical request is legal everywhere else and refused here for
three attempts out of four, before any Mach call is made.

The control run corroborates the "legal elsewhere" half: stock Wine granted the
request at `0x14c3c3000` — the same second hint — on its first logged attempt.

### Step 3 — what that costs

28,416 refusals instead of a handful, and a march of
`28416 * 0x1001000` ≈ **444 GiB**. (The earlier note in this document that said
the hunt spanned "~1 GB" was wrong; the arithmetic is now pinned by
`tests/host/check-fh6-arena-hunt.py`.) The arena did eventually get placed, at
`0x706f2d0000` — roughly 480 GB above the image, instead of immediately beside it
as on Windows.

That relocation is the plausible reason the decryptor still never runs: code that
Windows would place a few hundred KB from the image ends up ~480 GB away, where
any `rel32` reach between the staging block and the image is out of range. That
last step is a **hypothesis**, and it is the thing to check next; it is not
claimed as established.

### Step 4 — the fix

`map_fixed_area` no longer refuses an unaligned base. When the base is not
host-page aligned it pads the span out to host pages, so the guest's range is the
interior of the mapping, and it runs the conflict checks (views, reservations,
thin arenas, the WoW window guard) against the padded span rather than the guest
range. The padding is at most 12 KB per side; those pages are not tracked by the
view and stay mapped after `unmap_area()`, which is bounded and deliberate.

The invariant is asserted, not assumed: `tests/host/check-fixed-base-alignment.py`
models the arithmetic and checks `mapped_start <= guest_base && guest_end <=
mapped_end` over 64 consecutive hints of the real march, that padding stays
bounded, and that the old guard would have refused exactly 3 of every 4.

### The predicted next observation (one device run)

The arena should now be granted within one or two attempts, at `0x14b3c0000`
(the hint padded down one host page) instead of `0x706f2d0000`, and the
`STAGE=fixed-map err=3` storm should be gone. Two outcomes are then possible and
they are easy to tell apart:

- **the game gets further** — the far-arena `rel32` hypothesis is confirmed and
  the next fault is a real step forward;
- **the fault at `image+0x537099c` is unchanged** — then the arena location was
  never the problem, this whole line of reasoning is falsified, and the remaining
  differences to chase are the ones the control run already isolated (what the
  protector asks *after* the arena: two `MemoryBasicInformation` queries on
  itself, then a read-only map of its own 184 MB file).

### How to test it in one command

The fix lives in `build/ntdll-unix/virtual_ios.c`, which is linked into the app
binary, so no `.wcp` can carry it -- but a full IPA + LiveContainer reinstall is
not needed either, and is actively worse for this experiment because it replaces
every PE DLL in the bundle at the same time.

A Debug build keeps almost all of its code in `Madeira.debug.dylib` (the
`Madeira` executable in the bundle is a ~91 KB stub), and LiveContainer holds the
installed bundle in its own container, so that one file can be swapped in place:

```
tools/deploy-app-dylib.sh            # backs up, pushes dylib + Info.plist
tools/deploy-app-dylib.sh --restore  # puts the previous payload back
```

The data container, and therefore the prefix holding the game, is untouched. The
`*-windows/*.dll` are deliberately left exactly as the device has them, so the
only variable in the run is the unix layer.

Build 31 is what carries `ml1211`; the installed build is 30, so the session log
settles which binary ran:

```
[build] v0.2.0 (31)
```

### Correction (2026-11-19, same day): what the counter arithmetic does NOT prove

The entry above reconstructs the hunt's first hint from two counter samples and
concludes the MBI is correct. Half of that argument is unsound and is withdrawn:

- The unaligned-base check in `map_fixed_area` returned **before any Mach call and
  logged nothing**, so only attempts whose hint happened to be host-page aligned
  ever produced a `STAGE=fixed-map` record. The logged hints are therefore a
  one-in-four sample, and the `#N` counter cannot be read as the attempt index of
  a march that starts at the image.
- Directly: `0x6d50fc1000 & 0x3fff == 0x1000`, which the guard would refuse. It
  cannot have reached Mach, yet that line carries a Mach `kern_return`. So it is
  not the 27,648th attempt of a march beginning at `0x14b3c2000`. The two samples
  may even be from different boot sessions.
- "Case 1 (our MBI is wrong) is falsified" is therefore **not established**. What
  survives is weaker and still useful: the hint expression is image-derived, so a
  *correct* MBI would produce exactly `0x14b3c2000`, and that value is what the
  arena hunt must be tested against on the next run rather than assumed.

What IS established, independently of the logs:

1. **Measured on this Mac (16 KB pages), `mach_vm_map` with `VM_FLAGS_FIXED`
   silently rounds an unaligned address DOWN to the host page and succeeds**
   (`res` came back as the page base for wants at `+0x1000`, `+0x2000`, `+0x3000`
   and even `+0x1200`). So the kernel does not enforce 4 KB granularity; it
   imposes 16 KB granularity and ignores the low bits.
2. Because of that, the unaligned-base check was there for a good reason: without
   it, a base 8 KB above the image end would map one host page DOWN and land on
   the image's own last page. Refusing was the safe response to a real hazard.
3. But refusing makes the guest march away instead of getting what it asked for,
   which is what a 4 KB-page host (Windows, x86-64 Wine, Android/DroidDeck) hands
   it immediately. For this binary the first request is
   `image_end + 0x2000 == 0x14b3c2000`, `low14 = 0x2000`, so it is refused and the
   earliest host-aligned hint is the third, `0x14d3c4000`.
4. Padding instead of refusing is safe **here** because the image ends on a host
   page boundary: `0x14b3c0000 & 0x3fff == 0`, so the padding page
   `[0x14b3c0000, 0x14b3c2000)` sits entirely above the image and overlaps nothing.
   The general case is covered by running the conflict checks against the padded
   span, which is what ml1211 does.

So `ml1211` is still the right change, but for the narrower reason in (3)--(4),
not because it explains the 28,416 lines. Whether it also ends the march is what
the next run has to measure -- and it can, because `ml1212` now logs the quiet
refusals that made the sample unrepresentative in the first place.

### ml1212: the silent refusals are logged

`[fixed-map] #n guest base=... low14=... is not host-page aligned -> mapping
... instead (ml1211)` for the first 8 padded requests, and
`[fixed-map] #n mach <nospace|failed|success> base=... size=... res=...` for the
first 12 Mach outcomes, then every 4096th of each. The next run therefore answers
in a handful of lines: whether the hunt starts at `0x14b3c2000`, how many
requests were padded, and where the arena finally landed.

### The first request, computed from the PE header (no log, no device)

`tests/host/check-fixed-base-alignment.py` now derives the first request from
`Reference/forzahorizon6.exe` instead of asserting it:

```
SizeOfImage            0xb3c0000
image base             0x140000000
base + 0x2000 + SizeOfImage = 0x14b3c2000
   & 0xfff  (4 KB)  = 0x0     -> a legal Windows request
   & 0x3fff (16 KB) = 0x2000  -> what the old guard refused
```

and the padded span starts at `0x14b3c0000`, which is exactly the image end, one
free host page above the image. So:

- the request is legal and Windows honours it;
- the old guard refused it, because the host cannot express 4 KB granularity;
- padding is safe here for a structural reason (the image ends on a host page
  boundary), not by luck, and the test asserts that boundary;
- if the arena is granted at `0x14b3c0000` on the next run, the hunt ends on its
  first attempt instead of ~28,000.

The test also verifies that `0x14b3c0000` does not reach back into the image,
which is the failure mode the original guard was written to prevent.

## 2026-11-19 — reading the actual loop bytes: two hypotheses die, one sharpens

Disassembling the arena hunt instead of inferring it from the logs settles three
things at once.

### 1. The first request is `0x14c3c3000`, not `0x14b3c2000`

The loop adds the step **before** its first call:

```
1453cb253: movq  0x14ab885f0,%rbx        ; MBI.BaseAddress
1453cb25a: addq  $0x2000,%rbx
1453cb261: addq  0x14ab885f8,%rbx        ; + MBI.RegionSize
1453cb268: andq  %rdi,%rbx               ; & page mask
1453cb26b: cmpq  %r13,0x14ab88598        ; arena already allocated?
1453cb272: jne   0x1453cb35f
1453cb278: movl  $0x1001000,%r14d        ; step
1453cb27e: addq  %r14,%rbx               ; <-- hint += step
1453cb281: movl  $0x40,%r9d              ; PAGE_EXECUTE_READWRITE
1453cb287: movl  $0x3000,%r8d            ; MEM_COMMIT|MEM_RESERVE
1453cb28d: movq  %r14,%rdx
1453cb290: movq  %rbx,%rcx
1453cb293: callq 0x1454f64d4             ; VirtualAlloc
1453cb298: movq  %rax,%rdi
1453cb29b: movq  %rax,0x14ab88598        ; remember the arena
1453cb2a5: je    0x1453cb27e             ; retry with another step
```

so `0x14b3c2000 + 0x1001000 = 0x14c3c3000`, which is **exactly the address the
stock-Wine control run granted**. Everything earlier in this document that said
the first request is `0x14b3c2000` is off by one iteration and is corrected here
(the test now derives both values from the PE header and asserts the `+STEP`).

### 2. The far-arena theory is falsified: the granted address cannot matter here

After the grant, the arena is used only through a register:

```
1453cb2f5: movq  0x14ab88598,%rdi        ; rdi = arena base
...
1453cb327: movq  %rax,(%rdi,%rbx,8)      ; fill first 4 KB with PRNG output
...
1453cb345: leaq  (%rbx,%rdx),%rcx        ; rcx = arena + offset
1453cb34c: callq 0x145eaa37c             ; transform one 4 KB block
1453cb351: addq  %rdi,%rbx               ; offset += 0x1000
1453cb354: cmpq  %r14,%rbx
1453cb357: jb    0x1453cb33e             ; until 0x1001000
```

There is no `rel32` between the image and the arena — the base is loaded and
`lea`-computed at run time. So placing the arena 480 GB away
(`0x706f2d0000`) cannot break any reach, and **moving the arena next to the image
will not by itself change the `#UD`**. The hypothesis that the far arena causes
the undecrypted call is dead; do not spend another device run on it. (The 4 KB
block loop above is arena initialisation, not image decryption — the image's
ciphertext at `image+0x537099c` is not touched by it.)

### 3. The sharpened question: who owns the space right after the image?

Because the first request is `0x14c3c3000`, the alignment check never blocked
progress: with a 16 MB step, **every fourth hint is host-page aligned anyway**, so
Mach was consulted throughout and the walk still advanced. On stock Wine the very
first request succeeded. On iOS the arena ended up at `0x706f2d0000`.

So the space just above the image is not available on iOS — and the interesting
part is *who* took it. Until now that was unanswerable, because the three
refusals inside `map_fixed_area` (view tree, WoW window, thin arena) returned
before the failure label and logged nothing at all. A refusal by our own
reservation is indistinguishable in the log from a genuine `KERN_NO_SPACE`, and
that difference decides whether this is a Madeira layout bug or a kernel limit.

`ml1213` names them:

```
[fixed-map] refuse#1 view base=0x14c3c3000 size=0x1001000
[fixed-map] refuse#2 thin-arena base=0x14d3c4000 size=0x1001000
[fixed-map] #1 mach nospace base=0x14e3c5000 size=0x1001000 res=3
```

The next run therefore answers in three lines whether the hunt walks past our own
mappings (layout bug, ours) or past genuinely unmappable host space (kernel).

### What is still worth shipping, and what is not

`ml1211` (pad instead of refuse) stays: it is real fidelity — Windows grants
`0x14c3c3000`, we now grant a padded equivalent instead of refusing — and it puts
the arena back beside the image, matching the reference. But it is **not** the fix
for the boot failure, and the code comment says so explicitly so a future session
does not repeat the overclaim this one had to retract twice.

### The 4 KB loop after the grant is `memcpy`, not a decryptor

Resolving the thunk the arena loop calls:

```
0x14639d490 -> VCRUNTIME140.dll  memcpy
0x14639d488 -> VCRUNTIME140.dll  memmove
0x14639d480 -> VCRUNTIME140.dll  memset
```

so the loop at `0x1453cb33e` is

```c
seed = prng();                       /* 4 KB of PRNG output at arena[0]     */
for (off = 0x1000; off < 0x1001000; off += 0x1000)
    memcpy(arena + off, arena, 0x1000);
```

The arena is filled with copies of one 4 KB PRNG block. It is scaffolding --
initialisation/fingerprint space -- not a decryptor and not where the protected
code's plaintext comes from. Three consequences, all of which retire a line of
investigation:

1. Nothing writes decrypted bytes into the arena, so "the arena got a different
   address" cannot be what stops decryption.
2. The arena's *contents* are a PRNG seed, so no key material derived from the
   address is involved either.
3. Combined with §2 above (the base is only ever used in registers), **arena
   placement is fully exonerated**. `ml1211` remains a fidelity fix -- Windows
   grants `0x14c3c3000`, we should not refuse a request Windows accepts -- but the
   arena hunt is no longer the leading suspect, and it was the leading suspect for
   several sessions. Demoted on evidence.

### Export prologues: closed by measurement across the whole bundle

The thunk question kept returning because each answer was a count in prose. Measured
across every shipped PE instead (and pinned by
`tests/host/check-export-prologues.py`, so it stays measured):

| module | machine | exports | hotpatch prologue | bare `ff 25` |
|---|---|---|---|---|
| `arm64ec-windows/kernel32.dll` | `0x8664` | 1358 | 795 | **0** |
| `arm64ec-windows/user32.dll` | `0x8664` | 1303 | 206 | **0** |
| `arm64ec-windows/imagehlp.dll` | `0x8664` | 107 | 3 | 69 |
| `x86_64-opengl/opengl32.dll` | `0x8664` | 381 | 0 | 19 |

Two things follow. First, the DroidDeck patch's target is ARM64X (`machine == 0xAA64`,
`fixup_arm64x_import_thunks` returns early otherwise), and the modules this game runs
under are plain `0x8664` with **no bare thunks at all** -- so the patch's absence from a
build would not change Forza's view of `kernel32`/`user32` even if it were absent (it is
in fact present in `wine/tools/winebuild/spec32.c`, and the test asserts that).

Second, the two modules that *do* carry bare thunks are both exonerated, but for
different reasons, and the difference matters for future titles:

- `imagehlp.dll`'s 69 are real, but the game imports only `MapAndLoad` and
  `UnMapAndLoad`, and both are genuine `48 8b c4` bodies. Re-measured this session
  rather than taken from the earlier note.
- `opengl32.dll`'s 19 hit a *different* situation: they are the imports of a title that
  opens GL through Wine. Forza is Direct3D 12 and never loads it, so it is not a Forza
  finding -- but it is a latent one for any protected GL title, and it is recorded here
  so a later session does not rediscover it as a Forza cause.

### Re-checked: the ARM64EC export-thunk prologue is already correct (795/797)

The DroidDeck reference's own README says the one Wine fix its anti-tamper needs is
`wine/spec32-arm64x-import-thunk.patch`: Forza hashes the first bytes of *exported*
Windows functions, x86-64 emits the standard 8-byte hotpatch prologue
(`48 8d a4 24 00 00 00 00`), and ARM64EC used to emit a bare `jmp *__imp(%rip)`
instead, which the game read as a hook.

That is worth re-checking because the earlier falsification in this document
("0 bare ff 25 thunks among 592 imports") measured the game's **imports**, not the
**exports** of the DLLs the game inspects. Different question. Measured now, from
the shipped binaries:

```
kernel32.dll  machine=0x8664 exports=1358  hotpatch-prolog=795  bare-jmp=0
user32.dll    machine=0x8664 exports= 983  hotpatch-prolog=209  bare-jmp=0
ntdll.dll     machine=0x8664 exports=1473  hotpatch-prolog=  0  bare-jmp=0
```

DroidDeck 11-12.3 ships "797 of them" and this build has 795 -- two more in a
different toolchain revision, but the same shape, and **zero bare `jmp` exports**
anywhere in kernel32 or user32. So the patch's effect is already present upstream
in our Wine and is not the missing piece. Thread closed with evidence rather than
by assumption.

`ntdll.dll` has no hotpatch-shaped exports at all; if a future trace shows the
scan touching ntdll's export prologues rather than kernel32's, that is a different
investigation and this table is its starting point.

## 2026-11-19 — a component's environment never reached a launch at all (ml1214)

**Corrected same day: the first version of this section was wrong.** It claimed the
FH6 FEX preset "had never been in effect on iOS" and treated that as the premise-breaking
finding. That is false. The preset *was* in effect on 15 Nov (the 11:17 and 11:37 runs,
507 `[alloc-fail]` and 10 `c000001d` each), and the comparison that "proved" it fatal was
already retracted at line 552. What is actually true is narrower, and provable.

### The measurement

The device keeps two `state.json` files, and only one of them is live. Reading the wrong
one is itself a trap worth recording:

| Path | What it is |
|---|---|
| `Documents/Applications/com.willfaust.madeora.app/state.json` | a **stale copy**; the app does not read it. Holds the old twelve-key FEX preset. |
| `Documents/Data/Application/EDAFB512-…/Documents/Components/state.json` | **the live one** under LiveContainer. |

The live file had, at the 2026-11-18 22:44 launch:

```
FH6-iOS-1.4-fex-fex  enabled=true  environment: 5 keys, 0 of them FEX_*
    PROTON_NO_ESYNC=1 PROTON_NO_NTSYNC=1 VKD3D_FEATURE_LEVEL=12_2
    VKD3D_SHADER_MODEL=6_9 WINE_FAST_YIELD=1
```

That is commit `e34deab`'s deliberately emptied preset, installed 22:33 — exactly the
configuration that commit verified. And the 22:44 launch logged:

```
[22:44:25.031] [INFO] [wcp-env] no enabled component exports an environment
```

**Zero of the five keys were exported.** Not the FEX ones — they were correctly absent —
but `VKD3D_FEATURE_LEVEL=12_2`, `VKD3D_SHADER_MODEL=6_9`, `WINE_FAST_YIELD=1` and the two
`PROTON_NO_*SYNC` too.

### Why

`WCPLaunchEnvironmentStore` is the non-isolated snapshot `applyEnvironment()` reads. It was
filled only as a side effect of `WCPComponentsModel` being created
(`private init() { reload() }`), and that model is created only by the Components settings
screen or an install. Launch a game without opening that screen and the snapshot stays
empty. That is why `ml1254`'s line reads the same whether nothing is installed or something
is installed and unread — the distinction it existed to make was never available.

So **every experiment that changed a component's `environment` after `ml1254` measured
nothing**, unless the Components screen happened to have been opened in that app process
first. That is the real finding: not that the preset matters, but that the channel the
preset travels on was dead.

### The fix

The store now reads the live `state.json` itself when nothing has primed it, with the same
merge rule as the model (enabled only, ordered by id, later id wins) and a minimal decoder
so a future component field cannot silently empty it. A legitimately empty publish still
counts as an answer, so the disk read cannot resurrect stale keys. The empty line now also
reports `(state.json has N component(s), M enabled)`.

### What this does *not* claim

It does not revive the FEX preset as a suspect. Under the bug, FEX ran on its own defaults
(`SMCChecks=mtrack`, multiblock off — visibly, from the `Add SMC interval` lines); on 15 Nov
it ran with the twelve-key preset. Both produced the same `#UD` at `0x537099C`. Two
configurations, same failure, so the preset is not the lever — which is what `aa06cce` and
`e34deab` concluded, and this does not contradict them.

What it does mean is that after `ml1254` the maintenance path for a component's environment
could not be trusted, so the *next* environment experiment is the first one whose result can
be believed.

### State of the change

* build 36, `ml1214`/`ml1217`, deployed in place with `tools/deploy-app-dylib.sh`
  (prefix and every PE DLL untouched).
* `tests/host/check-wcp-env-prime.py` pins the invariant: the store loads state.json,
  `set()` marks it primed, both merges are the same rule, the store reads the model's own
  path, the empty line explains itself, and the export still precedes `configureLaunch()`
  (which returns early for a Dock-launched Steam game — the FH6 case).

### The line that settles it

The next launch log must contain, before FEX prints its TSO line:

```
[wcp-env] PROTON_NO_ESYNC=1 PROTON_NO_NTSYNC=1 VKD3D_FEATURE_LEVEL=12_2 ...
```

`tools/fh6-fex-env.sh` reads it and prints a verdict. If it still says "no enabled
component exports an environment" with a non-zero count, the export runs after FEX has
already read the process environment, which is a different bug — and the count in that line
says so.

### Why `full` is not a preference here: `mtrack` needs a write trap iOS keeps losing

`Source/Windows/Common/InvalidationTracker.cpp` already carries the chain, written
down during earlier sessions without the connection being made:

```
DroidDeck: one mapping, mprotect in place, SMCChecks=full. iOS has a PE
view plus a pool copy; a host mprotect without EXEC is reported here and
used to drop the SMC interval the guest just armed with
VirtualProtect(PAGE_EXECUTE_READWRITE). FH6 17:20: Add SMC on ntdll .data
71F3372000-71F3374000 then via=protect of the same 8 KB ..., then empty VEH
at the still-encrypted EA prologue.
```

Mechanically, the two modes observe a guest's in-place code write in completely
different ways:

* **`mtrack`** write-protects the translated code page (`RWXIntervals`, 16 KB trap
  pages on iOS) and relies on the write faulting so `HandleRWXAccessViolation` can
  invalidate the block and unprotect the page. It is the only thing that
  invalidates.
* **`full`** leaves the page writable and has every block compiled from writable
  code validate its own bytes before running (`Core.cpp`: `CONFIG_SMC_FULL ||
  Block.ForceFullSMCDetection` → per-block check). No trap, nothing to lose.

So `mtrack` is correct only while the trap is intact. The comment above records a
path where it is not: our iOS split of a guest RWX region into a PE view plus a
pool copy makes a host `mprotect` without `EXEC` report a protection change that
the guest did not make, and that notification **removes the very SMC interval the
guest armed a moment earlier**. `ml1267` saw it, a 64 KB keep-guard was added, and
the same 8 KB range still lost its interval.

Losing the interval is silent and one-way: the protector's write no longer faults,
`HandleRWXAccessViolation` never runs, no block is invalidated, and FEX keeps
executing the translation it built from the ciphertext. That is a `#UD` on bytes
that are not valid x86 — and if the protector re-encrypts after each attempt, the
page reads as ciphertext again at fault time, which is what `eae96be61448897c` is.
The "decryption never ran" framing and this one are the same observation seen from
two sides; `full` makes the question moot because the bytes are checked, not trapped.

This is squarely platform fidelity: our own memory-split bookkeeping, on a code
path that the working reference does not exercise at all. It is not a verdict about
emulation and nothing about it is evasion.

**The decisive test is now cheap, but it is not untried**: `ml1214` makes a component's
environment actually reach the process, so the `full`/`multiblock` configuration can be
selected with one `.wcp` push (`tools/wcp/fh6-fex-env.json` + `push-fex-to-device.sh`) and
one relaunch, with `[wcp-env]` proving which configuration ran. It has been tried once
before — the 15 Nov 11:17 and 11:37 runs carried the full twelve-key preset — and those
produced the same `#UD` (10 `c000001d` each). But that was before this branch's
SMC/RWX work (`ml1267`, `ml1270`, and the pool-alias decode path), so the trap-loss
described above may not have existed yet in that form. That is the hypothesis the next run
tests; it is not a claim that the configuration has never run.

## 2026-11-19 — read statically: nothing in the call chain decrypts the entry

The doc has said for weeks that the decision "has to be found by reading the initialiser
(`0x53cadac`, real setup call `0x53cae94 -> 0x535ae50`)". Read it. What it says is not what
was assumed.

### The only reference to the entry is a static-initialiser stub

`tools/pe/find-protected-entry-refs.py` finds exactly one static reference to
`0x14537099c` in the whole image: a `call rel32` at `0x536d6f1`. No vtable, no data
pointer, no `lea`. The enclosing function is plaintext and tiny
(`tools/pe/disasm-pe.py func 0x536d6f1`):

```
0x536d6b4  sub  rsp, 0x28
0x536d6b8  cmp  byte ptr [0x14AB88115], 0     ; one-time guard
0x536d6bf  jne  0x536d6f6                     ; already ran -> skip past the call, ret
0x536d6c1  mov  byte ptr [0x14AB88115], 1
0x536d6c8  mov  ecx, 0x18
0x536d6cd  call 0x1454f24e4                   ; operator new(0x18)
0x536d6d7  test rax, rax
0x536d6da  je   0x536d6f1                     ; allocation FAILED -> still calls the entry
0x536d6dc  ... zero the 0x18 bytes ...
0x536d6eb  call 0x1453cadac                   ; the "initialiser" this doc pointed at
0x536d6f1  call 0x14537099c                   ; the protected entry, unconditionally
0x536d6f6  add  rsp, 0x28
0x536d6fa  ret
```

This is MSVC's dynamic-initialiser shape for a global object. Two facts follow:

1. **The entry is reached during CRT static initialisation**, not from game logic. That is
   why the fault lands "within one second of the module loading" in every log.
2. **Nothing gates the call.** The only branches are the once-per-process guard and an
   allocation-failure path that falls *through* to it. There is no `if (decrypted)` check
   in the caller, so "a check in the caller skips decryption" is not the shape of the bug.

### The callee chain does not decrypt either

`0x53cadac` is a large constructor: it builds container objects with `operator new` and
`memset` and calls `0x535ae50` at `0x53cae94`. That callee, read whole
(`tools/pe/disasm-pe.py by-rva 0x535ae50 --len 0x120`), is a one-time init that builds three
intrusive lists and seeds a PRNG:

```
xchg [0x5829342], rcx ; rcx=1     ; once-guard, same pattern as the stub
cmp  rcx, 1 ; je  epilogue
... operator new(8/0x10/0x30/0x38), link the nodes ...
call 0x1454f6244                  ; a tick/seed source, twice
... xor-shift mixing, pshufd/paddq, mul by 0xa378ebbf957e4c25, mod 0x270f (9999) ...
```

Not one store to the `0x5370000` page, no `VirtualProtect`, no `memcpy` toward the entry.
So the chain that runs immediately before the call does **not** write plaintext over the
entry, and `0x537099c` is still the on-disk ciphertext when the call happens. Which is what
the device log says.

### It is the *second* initialiser, and the first is a CRT thunk

The pointer to the stub is at `.rdata` rva `0x639e4c0`; the array really starts at
`0x639e4b8` (the qword before it is `0`, the range terminator `_initterm` walks to):

```
entry[0]  rva 0x5a66204   ; sub rsp,0x28; call 0x5a669c0; call 0x415f50; jmp 0x5eaa33a
entry[1]  rva 0x536d6b4   ; the protected-entry stub
entry[2]  rva 0x92b770
```

`0x415f50` is `xor eax, eax; ret`. Entry [0] is CRT startup plumbing, not a decryptor.

**So when the encrypted entry is called, exactly one static initialiser has run, and it is
the C runtime's own.** No application initialiser had a chance to write the `0x5370000`
page. That closes "read forward from `0x53cadac`": there is nothing forward of it, because
it is the first application code of all.

### What this rules out, and what it leaves

Ruled out: "the caller decided not to decrypt", and "an earlier static initialiser decrypts
first". The call is unconditional, its callee is the wrong kind of code, and it is the
first application initialiser to run.

That leaves two shapes, both testable:

1. **A DLL does it.** A statically imported DLL's `DllMain` runs before the exe's
   initialisers, and an external loader decrypting an exe's `.text` in place is a known
   design. It is the only way plaintext can appear before entry [1]. Test: log
   `0x537099c` before and after each module's `DllMain`.
2. **The bytes are not code at all.** `ea` is invalid in 64-bit mode, and the device faults
   at `0x0d4400000`, not at the entry — a far jump to a bogus selector. If `0x537099c` is
   obfuscated *data* that a later stage rewrites, the bug is that stage.

`ml1215`'s `[code-split]` line separates them cheaply: PE view plaintext with a ciphertext
pool copy means shape 1 happened and our mirror is stale; both ciphertext means shape 2.

Both TLS callbacks (`0x5a658c0`, `0x5a65e98`) are MSVC CRT thread attach/detach, not
protector code, so they are not the third possibility.

This is still the same boundary as always: reading our own binary and our own loader
ordering, not defeating a check.

## 2026-11-19 — "the bytes are still ciphertext" never distinguished two bugs (ml1215)

This corrects a claim that has been treated as settled since the first sessions.

### What the diagnostic actually reads

The fault report's `[guest-code]` line, written as `ml333`, has been the evidence
for "decryption never runs":

```
[guest-code] rev=ml333 pool_rip=0x15cebc99c (PE 0x14537099c): ea e9 6b e6 14 48 89 7c ...
```

It reads **only the pool copy**. `pool_rip` is `ios_jit_translate_addr(guest_rip)`,
the `ml1270` fetch alias: iOS cannot grant W+X on a PE image page, so a store to
such a page is Mach-emulated into a copy, and `IosJitSMCFetch` hands the decoder
that copy instead of the PE mapping (`Frontend.cpp`, `AdjustedInstStream`). The
`[entry-invalid] bytes=` line that agrees with it reads the same
`AdjustedInstStream`, i.e. the same copy.

So the log has never shown the PE view at fault time. Two very different bugs
produce this exact output:

1. the protector has not written the plaintext yet — the original reading, and
2. the protector wrote the PE view, the store never reached the pool copy, and
   FEX keeps decoding the copy's ciphertext.

Case 2 is the more interesting one, because it means the decryption *did* run,
FEX never saw it, and no amount of control-flow archaeology on the protector will
find the problem — it is ours.

### The instrument

The fault report now reads both views, prints both, and states a verdict:

```
[code-split] ml1215 guest=0x14537099c pool=0x15cebc99c pe=yes pool=yes agree=NO
[code-split]   PE  : <16 bytes at the guest address>
[code-split]   POOL: <16 bytes at the fetch alias>
```

`agree=NO` on a plaintext/ciphertext pair names the pool-coherency bug outright.
`agree=yes` with ciphertext on both retires the split and leaves the protector's
control flow as the only remaining explanation. Rate-capped at 4 because it runs
on a fatal path. `tests/host/check-code-split.py` keeps it dual-sourced and
explicit, and keeps the `ml333` line so older logs stay comparable.

### What is still true

The fault is unchanged and reproducible: `guest rip 0x14537099c`,
`[entry-invalid] decoded=1 bytes=ea e9 6b e6 ...`, `kr=1(INVALID_ADDRESS)`
`addr=0xd4400000`, `entryprot=5 nowprot=5`, on an `entry block` — a fresh decode,
not a stale translation. That last part is why `SMCChecks=full` cannot be expected
to fix this symptom on its own: a block validated against ciphertext is still
ciphertext. `full` matters because the reference needs it and because `mtrack`'s
trap is what iOS demonstrably loses on RWX pages (above), but the bytes-not-yet-
written question is orthogonal, and the split is now the cheapest thing that could
explain it.

## 2026-11-19 — the dylib iteration loop (ml1216)

Not FH6-specific, but it is what the next FH6 experiment costs.

Every library the app loads lived only in the bundle, and the bundle is read-only
at runtime, so changing one meant rebuilding and reinstalling the app:

```
d3d12/libmetalirconverter.dylib     DXIL/DXBC -> Metal
gl/libMoltenVK.dylib                Vulkan (already overridable via madeira.cfg)
gl/libOSMesa.dylib
gl/libvulkan_kosmickrisp.dylib
```

The converter is the worst case: ~200 KB, it changes more often than anything else
in the stack, and nothing about it needs the app rebuilt. Now:

* `tools/wcp/make-library-wcp.sh <name> <env-var> <dylib>` packages it as a
  `.wcp` whose `environment` maps that variable to `${component}/files/lib/...`;
* the importer infers `Kind.library` from the `.dylib`, links nothing into the
  prefix, and leaves the payload in the component's own folder;
* `${component}` resolves to that folder at launch (`resolveComponentToken`), so a
  package is not tied to an install's data-container path or a reinstall;
* `MADEIRA_D3D12_CONVERTER` is honoured by `ir_load_once`, which names the file it
  loaded (`[madeira-ir] converter from component: ...`) and falls back to the
  bundle if the component's copy will not load.

That last line is the one to check in a log: it is the difference between "the
converter is wrong" and "the converter I pushed was never used", which is the same
class of mistake as `[wcp-env]` printing the same sentence for two different
causes.

The loop is now: edit, build the dylib, push one `.wcp`, relaunch, read the log.
No app rebuild, no reinstall, prefix untouched.

### State

Build 35 deployed in place (`tools/deploy-app-dylib.sh`). Suite: 286 pass with
the pre-existing environmental failures unchanged (`check-desktop-mode` cannot
invoke local `cc`; the rest are the 24 long-standing host-only ones).

## What the fault actually is, and the Wine probe nobody had looked for (2026-11-19)

This round was done entirely offline against `Reference/forzahorizon6.exe`, so
nothing below depends on a device being free. Four earlier statements were
wrong or incomplete; each is corrected with the evidence that overturns it.

### 1. The call order is not "arena, then protected code" — it is two initialisers

`image+0x536d6b4` is the CRT initialiser array's entry that starts it all, and
it is not a per-object initialiser stub:

```asm
0x536d6b8  cmp  byte ptr [rip+0x581aa56], 0   ; once-guard
0x536d6bf  jne  0x536d6f6
0x536d6c1  mov  byte ptr [rip+0x581aa4d], 1
0x536d6c8  mov  ecx, 0x18
0x536d6cd  call 0x54f24e4                     ; operator new(24)
0x536d6da  je   0x536d6f1                     ; on failure, still call f2
0x536d6e1  movups [rax], xmm0                 ; zero the object
0x536d6e8  mov  rcx, rax
0x536d6eb  call 0x53cadac                     ; f1: allocates the arena
0x536d6f1  call 0x537099c                     ; f2: the function that #UDs
```

So `f1` is `image+0x53cadac` (the constructor the earlier notes already found)
and `f2` is `image+0x537099c`. `f2` is **not** a decryptor: it is a second
once-guarded initialiser of exactly the same shape, whose own entry guard is
readable (`cmp byte [rip+0x5817775],0 / jne done / mov byte [rip+0x5817768],1`
at `+0x28`). The fault is on `f2`'s **first byte**, not deep inside a function.

### 2. The five faulting bytes are an encrypted entry head, and their plaintext is provable

At `image+0x537099c` the file holds `ea e9 6b e6 14`, and the very next byte is
the start of a textbook MSVC prologue:

```
image+0x537099c: ea e9 6b e6 14 | 48 89 7c 24 10 55 48 8b ec 48 83 ec 60 ...
                                 mov [rsp+10h],rdi / push rbp / mov rbp,rsp / sub rsp,60h
```

Five bytes is exactly the width of a `jmp rel32`, so the natural reading is a
detour slot. It is not: the function's **epilogue proves the missing bytes**.
`+0x15a` has

```
48 8b 5c 24 70   mov rbx,[rsp+70h]
48 8b 7c 24 78   mov rdi,[rsp+78h]
48 83 c4 60      add rsp,60h
5d c3            pop rbp / ret
```

With `push rbp` (rsp-=8) and `sub rsp,60h`, `[rsp+70h]` at the epilogue is
`[entry_rsp+8]` and `[rsp+78h]` is `[entry_rsp+10h]` — precisely where
`mov [rsp+8],rbx` and `mov [rsp+10h],rdi` save them. The prologue already
contains the `rdi` save; the missing first instruction is therefore
**`48 89 5c 24 08` (`mov [rsp+8],rbx`)**.

The XOR of ciphertext and that plaintext gives the keystream for this address:
`a2 60 37 c2 1c`. It is not reused: `ea e9 6b e6 14` occurs **once** in the
whole image, so the stream is per-address.

### 3. The body is not ciphertext, and "the decryptor never ran" is the wrong model

> **Partly superseded later on 2026-11-19.** The 5 bytes are right, and this
> function's body really is plaintext. The wider claim is not: there *is* an
> outer decryption pass over 4,538 functions, and its algorithm is now known.
> See the final section of this file. Read the paragraphs below as a description
> of *this one function*, not of the image.

Walking the PE exception directory (`.pdata`, 414,805 `RUNTIME_FUNCTION`
entries) shows **4,538 functions whose first byte is `0xEA`**. Only one of them
is `0x537099c`. Disassembling each from `BeginAddress+5` to `EndAddress` and
asking what fraction decodes:

* 4,521 bodies desynchronise immediately — genuinely encrypted.
* `0x537099c` decodes **18%**: plaintext prologue and control flow with short
  4–5 byte opaque runs between them. Its epilogue's opaque run `9a f5 59 41 7f`
  sits exactly where a 5-byte `call rel32` (to `__security_check_cookie`,
  whose `48 8b 4d f8 / 48 33 cc` is right before it) belongs.

So the protection encrypts **entry heads and selected immediates**, not whole
functions, and at `0x537099c` only five bytes are outstanding. That is a much
narrower fault than "the whole function is still ciphertext", and it means a
whole-image decrypt is not what is missing.

### 4. There is no packer stub, and no relocation or overlay to explain it

* `AddressOfEntryPoint` = `image+0x5a66394`, plain `sub rsp,28h / call / add rsp,28h / jmp`
  — an untouched `mainCRTStartup` thunk.
* Both TLS callbacks (`image+0x5a658c0`, `image+0x5a65e98`) are stock MSVC
  `_tls_callback` destructor walkers, not the packer.
* `.reloc` has **no** entries in `0x5370980..0x5370b20`, so the bytes are not a
  rebasing artifact.
* The 14,808-byte overlay after the last section is a PKCS#7 `signedData` blob
  (Authenticode), entropy 7.58, not a key table.

### 5. The protector detects Wine by hashing export names — `wine-flag=00` is wrong

`image+0x53e2a50` is an export-presence probe. It walks the loaded-module list,
parses each module's export directory from `e_lfanew`+`0x88`, and hashes every
export name:

```
0x53e2aa2  mov  r13d, 0x811c9dc5          ; FNV-1a 32-bit basis
0x53e2b1e  cmp  dil, 0x19                 ; tolower() of an ASCII letter
0x53e2b2c  imul rsi, rdx, 0x1000193       ; 32-bit FNV prime, 64-bit accumulate
0x53e2b3f  cmp  rsi, r14                  ; r14 = the name being looked for
0x53e2bd0  cmp  eax, 2
0x53e2bd3  sete al                        ; return 1 if found, 0 if not
```

With `r14 = 0x0b2dc38a8e4baecd` the hash resolves to
**`wine_get_unix_file_name`** — a Wine-only kernel32 export. The caller then
branches on it:

```
0x53caedb  cmp  byte ptr [rax], 0
0x53caede  jne  0x53cb01b          ; found -> skip the detour/import-hook block
```

So the protector **positively detects Wine**, and the earlier `wine-flag=00`
reading came from somewhere else. This is a detection verdict about emulation,
so per the standing boundary it is reported and **not** worked around. Two
reasons not to chase it:

* The branch it controls is only the detour/import-hook install
  (`0x53caee4..0x53caf89`), not any decryption.
* **The working reference is Wine too.** DroidDeck runs the same Wine+FEX stack,
  so it reports `wine_get_unix_file_name` present and takes the same branch.
  A gate both platforms take cannot explain a difference between them.

Scanning every `movabs` immediate in `.text`/`.rdata`/`.data` for a member of
that hash space (`tools/fh6-hash-probes.py`) finds **91 distinct probes in 96
sites**: `GetAdaptersInfo`, `BluetoothFindFirstRadio`, `EnumDisplayMonitors`,
`FindFirstVolumeW`, `GetCurrentHwProfileW`, `GetConsoleWindow`,
`GetComputerNameExW`, `WinVerifyTrust`, `LdrRegisterDllNotification`,
`RtlDosPathNameToNtPathName_U`, and so on — a standard anti-VM/sandbox
inventory, plus `wine_get_unix_file_name` at three sites. All of them are
*presence* checks over the module list, and every one of those exports exists in
Wine on both platforms, so none of them separates the two.

`WinVerifyTrust` is worth noting because the file carries an Authenticode
signature (section 4): a signature verdict under Wine is a plausible later
suspect, and unlike the Wine probe it is a *value*, not a presence, check.

### 6. The 28,416 refusals are real occupancy, not "XNU refuses on principle"

The previous entry concluded the hunt was normal Mach behaviour because a fresh
process refuses `VM_FLAGS_FIXED` at `0x180000000` while accepting
`FIXED|OVERWRITE`. The measurement reproduces (`tests/host/probe-fixed-map.c`),
but the conclusion does not:

```
0x14c3c0000  FIXED=ok                FIXED|OVERWRITE=ok
0x70512c0000  FIXED=ok                FIXED|OVERWRITE=ok
0x180000000  FIXED=KERN_NO_SPACE(3)   FIXED|OVERWRITE=ok
0x200000000  FIXED=KERN_NO_SPACE(3)   FIXED|OVERWRITE=ok
0x300000000  FIXED=KERN_NO_SPACE(3)   FIXED|OVERWRITE=KERN_PROTECTION_FAILURE(2)
0x600000000  FIXED=KERN_NO_SPACE(3)   FIXED|OVERWRITE=ok
```

`0x70512c0000` (483 GB) accepts a plain fixed map; `0x180000000` (6 GB) does
not. "Most of the space is refused" is therefore the wrong description.
`tests/host/probe-fixed-map-regions.c` shows why — the refusing bands are
occupied:

```
0x180000000: region [0x180000000,0x1f2000000)  tag=32 prot=1/1 share=5 resident=0
0x300000000: region [0x2e8000000,0xfc0000000)  tag=32 prot=1/1 share=5 resident=0
```

Tag 32 is a read-only **system reservation**: 1.8 GB and 55 GB of it. Not ours,
not remappable without `OVERWRITE`, and present on any iOS/macOS process.

Within FH6's actual probe band the split is:

| band | owner |
|---|---|
| first ~60 probes, `0x14c3c0000`..`0x180000000` | **our RX JIT pool** (`[0x14c000000,0x180000000)`, logged as `RX pool at 0x14c000000`) |
| `0x180000000`.. and most of the middle | system tag-32 reservations |
| last probes, `0x6fd1241000`, `0x7011281000`, `0x70512c1000` | **our RW pool** (`[0x7021250000,0x7055250000)`) |

The hunt ends at `0x70732e0000`, which is the first free 16 MB span past our RW
pool. So a large share of the walk is a layout difference **we** create: our JIT
pool sits immediately above the image and the arena lands 478 GB away.

`ios_fixed_trace` (ml1213) already names the refuser — `refuse:view`,
`refuse:wow-window`, `refuse:thin-arena`, or the raw Mach result — for the first
24 of each kind. The 22:44 log predates it, so the next run resolves "ours or
Mach's" per probe for free, with no new code.

### Reproducing all of the above

```
python3 tools/fh6-disasm.py 0x53cadac 0x53cb240      # f1, image-relative or full VA
python3 tools/fh6-protected-entries.py               # the 0xEA population
python3 tools/fh6-entry-bodies.py                    # encrypted vs plaintext bodies
python3 tools/fh6-import-audit.py                    # imports, ordinals, ROR13 probes
python3 tools/fh6-hash-probes.py                     # the 91 FNV-1a export probes
cc -o /tmp/pf tests/host/probe-fixed-map.c && /tmp/pf
cc -o /tmp/pr tests/host/probe-fixed-map-regions.c && /tmp/pr
```

### What this changes for the next attempt

The fault is five bytes at `0x537099c`, in a function that is otherwise
plaintext, called from a CRT initialiser whose identity and caller are now
known. The protector is not a classic packer and does not need a whole-image
decrypt. The open question is narrower than it was: **which step is supposed to
write `48 89 5c 24 08` over those five bytes, and why does it not run here when
it does under DroidDeck?** The Wine probe is explicitly *not* that step.

## 2026-11-19 — the outer cipher is broken, and the decryptor has a silent skip gate

This supersedes the reasoning in §3 above, which was right about the 5 bytes and
wrong about the model. There *is* a decryption pass, it is in `f1`
(`image+0x53cadac`), it has a known algorithm, and it can be skipped without any
error. Everything below is measured from `Reference/forzahorizon6.exe` and is
pinned by `tests/host/check-fh6-cipher.py`.

### The algorithm

Each protected region is XORed with a stream generated from a 64-bit LCG:

    seed            = ((len ^ KEY) * MULT) mod 2**64
    keystream[0..7] = seed
    keystream[n+1]  = keystream[n] * MULT          (one per 8 plaintext bytes)
    tail            = remaining (len & 7) bytes, taken low-to-high from the next word

    MULT = 0xda942043da942043        (an immediate at image+0x53cc23d)
    KEY  = 0xfdfd7759bd295b75        (recovered from ciphertext; see below)

`len` is the length of the region, and the seed depends on nothing else — not on
the address, not on a nonce. Two regions of equal length therefore share a
keystream. That is what made the key recoverable without ever running the code.

### The evidence, and why it is not a coincidence

- `f1` loads `0xda942043da942043` and multiplies a register by it inside each
  decrypt loop (`imul rax, rbx` at `+0x53cc2d9`), which fixes the algorithm shape.
- Assuming `len` is the `.pdata` extent, one value of `KEY` reproduces the first
  qword of **4,242 of the 4,538** protected heads exactly, against an empirical
  candidate set taken from the image's own 410,267 plaintext functions. A wrong
  key produces a flat histogram; this one has a single dominant bin.
- Decrypting whole bodies gives **4,335 of 4,538 (95.5%)** buffers that linear
  disassembly consumes with no gap. The commonest decrypted head is
  `40 53 48 83 ec` (`push rbx; sub rsp,20h`).
- `KEY` is *not* in the file's initialised data: `f1` reads it from `.bss` at
  `[0xab7ef50]`, which is filled at runtime from the protector's container. So
  the key had to be recovered, not read — which is also why it is worth writing
  down that a rebuild may carry a different one.

`tools/fh6-decrypt.py` applies this and writes a decrypted copy for reading. It
does not touch what the game loads; this is analysis, not patching.

### What actually writes the five bytes at `0x537099c`

`f1` does not decrypt a flat image. It asks a container for four directories and
then walks directory 3 as a linked stream of variable-length entries:

    lookup(obj, 3) -> {ptr, count}
    for each entry (rsi):
        if entry.type != 0x15 and != 0x16: advance, do nothing
        dst = image_base + entry.offset
        if entry[+0x18] != ~entry[+0x20]:  log/record and * skip this entry *
        memcpy(dst, entry + 0x31, entry.len)
        XOR dst[0..len) with the LCG stream seeded by entry.len

That `memcpy`, at `image+0x53cc28d`, is the only variable-length write into the
image in the whole initialiser, and it is followed immediately by the XOR. So the
repair of a masked entry head is **`entry.len == 5` with the container's five
bytes**, not a decryption of the five file bytes.

This is confirmed negatively: no region length below 2**24 and no 8-aligned
mid-region offset reproduces the keystream at `0x537099c` (`a2 60 37 c2 1c`). The
five bytes at `0x537099c` are therefore **not ciphertext of this cipher at all** —
they are a mask applied over an otherwise plaintext function, which is exactly
why the body reads as valid code at `+5`.

Two consequences worth stating plainly:

1. The old "17 functions are plaintext with masked heads, 4,521 are ciphertext"
   split is not a second cipher. The 17 are simply entries whose `len` is small;
   the 4,521 are entries whose `len` spans the body.
2. Regions are not always one function. Solving for the true length of the 203
   bodies that do not decode at their `.pdata` extent yields lengths clustered on
   `0xc3`, `0x1c3` and `0x3c3` — one entry covering several consecutive
   functions. 19 of the 203 solve this way; the rest are mid-region members whose
   entry starts earlier.

### The skip gate, which matches the symptom exactly

At `image+0x53cc247`:

    test al, al
    je   0x53cc693        ; skip the *entire* decryption walk, silently
    test r15, r15
    jle  0x53cc693

`al` is the return value of `lookup(obj, 3)` at `image+0x53cc238`. If directory 3
is missing, the count is zero, or an entry fails its `[+0x18] == ~[+0x20]`
consistency check, the protector records the condition and carries on with an
image that is still protected — and the caller `image+0x536d6b4` then calls
`image+0x537099c` anyway. That is the observed failure: `#UD` on the first call
into protected code, with the file's bytes untouched.

Note what is *not* happening: the container signature scan at
`image+0x55103ac` aborts with `-99` when it fails, so a missing container does not
produce this symptom. The silent path is specifically the directory lookup and
the per-entry check.

### Where the container is, and is not

The container is **not in the shipped executable**. Its 0x308-byte header (8-byte
magic, 32 directories of 24 bytes, payload at `+0x308`) does not occur in
`.rdata`, `.data` or the overlay, and no literal entry stream with a valid
`type`/`[+0x18]`/offset combination exists anywhere in the file. `f1` obtains it
from a buffer produced through a file/path object shortly before the scan
(`image+0x53cbe60`..`0x53cbf01`). Locating where that buffer comes from is the
open question, and it is the one that decides whether this is a platform-fidelity
bug on our side.

### Reproducing

    python3 tests/host/check-fh6-cipher.py          # pins everything above
    python3 tools/fh6-decrypt.py --out /tmp/fh6-dec.exe --verbose

### What this changes for the next attempt

The next experiment is runtime, and it is now narrow. It is no longer "does the
decryptor exist" but:

- did `lookup(obj, 3)` return non-zero, and
- did the entry covering `0x537099c` pass `[+0x18] == ~[+0x20]`, and
- did `memcpy` at `+0x53cc28d` write five bytes there.

Any of those three failing produces the exact symptom by design, with no error
and no exception, so a log line at those three points separates them in one run.
That is a platform instrument, not an evasion: it reports what the protector did.

### A local build exists, and it is a different one

The Steam copy in the CrossOver bottle (`/Volumes/RETROBACKUP/SteamLibrary/
steamapps/common/ForzaHorizon6`, currently mid-download into `downloading/2483190`)
carries `forzahorizon6.exe` at **184,268,248 bytes**, sha256 `b94c794b…a957a`,
against this repo's reference at **184,038,360 bytes**, `b8c18ec8…d1ce5`. They are
not the same build. That is useful twice over: a second sample can test whether
the cipher and the container layout generalise, and a local run can exercise the
same code path without the phone. It is *not* evidence of a transcription error —
the reference is what the device runs.

### The instrument for that run

`[image-patch]` already fired at the end of `NtProtectVirtualMemory`, but it only
recorded requests of 16 bytes or less and stopped after 64 emissions — too narrow
for a protector that protects a whole region, and too few for a process with this
many hooks. There is now an RVA watch:

    MADEIRA_IMAGE_PATCH_TRACE=1
    MADEIRA_IMAGE_PATCH_RVA=0x537099c

With the watch set, a request is recorded whenever the named RVA falls anywhere
inside it, the sample is taken at that RVA rather than at the request start, and
neither the 16-byte nor the 64-emission limit applies. Lines are tagged `WATCH`.
Without the variable the behaviour is exactly as before, and
`tests/host/check-image-patch-trace.py` covers both.

Read the result as follows:

| What the log shows | What it means |
| --- | --- |
| a `WATCH` line at `rva=0x537099c` with `pe=48895c2408…` | the repair happened and the bytes are correct; the fault is later and elsewhere |
| a `WATCH` line with `pe=eae96be614…` | something protected the range but did not write, or wrote elsewhere |
| no `WATCH` line at all | `f1`'s entry loop never reached this RVA — look at the gate and the per-entry check instead |

That third case is the one the static work predicts, and it is decided by
`lookup(obj, 3)` and by `[entry+0x18] == ~[entry+0x20]` for the entry covering
this address — neither of which the tracer can see, because both are internal to
the protected image.

### The container's source, narrowed to an object layout

The scan buffer is not a string and not a filename. `f1` passes an object at
`[rbp+0x970]` to two trivial accessors:

    image+0x54fefe4:  ptr  = obj[+0x18] ? obj[+0x850] + obj[+0x18] : 0
    image+0x54ff964:  size = obj[+0x20] - obj[+0x850]

so the object is a **memory blob**: `[+0x850]` is its base, `[+0x18]` its length
and `[+0x20]` its end. Whatever produces it is not a path concatenation, which
also explains why nothing in `.rdata`/`.data`/the overlay matched: the container
is materialised in memory and the marker search reads its last `0x2000` bytes.

The loader then recovers the container's own base from the marker rather than
from the object:

    base    = (marker - 8) - [marker + 8]
    payload = copy of [base .. base + [marker+8])

and stores the trailing `0x28` bytes at `obj+0x5e0`. Note that the marker is
`marker-8 == ~(([marker+8] * [marker]) ^ [marker+0x10])` — the same
`~((a*b) ^ c)` shape as the per-entry check `[+0x18] == ~[+0x20]`, so both are
one integrity idiom and a failure of either is silent.

Also noted for completeness, and *not* the container: `image+0x535d738` (one of
the 4,538 encrypted bodies, which decrypts cleanly now) builds a 32-entry table of
packed 32-bit codes — `0x250001`, `0x80240001`, `0x40230001`, `0x20220002`, … —
and dispatches with `0x20de00ad`. That is a logging/diagnostic emit, and `f1`
calls it once before the container work.

## The protector's global context, and what the runtime says about it

`f1` keeps its state in one block of `.data`, and every field below is named by
the instruction that writes it (all targets are `image`-relative RVAs). This is
the map to read a `[dec-map]` dump against.

| RVA | `f1` writes it at | Meaning |
|---|---|---|
| `0xab88140` | `0x53cae2e` | arena/bookkeeping pointer |
| `0xab88148` | `0x53cd150` (`r15b`) | the "initialiser exit" flag the probe prints |
| `0xab88150` | `0x53cbfc7` (`memcpy`) | **dir-4 payload, `0x200` bytes** |
| `0xab88550` | `0x53cbf7e` | **`KEY`** — read back as the cipher key at `0x53cc2b8` |
| `0xab88598` | `0x53cb29b` | the arena base |
| `0xab885a8` | `0x53cb1b3` (`lock add`) | reference count |
| `0xab885b0` | `0x53cb0e7` | registration map A |
| `0xab885b8` | `0x53cb0b9`, **inserted at `0x53cc1d7`** | registration map B — the dir-0 loop |
| `0xab885c0` | `0x53cb115` | registration map C |
| `0xab885e8` | `0x53cae16` / `0x53cae60` | the run-once guard |

The four container reads are `lookup(obj, 2)` at `0x53cbf6a` (sets `KEY`),
`lookup(obj, 4)` at `0x53cbfab` (the `0x200` copy), `lookup(obj, 0)` at
`0x53cc005` (the map-B loop) and `lookup(obj, 3)` at `0x53cc238` (the decrypt
walk). Each one is silent when it fails.

### Measured, not inferred

The 18 Nov 22:44 session log from the installed `b37` build prints the block for
the real crash (`[dec-map]`, one per field):

```
obj=0000007071858040 root=00000070718580A0 nparams=0
wine-flag ptr=0000007071850B40 value=00
ctx+90.. 0  0x70732E0000  0  1  0x7071858070  0x7071858040  0x70718580A0 ... 
init-exit flag=01     arena base=00000070732E0000
pre-obj:  head=000000707185C690 root=000000707185C690 nodes=0 self-ref=1
pre-root: head=0000007071850CA0 root=0000007071850CA0 nodes=0 self-ref=1
```

`ctx+0x98` is `0x70732E0000`, which is exactly the arena base
`check-fh6-arena-hunt.py` predicts, so `f1` really did run and really did get its
arena. And `ctx+0xb8`/`ctx+0xc0` are the two map cells, both **empty**: the head
points at itself, so no node was ever inserted.

That the dir-0 loop is the only writer of `0xab885b8` is what makes the empty map
informative: `0x53cc168` tests `[rbp+0x330]` — the count `lookup(obj, 0)`
returned — and jumps past the whole loop to `0x53cc212` when it is zero. An empty
map B therefore says the dirs this container exposed carried **no entries at all**,
which is the same conclusion the untouched `#UD` bytes give independently.

**Correction to an earlier reading.** The `nodes=0` on `0xab885b8`/`0xab885c0` is
*not* by itself proof about the container: those are the protector's own
registration maps, distinct from the transient container built on `f1`'s stack at
`[rbp+0x360]`. What they establish is that the registration loop produced nothing,
because its input count was zero.

### The one read that splits what is left

Two values decide between the remaining hypotheses, and the existing
`ios_probe_denuvo_map` already loads the first of them into its `ctx` array (it
just does not print it):

* `image+0xab88550` — if this holds `0xFDFD7759BD295B75` then `lookup(obj, 2)`
  succeeded and the container was **not** empty, so the defect is in the dir-3
  walk or the per-entry `[+0x18] == ~[+0x20]` check. If it is `0`, `.data` was
  never written and the container was empty before any of that.
* `image+0xab88150` — the `0x200`-byte dir-4 copy. All zero iff `lookup(obj, 4)`
  returned nothing.

Both are plain reads of `.data` at `#UD` time, so one extra `ERR` line in
`wine/dlls/ntdll/signal_arm64ec.c` answers it on the next launch. That module is a
PE DLL, so it ships as a `.wcp` component — no app rebuild.

## Driving the device without touching it

`iosdev` (in `~/bin`) exposes the whole loop and is how the logs above were read:
`iosdev app-ls` / `app-get` / `app-put` move files in LiveContainer's sandbox,
`iosdev mad-log` prints Madeira's live log, and `iosdev see` / `ui` / `tap` read
and drive the screen (OCR with pixel coordinates). The installed app is
`com.willfaust.madeora.app` with data container
`EDAFB512-48D7-4839-98DA-E66816D6174E`; its `arm64ec-windows/ntdll.dll` is
byte-identical to `app/Madeira/arm64ec-windows/ntdll.dll` in this tree, so a build
here is a real test of what is installed.

`madeira://play?exe=<Windows path>` starts a library entry, but a Steam entry's
`windowsPath` is its folder, not its `.exe`, so that URL cannot start a Steam
game; `NextSteamApp` (UserDefaults key `madeira.nextSteamApp`, 30-minute window) is
the headless route instead.

## The container is a file, and the initialiser exits when it will not open

`[rbp+0x970]` — the object whose `0x850`/`0x18`/`0x20` fields the marker scan reads —
is an **open file**, not a buffer that was handed in. `f1` builds it in four steps:

| `f1` offset | Instruction | Role |
|---|---|---|
| `0x53cb5dc` | `memset(&obj, 0, 0x888)` | zero the 0x888-byte file object |
| `0x53cb5e8` | `obj.ctor()` = `0x54fe9b4` | construct |
| `0x53cb60e` | `obj.open(path1)` = `0x54ff324` | first candidate path |
| `0x53cb65b` | `obj.open(path2)` = `0x54ff324` | second candidate if the first fails |
| `0x53cb6d6` | `size = obj.size()`; `cmp rax, 0x10` | refuse a file shorter than 16 bytes |
| `0x53cb6c5` | `jmp 0x53cd12c` | **the failure exit, when neither open succeeds** |

`0x54ff964` (`size = obj[+0x20] - obj[+0x850]`) and `0x54fefe4`
(`data = obj[+0x18] ? obj[+0x850] + obj[+0x18] : 0`) are that object's accessors —
which is why nothing in `.rdata`, `.data` or the overlay ever matched: the bytes
are read from a file that is not part of the image.

The first path is a `std::wstring` at `[rbp+0x2e0]`:

```
0x53cb4c6   call 0x1453e203c            ; returns a wstring* -> moved into [rbp+0x2e0]
0x53cb568   call 0x145eaa172            ; wcslen( *(void **)(image+0xab88140) )
0x53cb57e   call 0x14536224c            ; append( [rbp+0x2e0], *(void **)(image+0xab88138), len )
0x53cb59b   call 0x1454fee20            ; probe it
0x53cb60e   call 0x54ff324              ; obj.open( that path )
```

so the path is a base string plus a module-relative wide string held through
`image+0xab88138` / `image+0xab88140`. The second candidate is built in the static
`0x400`-byte buffer at `image+0xab886c0` from `[rbx+0x10]`, where `rbx` comes from
`0x14550fffb`.

One gate sits in front of all of it, at `0x53cb476`:

```
0x53cb46f   mov rax, [image+0xab88560]   ; a pointer to a bool, allocated lazily
0x53cb48d   call 0x1453e2a50             ; decides it
0x53cb4a4   cmp byte [rax], 0
0x53cb4a7   je  0x53cb4bf                ; false: skip 0x1454f4dd4(0x53cd858)
```

`image+0xab88560` is the cell the existing probe prints as
`wine-flag ptr=… value=00`. That `value=00` means the skipped branch was skipped —
nothing more, because the path is still built afterwards either way.

**What this changes.** The question is no longer "what in the image supplies the
container". It is "which file does the protector open, and why does the open fail
here when DroidDeck's package opens it". Both candidate paths are worth capturing,
and so is the error string the protector builds into `image+0xab886c0` on the way
past — that buffer holds a diagnostic the protector itself wrote.

`init-exit flag=01` is consistent with this failure exit having been taken, but it
is not evidence on its own: `0x53cae99` loads `r15d, 1` on the normal path too, so
the byte is 1 whenever the epilogue runs. It is the `obj.open` results and the
`cmp rax, 0x10` size check that decide it.

## The container is `Fanatec.Devices.bin`, a sibling of the executable

This closes the question of where the container comes from, and explains why an
exhaustive byte-offset scan of the 184 MB image found no entry record: **the
container was never in the image.** `f1` opens a file that sits beside the exe.

The path has two halves.

`image+0x1453e203c` returns the directory the executable lives in. It reads
`gs:[0x30]` (the PEB), takes `[PEB+0x60]` (RTL_USER_PROCESS_PARAMETERS), pulls a
wide path out of it, caches the result in a global buffer, and truncates it at the
last `\` with `mov word [rax+2], si` — leaving the trailing separator in place.

The suffix is a pointer stored into `image+0xab88140`:

```
0x53cae23  mov rax, [image+0x8fcc6b8]   ; a .data cell holding a VA
0x53cae2a  add rax, 0x16                ; 0x16 bytes = 11 wide characters
0x53cae2e  mov [image+0xab88140], rax
```

The cell points at the wide string `L"ACMAE51S51GFanatec.Devices.bin"`. `0x16` is
exactly the length of the tag `ACMAE51S51G`, so what gets appended is
`Fanatec.Devices.bin`:

```
container path = <directory of the exe> + "Fanatec.Devices.bin"
```

The tag in front of the plain name is why the file reads as a Fanatec peripheral
descriptor rather than as what it is. `Fanatec.Devices.bin` is a real, 11,389,071-
byte file in the shipped game folder, listed beside `forzahorizon6.exe` together
with `D3D12/`, `media/` and the other payloads.

`tests/host/check-fh6-container-path.py` pins all of it from the image bytes,
including that `0x16` is eleven characters, so this cannot silently rot.

### What this means for the reference image on this Mac

`Reference/forzahorizon6.exe` is the exe **alone** — there is no
`Fanatec.Devices.bin` beside it. Every static result so far is therefore correct
about the code and silent about the data, which is exactly what the empty scan
reported. Any future analysis of entry records needs that file, and only the game
install (or the device) has it.

This also re-aims the open question. It is no longer "what in the image supplies
the container" but one of two things:

* `obj.open` fails, and `f1` takes the failure exit at `0x53cd12c`; or
* it succeeds and the directory lookups return nothing, so nothing decrypts.

The next probe should print the open's result and the path it used, not another
guess at the decryption walk.

## Local iteration on this Mac: assessed, and not the lever it looks like

The owner installed FH6 through Steam in CrossOver on this Mac, so it is worth
being explicit about what a local run would and would not prove.

**It cannot run yet.** Steam has transferred **0 of 152,920,463,024 bytes**
(`appmanifest_2483190.acf`: `StateFlags 2`, `BytesDownloaded 0`, `BytesStaged 0`,
no `InstalledDepots`). The files it has preallocated under
`steamapps/downloading/2483190/` — including `forzahorizon6.exe` at 184,268,248
bytes and `Fanatec.Devices.bin` at 11,389,071 — are **entirely zero-filled**:
a byte-level scan of `Fanatec.Devices.bin` counts 0 non-zero bytes out of
11,389,071, and the exe's header is not `MZ`. There is 526 GB free, so this is a
download that has not started, not a failure.

**Even once it finishes, it would not test the thing that is broken.** CrossOver
on Apple Silicon runs x86-64 through Rosetta 2. None of what Madeira adds is in
that path: not FEX/ARM64EC dispatch, not our `VirtualAlloc`/JIT-pool semantics,
not our signal and exception delivery, not the ARM64EC call-return machinery.
A local result would be a statement about Rosetta, and the interesting failures in
this investigation have all been platform-fidelity failures in *our* layer. So the
honest judgement is:

* **Does transfer:** everything static (which is how the container path above was
  found), and inspection of the container file's contents once a real copy exists.
* **Does not transfer:** any boot result. A clean local decrypt would not mean the
  device decrypts, and a local crash would not mean the device's crash has the
  same cause.

So the useful order stays: get a real `Fanatec.Devices.bin` and probe the open,
rather than spend the session building a macOS port that answers a different
question. 11 MB from the device is the cheap version of the same evidence.

### What the container looks like inside

Pulling the real `Fanatec.Devices.bin` off the device (11,365,102 bytes; a
different build from the 11,389,071-byte one Steam has preallocated here) settles
two things.

**It is encrypted end to end.** Every 64 KB block measures 7.997–7.998 bits/byte
of Shannon entropy, head to tail, so there is no plaintext header to read. A
search for `0x537099c` as a little-endian u64 finds nothing, as expected: the
on-disk bytes are ciphertext and only the decrypted buffer means anything.

**The decrypted buffer has a fixed layout**, read out of `lookup` at
`image+0x5510334`:

```
lookup(obj, dir, &out_ptr, &out_len, &out_x):
    if (dir >= 0x20)                    return false
    table = obj[+0x10];  if (!table)    return false
    if (table[dir*0x18 + 0x10] == 0)    return false     <-- count == 0
    *out_ptr = table[dir*0x18 + 8] + table + 0x308
    *out_len = table[dir*0x18 + 0x10]
    return true
```

So the header is 32 descriptors of 0x18 bytes (0x300 bytes), the payload area
starts at `+0x308`, and each descriptor is `{u64 ?, u64 offset, u64 count}`.

The important line is the count test. A directory whose count is zero is reported
as **false**, not as an error — the caller cannot tell "this directory is empty"
apart from "this container is not the one I expected". That is the shape of the
whole failure: the walk over directory 3 does nothing, no `memcpy` and no XOR
happen, and the five protected bytes at `0x537099c` stay `ea e9 6b e6 14`, which is
the `#UD` that is observed.

`tests/host/check-fh6-container-path.py` pins the path derivation and this layout.

### The file is present on the device, so "missing file" is not the answer

The container exists on the device at the exact path `f1` builds:

```
.../Documents/wine/drive_c/Program Files (x86)/Steam/steamapps/common/ForzaHorizon6/Fanatec.Devices.bin
```

with 11,365,102 bytes of ciphertext. So the likely branch is not "the open fails
and `0x53cd12c` is taken". It is the second branch: the file opens, the buffer is
decrypted, and the directory counts come back zero. That would be consistent with
the runtime evidence already on hand — directory 0's count was zero in the log
(the loop that fills the registration maps was skipped), and no signature-scan
failure (`-99`) appears anywhere in a 29,637-line capture.

Which turns the open question into a single, concrete one: **is the decrypted
header empty, or does the header decode at all?** `obj[+0x10]` and the 0x308-byte
header are the two things to print at runtime. If `obj[+0x10]` is null or the
counts are zero, the container did not decrypt, and the cipher — not the `#UD`
repair table — is where this starts.

## The local Steam install: complete, and still not a stand-in for the phone

The download finished. `appmanifest_2483190.acf` now reports `StateFlags 4`,
`BytesDownloaded = BytesToDownload = 152,920,463,024`, `SizeOnDisk
170,549,508,575`, buildid `26422872`, with depots installed. The whole game is on
this Mac at `M:\SteamLibrary\steamapps\common\ForzaHorizon6`, and it can be
addressed from the CrossOver Steam bottle.

That answers the question this document left open, but the answer is not "so we
can test boot here". Two things came out of it, and both are worth recording.

### It is a different build from the one the phone runs

| | device (`Reference/`) | local Steam install |
|---|---|---|
| `TimeDateStamp` | 2026-09-28 (`0x6aba8552`) | 2026-11-03 (`0x6aea6132`) |
| file size | 184,038,360 | 184,268,248 |
| `SizeOfImage` | `0xb3c0000` | `0xb3fd000` |
| entry point | `0x5a66394` | `0x5a7bfb0` |
| `Fanatec.Devices.bin` | — (not in `Reference/`) | 11,389,071 bytes |

`SizeOfImage == 0xb3c0000` is not a guess: the Madeira log maps the image as
`0x140000000+0xb3c0000`. So the phone runs the **September build**, which is the
one in `Reference/`, and every RVA in this document — `0x537099c`, `f1` at
`0x53cadac`, the `.data` context block at `0xab88000`, the six entry paths — is
correct *for the phone*. They are not correct for the local install.

`tests/host/check-fh6-container-path.py` now asserts both the `SizeOfImage` and
the timestamp, so if `Reference/` is ever replaced with the newer exe the suite
says "this is not the build the device runs" instead of quietly describing the
wrong binary.

### The protection scheme is stable across builds; only the key changes

The parts that describe *how* the container is found and read are byte-identical
in both builds, which is much stronger than a single-build observation:

* **`lookup` is the same code.** The 0x80-byte body at `0x550f934` (Reference)
  and `0x55257e4` (Local) matches byte for byte apart from relocations. So the
  `0x18`-byte descriptor stride, the 32-directory bound and the `+0x308` payload
  base are properties of the protector, not of one build.
* **The `exe directory + Fanatec.Devices.bin` path builder is the same code.**
  `gs:[0x30]` → `[PEB+0x60]`, the cached wide buffer, `mov edx, 0x5c` (the `\` to
  search for) and `mov word [rax+2], si` (truncate, keep the separator) appear at
  `0x53e1652` and `0x53f7502` with only the displacements differing.
* **The cipher stays the same shape, and only `KEY` is per-build.** Under the
  recovered model — `keystream[0] = ((len ^ KEY) * MULT)`, `keystream[n+1] =
  keystream[n] * MULT` — the *Reference* `KEY` decrypts 3.1% of the newer build's
  `0xea`-headed function bodies into decodable x86-64, while a candidate key
  solved for that build from its own ciphertext reaches 72.4% and reproduces
  Reference's common prologues (`48 89 5c 24 08 48 89 74`). `MULT` is unchanged.

This is exactly consistent with `KEY` being supplied by the container: the key is
per-build, so it has to come from data, and the container is the only data source.

It also means a build/container mismatch is a real failure mode in its own right —
an older exe next to a newer `Fanatec.Devices.bin` would open the file, fail to
produce a usable header, and land in the same silent "directory count is zero"
path. That is worth ruling out on the device by hashing its exe, not by assuming.

### Running it under CrossOver does not reach the protector

Launching the local exe under the bottle's Wine (`CX_BOTTLE=Steam`,
`.../CrossOver/bin/wine`, path `M:\SteamLibrary\...\forzahorizon6.exe`) does not
reproduce the phone's `0xc000001d` at the protected call. It dies earlier and
elsewhere:

```
wine: Unhandled page fault on write access to 0000000000000009
      at address 000000014253494F (thread 09d8), starting debugger...
```

That address is `image+0x253494f`, and the instruction is

```
0x2534946  call qword ptr [rip+0x3e9079c]     ; IAT slot 0x63c50e8
0x253494c  mov  rsi, rax
0x253494f  mov  qword ptr [rax + 8], r15      ; FAULT: rax == 1
```

The slot resolves through `CONCRT140.dll`, and the export is exactly

```
?_Internal_push_back@_Concurrent_vector_base_v4@details@Concurrency@@IEAAPEAX_KAEA_K@Z  (RVA 0x7fe0)
```

which must return a pointer to the newly reserved element slot. Wine's builtin
returns a small integer instead (`0x1` direct, `0x21` Steam-launched), so the
following `mov [rax+8], r15` writes to `0x9` / `0x29`.

### Correction (2026-11-19): the override recipe was wrong, and it does get past the fault

The earlier attempt forced `concrt140=n;msvcp140=n;vcruntime140=n;vcruntime140_1=n`
and reported that native "moves the faulting value from `0x1` to `0x11` but not the
site". That conclusion was an artifact of forcing **native-only** for DLLs the game
does not ship: the title ships `concrt140.dll`, `msvcp140.dll` and
`msvcp140_atomic_wait.dll`, but *not* `vcruntime140.dll` or `vcruntime140_1.dll`,
which must still come from Wine/the redist. `native` for a file that is not there
cannot resolve, so the overlay never took effect cleanly.

The working recipe overrides **only the three DLLs the game ships**, and as
`native,builtin` so a missing file still falls back:

```
HKCU\Software\Wine\DllOverrides
  concrt140            = native,builtin
  msvcp140             = native,builtin
  msvcp140_atomic_wait = native,builtin
```

`vcruntime140` / `vcruntime140_1` are deliberately left alone. With that set, a
Steam-launched run (`CX_BOTTLE=Steam`, `wine steam.exe -applaunch 2483190`,
launched with cwd inside the game folder) **does not fault at `image+0x253494f`
at all**. Measured: process alive 7+ minutes, 52 threads, CPU oscillating
48–208%, a single `Forza Horizon 6` window at 622x302, no `Program Error` dialog
and no `Wine Debugger`. The old note that this crash happens "before the
protector is reached, so a local run cannot answer whether the protected call
decrypts outside FEX" is therefore **retracted** — the local run now gets past it.

The new state is a stall, not a crash, and it is not shader compilation: the DXMT
cache under `$(getconf DARWIN_USER_TEMP_DIR)/../C/d3dm/forzahorizon6.exe/shaders.cache`
does not grow (all files still dated 09:21), so the ~50–200% CPU is a spin at the
splash. That is the current local blocker.

### Why this does not change the phone's diagnosis

Madeira already overlays the real MS x86_64 VC++ runtime on top of the ARM64EC
bundle (`app/Madeira/WineProcessBridge.m`, the `x86_64-vcruntime` overlay, skipped
only by `MADEIRA_WINE_VCRT=1`). That is precisely why the phone gets **past**
`image+0x253494f` and instead stops later, at the protected call
(`image+0x537099c`, `0xc000001d`). The Mac was behind the phone here, not ahead of
it; this fix only brings the desktop oracle level with the device.

Conclusion for the plan: the local install is now a usable **runtime** target for
the stages before the protected call, not only static work. It is still not
evidence about FEX/ARM64EC behaviour, and a local "it boots" must never be quoted
as phone progress.

### Where the header actually lives, and why a probe at the #UD cannot see it

Reading the five `lookup` call sites settles how to instrument this, and kills a
plan that would have wasted a device run.

`obj` is **not a global**. `f1` zeroes a 0x610-byte object on its own stack —

```
0x53cb743  mov r8d, 0x610
0x53cb749  lea rcx, [rbp + 0x360]      ; the object
0x53cb750  call memset
```

— and every directory read is passed `rcx = [rbp+0x360]`:

| call site | directory | what `f1` does with it |
|---|---|---|
| `0x53cbf6a` | 2 | takes `[out]` as a pointer and stores `*p` to `image+0xab88550` — this is how `KEY` arrives |
| `0x53cbfab` | 4 | copies `0x200` bytes to `image+0xab88150` |
| `0x53cc005` | 0 | **if this returns false `f1` does not continue** |
| `0x53cc238` | 3 | the walk that `memcpy`s and decrypts the protected regions |
| `0x53cc6d2` | 1 | last read, after dir 3 |

Consequences:

* The header is only reachable *inside* `f1`'s stack frame. By the time the `#UD`
  is delivered, `f1` has returned and that frame is gone, so the existing
  `[dec-map]` probe can never report `obj[+0x10]` or the per-directory counts.
  Reading the `.data` cells instead reports only what `f1` *chose to publish*
  (`KEY`, the dir-4 copy, the maps) — which is exactly what it does today.
* The decisive probe is therefore a **hook on `lookup` itself** (`0x5510334`),
  logging `(dir, table, table==NULL, count)` and the result. That single log line
  separates "the file never opened", "the header is null", and "this directory is
  empty" for every directory at once, including dir 0, whose failure to proceed
  is otherwise indistinguishable from an empty result.

`tests/host/check-fh6-container-path.py` now pins the object base, all five call
sites and their directory numbers, so a probe written against this map cannot
silently drift to the wrong offsets.

### Negative results about the container's own encryption

Three cheap hypotheses, all measured and all false. Recorded so they are not re-run.

1. **It is not the length-seeded LCG that repairs function bodies.** Decrypting
   the first `0x300` bytes under that model with either the recovered Reference key
   or the key solved for the newer build yields 3–7 zero bytes out of 768 (a random
   baseline is ~3). Sweeping every seed below `0x2001` finds no spike: the best case
   is 11/768, i.e. noise. The container's outer layer is a different cipher.
2. **It is not compressed.** No gzip/zlib/lzma/xz/bz2/lz4/zstd header survives a
   decompression attempt at any offset in the first 64 bytes, and the byte patterns
   that match those magics (`0x78 0x9c` at 23,376, `MZ` at 35,109) do not decompress.
   The 7.997 bits/byte is genuine ciphertext, not a compressed payload.
3. **It is not decrypted by `f1` on the way in.** The read path after a successful
   open (`0x53cb6ca` → size ≥ `0x10` → `0x53cb741`) sets up the object and the
   lookups; the header only ever appears as `obj[+0x10]`, consulted by `lookup`.
   Whatever produces it is upstream of the five reads, so the hook belongs on
   `lookup`, not on the open.

## The `-99` gate, and why `Fanatec.Devices.bin` may be the wrong file

This is the most consequential thing found so far, because it puts a *validation*
step between the open and every directory read — and that step was invisible in
the earlier picture.

### There is a signature parse, and it is what `-99` means

`f1` does not open the container and start reading directories. It maps the file
and parses it first:

```
0x53cbee6  lea  rcx, [rbp+0x970]   ; the file object
0x53cbeed  call 0x1454ff964        ; -> rax = size   (obj[0x20] - obj[0x850])
0x53cbef5  lea  rcx, [rbp+0x970]
0x53cbefc  call 0x1454fefe4        ; -> rax = buffer (obj[0x850] + obj[0x18])
0x53cbf01  xor  r9d, r9d           ; out parameter = NULL
0x53cbf04  mov  r8, rbx            ; size
0x53cbf07  mov  rdx, rax           ; buffer
0x53cbf0a  lea  rcx, [rbp+0x360]   ; the container object
0x53cbf11  call 0x1455103ac        ; parse(obj, buf, size, NULL)
0x53cbf16  test al, al
0x53cbf18  jne  0x1453cbf28        ; success -> the directory reads
0x53cbf1a  mov  edx, 0xffffff9d    ; -99
0x53cbf23  call 0x1454f4818        ; throw
```

So `-99` is this parse rejecting the file. It happens **before** directory 2, 4,
0, 3 or 1 is ever consulted, which is why a failed parse is indistinguishable
from "the container is empty" in every log taken so far.

### What the parse actually checks

`0x1455103ac`, decompiled from the bytes:

```c
if (!buf || size < 0x28) return false;
m = buf + size - 0x20;
for (i = 0; i < 0x2000 && (size - i) > 0x28; i++, m--)
    if (m[-8] == ~((m[+8] * m[0]) ^ m[+0x10]))
        goto found;
return false;

found:
    start  = (m - 8) - m[+8];           /* an ADDRESS, not an offset */
    length = m[+8];
    decode(obj, start, length, out);    /* 0x1454fb85c */
```

and the decoder refuses two inputs outright:

```
0x54fb894  test rdx, rdx        ; start == NULL -> fail
0x54fb89d  cmp  r8, 0x59        ; length < 0x59 -> fail
```

The decoder's own use of those two registers is what settles which is which,
because it **dereferences** the second one:

```
0x54fb88b  mov    rbx, rdx            ; rbx = the second argument
0x54fb8e5  movups xmm0, [rbx]         ; ...and it is read from: a pointer
0x54fb941  lea    r8, [r14 - 0x40]    ; the third argument, reduced: a length
0x54fb945  lea    rdx, [rbx + 0x40]   ; body follows a 0x40-byte header
```

A length cannot be dereferenced, and a pointer is not reduced by a constant. So
`rdx` is the payload pointer, `r8` is the payload length, and a container is

```
[ 0x40 keyed header ][ body ][ 0x28 marker ]
```

with a 0x40-byte keyed header before the body. `m[-8]` is a checksum over the marker's own fields,
and `m[+0x10]` is a **build-independent constant, `0xfe273a55909090c4`**, which is
why the same relation works on any container regardless of build. The exact
padding around this 0x40 header is worked out further below.

An earlier revision of this document had these two roles swapped, concluded that
every container encodes a zero-length payload, and built a whole causal chain on
that. The swap is self-consistent — `(m-8) - m[+8]` is zero exactly when
`m[+8] == m-8`, which is true in both files — so it survived review. The
dereference at `0x54fb8e5` is the single observation it cannot survive, and it is
now pinned by four assertions in `check-fh6-container-path.py`.

### What the two containers we have actually contain

`tools/fh6-container-check.py` reproduces the scan exactly. On both the local
Nov‑3 file and the device's Sep‑28 file:

| | local Nov‑3 | device Sep‑28 |
|---|---|---|
| size | 11,389,071 | 11,365,102 |
| marker found | yes, `0xadc7f7` | yes, `0xad6a56` |
| distance from end | 120 bytes | 120 bytes |
| `m[+0x10]` | `0xfe273a55909090c4` | `0xfe273a55909090c4` |
| `m[0]` | `0x5b4f017370785d8b` | `0x113ad48adaef235b` |
| `m[+8]` (length) | `0xadc7ef` = 11,380,719 | `0xad6a4e` = 11,364,942 |
| payload start | **0** | **0** |
| body (`length - 0x40`) | 11,380,655 | 11,364,878 |

Exactly one marker exists per file — a whole-file scan of all 2,519 files in the
install confirms that `Fanatec.Devices.bin` is the *only* file carrying it, so the
format is the protector's own and not generic game data — and it sits at a fixed
120 bytes from the end with a build-constant field. That is a designed sentinel,
not a chance hit in ciphertext.

`m[+8]` equals `m-8` **in both files**, which is what made the swapped reading
look plausible: under the wrong mapping the length came out as zero. Under the
correct one the length is `m[+8]` = 11,380,719 and the payload starts at offset
**0** of the file, i.e. the 64-byte header is at the very front and the body is
essentially the whole 11 MiB.

So both containers are **full, well-formed AEAD blobs**, not empty shells. The
parse gate accepts them: the pointer is non-NULL and the length is far past
`0x59`. Nothing about the file on disk is degenerate.

### Where this leaves the second path

`f1` only builds its second candidate path if the *first* one fails to open:

```
0x53cb60e  call obj.open(path1)     ; <exe dir>\Fanatec.Devices.bin
0x53cb613  test rax, rax
0x53cb616  jne  0x1453cb6ca         ; opened -> never builds path2
```

`path2` is built into the `.bss` buffer at `image+0xab886c0`, which is **all zero
in the file** — so that path only exists at runtime and has never been read.

With the corrected reading the container on disk is real and full, so `path1` is
the authoritative container and `path2` is a fallback for a machine where the open
fails, not a better candidate hiding behind a decoy. The "push a directory over
`Fanatec.Devices.bin`" experiment that used to be next is therefore demoted to a
low-value probe: it can still tell us which branch runs, but it is no longer
expected to change the outcome.

### Correction: `0xea`-headed is a *lower bound* on the encrypted set

Scanning `.text` for references to the protection's own `.data` cells produced an
apparent lead — the container's suffix cell `image+0xab88140` seemed to be read at
`0x5370491`, `0x5370533` and `0x5370542`, all inside the function immediately
*above* the fault site. That would have connected the container path to the
faulting code, so it was checked before being believed. It is false.

Those three sites sit inside `0x537031c..0x537099a`, and measuring that function's
own body settles it:

| range | first byte | entropy |
|---|---|---|
| `0x536fd88..0x536fdf8` | `48` | 5.04 — real code |
| `0x537000c..0x5370058` | `48` | 5.08 — real code |
| **`0x537031c..0x537099a`** | **`06`** | **7.52 — ciphertext** |
| `0x537099c..0x5370b0d` | `ea` | 6.11 — the fault site |
| `0x5370b10..0x5370cf9` | `9c` | 7.54 — ciphertext |
| `0x5370ef0..0x5371668` | `2f` | 7.90 — ciphertext |
| `0x53cadac..0x53cd18a` (`f1`) | `48` | 6.22 — real code |

`0x537031c..0x537099a` is encrypted, so its bytes are noise and the `48 8b 0d …`
matches are coincidence. The lead is withdrawn.

The general point matters more than the retraction: **`0xea` is not a reliable
test for "this function is encrypted."** Heads of `06`, `0x9c`, `0x2f`, `0xa8`,
`0xc2` and `0x0d` are not plausible MSVC prologues, yet all of them appear on
ciphertext bodies here. So the set of 4,538 `0xea`-headed functions used
throughout this document is a **lower bound**, not the protected set — the cipher
statistics (`4,242 of 4,538` heads agreeing) remain valid as a sample, but they do
not describe every encrypted function.

Practical rule for any future scan: a RIP-relative reference is only real if the
site falls in a function whose head byte is a plausible prologue *and* whose body
entropy is near 5, not 7.5+. Anything found inside a high-entropy body must be
decrypted first or discarded. Two scans in this document were misled by this and
one of them produced a false lead; both are corrected above.

## The causal chain, corrected: the container is full and the gate should pass

Every step below is evidence from the image bytes plus the container files, and
each one is pinned by a test. This supersedes an earlier account in this document
that concluded the container was an empty shell; that account was built on an
inverted pair of arguments and is retracted above.

**1. `f1` builds `<exe dir>\Fanatec.Devices.bin` and opens it.** Pinned in
`check-fh6-container-path.py`.

**2. It maps the file and calls the signature parse at `0x1455103ac`.** The parse
scans back from `buf+size-0x20` for `m[-8] == ~((m[+8] * m[0]) ^ m[+0x10])`, then
takes `start = (m-8) - m[+8]` and `length = m[+8]`.

**3. In both containers we hold, that parse finds exactly one marker, and it
describes the whole file.** 120 bytes from the end, `m[+8]` = 11,380,719 local /
11,364,942 device, payload start = 0 in both. `tools/fh6-container-check.py`
reproduces this, and a synthetic-container self-test in the same tool shows it
accepts non-empty payloads and rejects genuinely empty ones — so the verdict is
not a bias.

**4. The gate's two preconditions are therefore satisfied.** The start pointer is
non-NULL and the length is far past `0x59`, so the decoder at `0x1454fb85c`
*does* run. It reads the 0x40-byte header, keys its state from `obj[+0x5d0]`, and
authenticates/decrypts the 11 MiB body.

**5. The decoder can still fail, and that failure is the only way this gate can
produce the observed symptom.** If `0x1454f9ca4` returns false, the parse stores
NULL into `obj[+0x10]`:

```
0x5510478  call decode
0x551047d  mov  [rbx+0x10], rax    ; rax = 0 on failure
0x5510481  test rax, rax
0x5510484  jne  success
0x5510486  ...zero obj+0x5e0..0x608...
0x551049e  jmp  0x145510425        ; return false
```

and then `lookup` fails at its very first test for *every* directory — before it
ever looks at a count. That is exactly the "dir 0 count is zero, nothing was
decrypted" picture in the logs.

**6. `f1` does not branch on that failure.** The `-99` path falls through:

```
0x53cbf16  test al, al
0x53cbf18  jne  0x1453cbf28   ; success
0x53cbf1a  mov  edx, 0xffffff9d
0x53cbf23  call 0x1454f4818   ; report -99
0x53cbf28  ...                ; <- BOTH paths converge here
```

So the gate is advisory in the sense that it cannot redirect control flow — but it
is *not* inconsequential, because whether it succeeded decides whether `obj[+0x10]`
holds a directory table at all. Whether the -99 is logged is irrelevant; the NULL
is what matters.

**7. If the decode fails, all five directory reads return false** (dirs 2, 4, 0,
3, 1). Dir 2 never writes `KEY`, dir 0's failure skips its loop, and dir 3's walk
never runs, so no region is `memcpy`'d or XOR'd.

**8. The five protected bytes at `0x537099c` then remain `ea e9 6b e6 14`**, and
the thread dies with `0xc000001d`.

This is consistent with both runtime facts on record — dir 0's count was zero, and
the decrypted bytes were never written — but it relocates the cause: not a
degenerate container on disk, but a **failed authenticate/decrypt of a good one**.

### What the container actually is, byte for byte

Both files have the same four-part layout:

```
[ 0x40 keyed header ][ 0x18 inner prefix ][ ~10.86 MiB payload ][ 0x28 marker ]
      ^ file offset 0
```

* The **0x40 header** is read by `0x1454fb85c` and split into two 0x20 halves, each
  fed to a keyed init (`0x1454fb640` and `0x1454fb708`).
* The **0x18 inner prefix** is consumed by the transform at `0x1454f9ca4`: 8 bytes
  are copied into its state (`0x54f9d7d`) and 0x10 are skipped in the source
  (`add rdx, 0x10` at `0x596e398`).
* The **payload** is the stream-ciphered material. The transform works in 0x20-byte
  blocks (`mov ebx, 0x20` / `cmovbe rbx, rbp` at `0x59705b3`), and it is not
  AES-NI or SHA-NI — a scan of the whole decode path finds no `aes*`, `sha*` or
  `pclmul*` instructions, so the cipher is software and portable.
* The **0x28 marker** is the trailer the parser scans for. On success it is copied
  into the container object at `obj[+0x5e0]` (`0x55104a9`..`0x55104c6`), so the
  object keeps the length, the constant and the following fields alongside the
  decoded table.

Two numbers then agree, which is the strongest confirmation available offline:

| constraint | value |
|---|---|
| outer decoder requires | `length >= 0x59` |
| inner transform requires a body | `> 0x18`, i.e. `length > 0x40 + 0x18` |
| `0x40 + 0x18 + 1` | `0x59` |

The two bounds are computed in different functions from different registers and
land on the same minimum, and the decoded payload is `length - 0x58` = 11,388,823
bytes local / 11,364,864 device. If the pointer/length roles were still swapped
that agreement would not exist — which is why this pairing, not the earlier
self-consistency, is the real check.

One more consequence: the transform has its own verifier. `0x1454f9ca4` calls
`0x14596fea0` and aborts on a nonzero return (`0x54f9e4c`: `test edi,edi; je`),
then runs the keystream pass. So a structurally valid container can still be
rejected after decryption starts. **That verifier, not the container's shape, is
now the leading suspect for the phone failure.**

### Correction: the parse has TWO sources, and the file is the fallback

An earlier revision here said `f1` parses `Fanatec.Devices.bin` once. That is
incomplete — there is an **earlier** parse whose input is a PE *section* of a
loaded module, and the container file is only tried when that one fails:

```
0x53cb8bf  call 0x1453dc90c      ; find a section: r9 = &ptr, [rsp+0x20] = &len
0x53cb8c4  mov  r8, [rbp+0x320]  ; r8 = that length
0x53cb8ce  jne  0x1453cbbc7      ; nonzero -> try it
0x53cbbc7  mov  rdx, [rbp+0x280] ; rdx = the section pointer
0x53cbbce  add  rdx, rdi         ; plus a section-relative offset
0x53cbbd8  je   0x1453cbee6      ; still empty -> go straight to the file
0x53cbbe8  call 0x1455103ac      ; PARSE #1 (the section)
0x53cbbef  jne  0x1453cbf28      ; success -> done, the file is NEVER parsed
0x53cbbf5  jmp  0x1453cbee6      ; failure -> fall through to the file
0x53cbf11  call 0x1455103ac      ; PARSE #2 (Fanatec.Devices.bin)
```

`0x1453dc90c` is a PE section walker — it requires `MZ`, then `PE\0` at
`e_lfanew`, then optional-header magic `0x10b` (PE32), and bounds its loop by the
`NumberOfSections` field at `+6`. So parse #1 is fed a section of the module whose
base `0x1454f6080` returned into `[rbp+0x288]`.

This matters because of what it implies about priority: **if parse #1 succeeds,
the file is never read at all.** So the earlier framing ("`Fanatec.Devices.bin`
is a decoy that shadows the real container") had the direction right and the
order backwards.

What we *can* say with certainty is that parse #1 cannot be satisfied by anything
shipped on disk: an exhaustive scan of all 2,519 files in the install finds the
marker relation in exactly one file, and it is `Fanatec.Devices.bin` — not any
section of `forzahorizon6.exe`, whose 10 sections are all inside that scanned
file, and not any DLL. So parse #1 either operates on a section that is produced
at runtime, or it always fails and parse #2 is the load-bearing one. Both cases
leave the file parse as the thing to instrument.

### `HostFeatures=0` in the log is a red herring, not a feature loss

The device logs contain

```
I 24 FEX: HostFeatures=0 (ml538: DISABLEAVX expected; AVX off => Skia takes SSE paths)
```

and it is tempting to read this as "FEX detected AES/SHA/PMULL/CRC and then threw
them away", especially since the very next line reports
`AES=1,PMULL=1,SHA=1,CRC=1,ATOMICS=1,LSE2=1`. It is not that. `HostFeatures=0` is
the value of `FEX_CONFIG_OPT(HostFeat, HOSTFEATURES)` — the **override bitmask**
printed by `TSOHandlerConfig` (`FEX/Source/Windows/Common/TSOHandlerConfig.h:52`),
not the `FEXCore::HostFeatures` `Supports*` struct. `DISABLEAVX expected` in the
message is the tell: zero means "no overrides set", which is the normal state.

The real feature set is built in `CPUFeatures::FetchHostFeatures`
(`FEX/Source/Windows/Common/CPUFeatures.cpp`). On iOS it starts from assumed
ARMv8.2 features with `SupportsAES = true` (line 74), and the probe string only
*clears* a feature when it says `=0`. The device probe reports every entry as `=1`,
so nothing is cleared and AES genuinely stays on. That is consistent with FEXCore
deriving the CPUID AES bit from `SupportsAES`
(`FEXCore/Source/Interface/Core/CPUID.cpp:494`) and implementing AES in
`OpcodeDispatcher/Crypto.cpp`.

Recorded so that no future session spends time "fixing" a feature drop that is not
there.

### The container cipher is Salsa20/20, and that closes a whole family of theories

Earlier here the decode path was described as CPU-dispatched with AES material next
door, and a hypothesis was recorded under which a mis-selected ISA variant would
produce a bad keystream. That hypothesis is now **false**, and the section it lived
in is replaced by this one.

The block function is `image+0x145983840`, and it identifies itself four ways over:

```
0x598385d  mov ebx, 0x79622d32     ; "2-by"
0x5983862  mov r10d, 0x61707865    ; "expa"
0x5983868  mov r11d, 0x3320646e    ; "nd 3"
0x598386e  mov r9d, 0x6b206574     ; "te k"

0x59838d0  lea eax, [rcx + r10]    ; a + d
0x59838d4  rol eax, 7              ; <<< 7
0x59838dd  rol eax, 9              ; <<< 9
0x59838e5  rol eax, 0xd            ; <<< 13
0x59838ed  ror eax, 0xe            ; <<< 18

0x59838c0  mov qword ptr [rsp + 8], 0xa    ; 10 double rounds
```

1. The four immediates are the characters of **"expand 32-byte k"**.
2. The quarterround rotations are **7, 9, 13, 18**, in that order.
3. ChaCha20's rotations (**16, 12, 8, 7**) are *absent* from the function, which is
   what distinguishes the two ciphers; a scan for `rol 16`, `rol 12` and `rol 8`
   there comes back empty.
4. Ten double rounds make it **Salsa20/20**.

`tools/fh6-container-cipher.py` implements it and is validated against the ECRYPT
Salsa20/20 vector (key `80 00…`, IV 0), so the identification is not resting on
prose. `tests/host/check-fh6-salsa.py` pins all four observations plus that vector.

**Why this matters more than "we named a cipher".** Salsa20 is 32-bit integer add,
rotate and xor. There is no AES-NI, no PCLMUL, no SHA-NI and no SIMD width in the
container's decryption. Therefore:

* it cannot fail because an emulator mishandles a crypto instruction;
* it cannot vary because a CPU-feature dispatch selected a different variant;
* it is deterministic and reproducible outside the game entirely.

The `__isa_available`-style dispatch and the `aesenc`/`aeskeygenassist` in `.text`
are real but belong to *other* code — a general-purpose crypto library the title
also carries. They are not on the container's path. The narrow AES footprint
measured earlier (6 `aesenc`, 13 `aeskeygenassist`, 0 `aesdec`) was already a hint
that the container was not one of its users.

The remaining unknown is the **key derivation**, not the cipher. The decoder reads
four 16-byte pieces of the 0x40-byte header and stores them **swapped** — `[rbp+0x140]`
receives `hdr[0x20:0x40]` and `[rbp+0x160]` receives `hdr[0x00:0x20]` — then runs two
inits: `0x1454fb640` whose source is a zeroed 0x5a0 scratch (so its key material is
zero), and `0x1454fb708` whose source is `hdr[0x20:0x40]`. The ciphertext then begins
at `hdr+0x40` with length `length-0x40`.

`fh6-container-cipher.py` exhausts the obvious direct derivations and scores each
against a 32-descriptor directory table. Every one scores **0/32**, on both
containers:

* key = either header half, and the swapped pair as key/nonce;
* nonce = zeros, `hdr[0:8]`, `hdr[0x20:0x28]`, and the first 8 bytes at `0x18`,
  `0x40`, `0x48` and `0x58` of the payload;
* 64-bit and 96-bit counter widths, at six candidate ciphertext starts.

What is left to reverse is the pair of vtable calls inside the inits and the cluster
`0x14596e110` / `0x14596db80` / `0x14596dc10`, which reads as a keyed nonce
derivation plus a MAC. Recorded as a negative result so the sweep is not repeated.

### What Salsa20 narrows the failure to

The decode is now known to be: file bytes in, integer-only Salsa20, a 0x310-byte
directory table out. Its inputs are the container's own bytes and a context that
`f1` zeroes and never populates. Nothing in it reads a clock, an environment, a
CPU feature, a registry value or a Wine-versus-Windows distinction.

That produces a real elimination. If the parse is reached with the container's
bytes, it produces the same table on the phone as on Windows — so the container's
contents are **not** where a platform difference can live. The failure has to be
one of exactly three things:

1. **The parse is not reached.** Something between the open (which succeeds, since
   the file exists and is 11 MB) and `0x53cbf11` diverges.
2. **The parse is reached with different bytes.** The file object hands over a
   short or wrong buffer — a partial read, a truncated mapping, a stale cache.
3. **Parse #1 preempts it.** If the main module's section somehow carries a valid
   container, the file is never parsed — and since no on-disk section contains the
   marker, that requires the protector to have written it at runtime.

Note what is *no longer* on the list: the cipher, the ISA dispatch, the AES path,
and the container's structure. Those are settled.

This is also why the three log lines in the next experiment are worth more than
another round of static analysis: each one discriminates between the remaining
three.

### Two supporting results

**`KEY` is data-supplied, not a constant.** `0xfdfd7759bd295b75` appears nowhere
in the image in any encoding or endianness, while `MULT`
(`0xda942043da942043`) does — it is a literal at `0x53cb83f`. So the cipher key
must come from data at runtime, and the only writer of the `KEY` cell
(`image+0xab88550`) outside ciphertext is inside the `lookup(obj, 2)` success
path. That is consistent with the container supplying it, and inconsistent with
"the container is irrelevant".

**The marker is unique to the container.** A scan of all 2,519 files in the
install (300 MiB cap, three directory levels) finds the relation in exactly one
file: `Fanatec.Devices.bin`. Combined with the build-independent `m[+0x10]`, this
is the protector's own container format, deliberately named to look like a Fanatec
peripheral descriptor.

### What the 11 MB of high-entropy data is, and what it is not

A statistical check of the body cannot tell ciphertext from good filler, and this
is recorded as a genuine negative result rather than a finding:

* no duplicate 16-byte blocks (0 in 11.4 MB; the random expectation is ~1e‑15)
* byte histogram flat: all 256 values used, min 43,822, max 45,115 against an
  expected 44,488 ± 211
* no autocorrelation: byte match rate 0.0036–0.0043 at lags 1, 2, 4, 8, 16, 4096
  (random is 0.0039)

Under the corrected reading this is unremarkable: it is supposed to be ciphertext.

### The next experiment

The question is no longer "is the container real" but **"what makes
`0x1454f9ca4` fail on the phone"**. Three cheap, ordered probes:

1. **Log the parse's return and `obj[+0x10]` at `0x53cbf16`.** One line answers
   whether the container decrypted at all. This is ordinary instrumentation of our
   own decode path.
2. **Log `obj[+0x5d0]` at `0x54fb8b0`.** It is the only key material the decoder
   is handed, and nothing in `f1` writes it, so its value on the phone says whether
   the key is present, zero, or garbage.
3. **Read `0x1454f9ca4`.** If it is a standard AEAD, its failure is a tag mismatch
   and the input to suspect is the header or `obj[+0x5d0]`; if it is a bespoke
   stream, the failure will be a length/format reject.

These are all diagnostics of our own code path. They do not attempt to convince
the protector of anything, so they stay inside the boundary.

## Local x86_64 reproduction under CrossOver on macOS (19 Nov)

The owner installed FH6 in Steam inside CrossOver on this Mac, which gives a
second, independent execution environment to compare against. Hardware is an
Apple M4 running the x86_64 image through Rosetta — that is, *real* x86_64
translation with a normal macOS/Wine address space, not FEX ARM64EC.

Setup that was actually used:

* `/Applications/CrossOver GPTK4.app` — CrossOver 26.3.0 (build `cxoffice-26.3.0rc2`)
* bottle `~/Library/Application Support/CrossOver/Bottles/Steam`
* game at `/Volumes/RETROBACKUP/SteamLibrary/steamapps/common/ForzaHorizon6`
  (`forzahorizon6.exe`, `Fanatec.Devices.bin` both present, read-only volume)
* Steam client is installed **and running** in the same bottle, so a
  "Steam not loaded" explanation does not hold for the failure below

### Result: a different, reproducible failure

Launching directly produces this, consistently, on every run:

```
Setting breakpad minidump AppID = 2483190
SteamInternal_SetMinidumpSteamID:  Caching Steam ID:  76561199149911802 [API loaded no]
wine: Unhandled page fault on write access to 0000000000000009
      at address 000000014253494F (thread ...), starting debugger...
```

So under CrossOver the game **never raises `STATUS_ILLEGAL_INSTRUCTION`**. It
faults at `image+0x253494f` on a *data write* to `0x9`, which is a completely
different fault class from the `#UD` at `image+0x537099c` seen under Madeira.

### Entropy check on both fault sites

| address | run | section | 4 KB entropy | reading |
|---|---|---|---|---|
| `image+0x253494f` | CrossOver | `.text` | 7.776 | encrypted |
| `image+0x537099c` | Madeira | `.text` | 7.843 | encrypted |

Both fault sites sit inside high-entropy (still-encrypted) `PAGE` ranges. Real
x64 code in this image measures well below 7.0 in entropy, so **at least two
separate encrypted regions exist**, and neither run can be assumed to have
decrypted the region it died in.

### What this does not prove

This was checked deliberately before writing anything down, because the
tempting claim — "CrossOver decrypted the container and got further" — is **not
established**. The CrossOver fault could equally be ciphertext being executed
and happening to store to `0x9`. The two facts that would settle it are:

1. whether CrossOver reaches `image+0x537099c` at all, and
2. what the bytes at `image+0x537099c` look like in the live process when it
   has stopped in the faulting debugger.

### Instrumentation avenues closed on this host

Recorded so they are not retried:

* `WINEDEBUG=+virtual` and `WINEDEBUG=+loaddll` produce **zero** output under
  CrossOver 26.3 release — the debug channels are compiled out. Only the
  unconditional `+seh` style messages appear (3 log lines total).
* `winedbg forzahorizon6.exe` cannot set `break *0x140537099c` because the
  breakpoint is issued before the PE is mapped (`Invalid address ... can't set
  breakpoint`); `$CanDeferOnBPByAddr=1` is the documented workaround, untried.
* winedbg's `--auto` child debugger does not consume piped stdin, so an
  automated `x/16xb <addr>` at the fault requires the GUI.
* `winedbg`'s `minidump` command was issued after `cont` and never wrote a file;
  the session stalled at the first prompt and the dump never materialised.
* `set $CanDeferOnBPByAddr = 1` does make winedbg accept the breakpoint
  (`Unable to add breakpoint, will check again any time a new DLL is loaded`),
  but no hit was reported within a 100 s run, and that run also produced **no**
  fault message in the same window where direct loads fault in 30-50 s. Running
  under winedbg therefore changes the timing enough that this is inconclusive
  rather than negative — it is recorded as unresolved, not as evidence.
* `lldb -p <pid>` hangs. The likely cause is the macOS developer-tools
  authorisation prompt, which cannot be approved while the owner is away.

### Why this is still useful

The store is unchanged, and it rules out one framing: a protector that refuses
*any* Wine outright. Under a normal Wine address space it does not produce the
`#UD` at the protected entry at all. That keeps the leading suspect where the
objective already puts it — the Madeira/iOS address-space behaviour, of which
the 28,416 rejected hinted `VirtualAlloc`s (KERN_NO_SPACE, ~1 GB swept) remain
the single most Windows-unlike input — rather than "the protector sees it is
emulated".

### Next decisive step

One of:

1. A device run logging the return of `0x1454f6530` at `0x53cafd0` and
   `0x53cc14b`, plus `rva 0xab88550` once `0x1453cadac` returns. These separate
   protect-vs-skip, patch-vs-no-patch, and decrypted-vs-not.
2. On this Mac, approve the developer-tools prompt and re-run
   `lldb -p <pid>` to read `image+0x537099c` in the stopped process. That single
   read answers whether CrossOver's decryption ran, and therefore whether the
   container KDF can be pinned locally rather than on the phone.

## PROOF: the protector decrypts normally under CrossOver (19 Nov, second pass)

The earlier CrossOver section deliberately refused to claim decryption had run.
That question is now settled with direct memory evidence, and the answer is yes.

### Method

`lldb` can read the live process once the macOS developer-tools prompt is
approved, but **only with the `--force` flag**. `SBProcess.ReadMemory` and plain
`memory read` both fail on this Rosetta-hosted process (`memory read failed for
0x...`); `memory read --force` succeeds. Two other avenues are dead and recorded
so they are not retried: `task_for_pid` returns `kr=5` (entitlement), and
`memory region` / `vmmap` are not lldb commands (the system `/usr/bin/vmmap`
does work and shows the mapping).

The image is mapped at `0x140000000`; `vmmap` shows
`0x142015000-0x142544000 r-x` covering the CrossOver fault site, so the address
was never the problem — an earlier probe in this session simply had a typo'd VA
(`0x140253494f` instead of the correct `0x14253494f`) and its "unmapped"
conclusions were discarded.

### Evidence

| address | on disk (local build) | in memory (live process) |
|---|---|---|
| `image+0x537099c` | `96617b15c4f42750dd7dae5a...` (ciphertext) | `488b0b4c8d45ef48c745ef00...` (valid code) |
| `image+0x253494f` | `4c897808488bc8ff156c0be9...` | identical |
| `image+0x597a470` | `63c0e8315b540033d2895f0 8...` | identical |

So the exact address where Madeira dies executing ciphertext holds **real,
decrypted x86_64** under CrossOver:
`mov rcx,[rbx]; lea r8,[rbp-0x11]; mov qword [rbp-0x11],0;
mov dword [rbp-0x19],0x20; mov dword [rsp+0x20],0x80; call ...`
which is a coherent call sequence, not garbage.

### What the CrossOver crash actually is

The reported fault was "page fault on write access to 0x9 at
`0x14253494F`". The bytes at that address in memory are `4c 89 78 08`, i.e.
`mov [rax+8], r15`. With `rax == 1` this writes to `0x9` — exactly the reported
address. The crash is therefore a **null object pointer (`rax=1`), not
ciphertext being executed**, and it happens after roughly 30 s of real
initialisation.

### Consequence for the Madeira #UD

CrossOver = ordinary Win32 loader + Rosetta x86_64 translation + normal macOS
address space. Under it the protector decrypts correctly and runs. Under Madeira
(FEX ARM64EC + iOS) the same site is still ciphertext when executed.

This rules out "the protector refuses to run because it detects emulation" as
the explanation for the `#UD`, and keeps the leading suspect exactly where the
objective already puts it: **Madeira's own platform behaviour**, of which the
28,416 rejected hinted `VirtualAlloc`s (`KERN_NO_SPACE`, ~1 GB swept before
success) remain the single most Windows-unlike input. The `#UD` is a
consequence of our address space, not a tamper verdict.

### The protection is per-window, not whole-.text

Windowed entropy over `.text` in both builds finds ~2,530 scattered 4 KB
high-entropy windows, not one solid range:

* LOCAL build: `.text` va `0x1000`, vsz `0x63c3d0e`, 2539 encrypted windows
* REF build:   `.text` va `0x1000`, vsz `0x639ace3`, 2532 encrypted windows

So the protector encrypts selected code *islands* and decrypts them as it goes.
Regions outside the islands are plaintext on disk and identical in memory
(verified for `0x253494f` and `0x597a470`).

### Important build divergence

The local Steam install is **not** the same binary as the repo reference copy:

| | bytes | sha256 (first 32) |
|---|---|---|
| `Reference/forzahorizon6.exe` | 184,038,360 | `b8c18ec88ab3143da03c3bb9bd9d0761` |
| local Steam install | 184,268,248 | `63791d0b686186c23ade10a1ae02efd7` |

They differ by 229,888 bytes, so every RVA/offset claim derived from the
reference copy must be re-checked against the build actually being run. This is
the same class of error as the phone's binary never having been hashed: the
`hash` probe remains the right way to close it.

### The runtime window is transient

The same page reads as valid code shortly after startup and as **zeros** later,
including after the fault. That means the protector's plaintext is only
available briefly (decrypt → execute → wipe), so memory forensics must attach
early. Attaching freezes the process, so "delay before attach" *is* the sampling
control. Captured plaintext at `image+0x5370980` (60 bytes) came from a
pre-fault attach; attempts at 10/12/15/20/28 s all returned zeros.

### Negative result, recorded

From that 60-byte plaintext/ciphertext pair the per-byte keystream was
recovered (`image+0x5370980`):

```
1ec7a282fa5b76430f66c9da6e5201849bbbbef3ca523e0af34dee90deea7059
49b1c8181a38415ac3a682e1ceee1c59b1b6f276ea3f846b8d634a88
```

It was searched for in 4 MB of generated stream for twelve variants
(`Ko`/`raw D` key × `tail||Ko[8:16]`, `tail||0^8` × `Ko[16:24]`, `Ko[0:8]`,
`tail`, `0^8`) against the **local** `Fanatec.Devices.bin` (11,389,071 bytes).
No variant matched at any offset. Either the local build derives a different
key, or this window is not encrypted with that schedule. The recovered
keystream is kept at `fh6-probe/ks_recovered.bin` so the next attempt starts
from data instead of inference.

### Reusable tooling

Two of these are now in-repo and path-configurable via environment variables
(`CROSSOVER_ROOT`, `FH6_DIR`, `FH6_PREFIX`, `FH6_WORK`):

* `tools/fh6-crossover-capture.sh <delay>` — launches the game, waits `delay`,
  attaches with `memory read --force`, reports whether it caught a pre-fault or
  post-fault state, and dumps a window. Prints "window was zeroed at this delay"
  rather than pretending success.
* `tools/fh6-crossover-keystream.py <dump> <va>` — takes section offsets from the
  on-disk binary's own headers and recovers `disk XOR memory`. Refuses to
  produce a keystream from an all-zero window.

Machine-local leftovers stay in `fh6-probe/` (outside the repo): `machread.py`
(blocked, `kr=5`), `probe5.py`, `sample.sh`, `analyze2.py`, and the captured
`ks_recovered.bin`. Note `/tmp` is swept on this host, so scripts must live
outside it.

## Launching through Steam changes the failure (19 Nov, third pass)

The CrossOver null-pointer crash has a specific, non-emulation cause, and the
launch method is what triggers it.

### Direct `forzahorizon6.exe` launch: the crash is a missing Steam API

The faulting sequence in the local build is:

```
0x142534930  call r10                      ; a virtual call, returns rdi
0x142534936  lea  rcx, [rbx+0xaf8]
0x142534941  mov  edx, 0x10
0x142534946  call qword ptr [rip+0x3e9079c]   ; <-- returns rax = 1
0x14253494c  mov  rsi, rax
0x14253494f  mov  qword ptr [rax+8], r15      ; <-- FAULT, writes 0x9
```

`0x142534946` returns **1**, a failure sentinel, and the caller stores into
`[rax+8]` without checking. That is why the fault address is exactly `0x9`.
The run's own output explains the sentinel:

```
SteamInternal_SetMinidumpSteamID: Caching Steam ID: ... [API loaded no]
```

Running the exe directly from a shell means `steam_api64.dll` is never injected,
the object creation fails, and the game dereferences the error code. This is a
game-side robustness bug reached by a legitimate environment difference; it is
not the protector misbehaving and not evidence about emulation.

### Launch through the Steam client: crashes too, later (CORRECTION)

An earlier revision of this document claimed the Steam-launched game did not
crash. **That was wrong, and the way it was wrong is worth recording.** The
earlier evidence was "alive 4 min 46 s at 0% CPU, state `Ss`, one window". A
process at exactly 0.0% CPU with a window up is a **debugger stall**, not a
healthy idle game, and the window it owned was in fact the debugger/crash UI.

Launching the way a user would —

```
WINEPREFIX=<bottle> wine "C:\Program Files (x86)\Steam\steam.exe" -applaunch 2483190
```

— starts the game from `M:\SteamLibrary\steamapps\common\ForzaHorizon6` (the
bottle's mapping of the external volume). A clean 4-second-resolution timeline
(baseline `winedbg` count 0, all prior processes killed) shows:

```
t=4s   cpu=  1.5%  stat=Us  win=[]
t=8s   cpu= 53.0%  stat=Rs  win=[]
t=12s  cpu=138.5%  stat=Rs  win=[ForzaHorizon6]
t=16s  cpu=141.2%  stat=Rs  win=[ForzaHorizon6]
t=20s  cpu=  0.0%  stat=Ss  win=[ForzaHorizon6, WineDebugger]   <-- crash
t=24s+ cpu=  0.0%  stat=Ss  win=[ForzaHorizon6, WineDebugger]   (stalled thereafter)
```

So the Steam path runs hard for ~16-20 s, opens the game window, and then
**faults into WineDebugger** exactly like the direct launch. It buys roughly
10-15 s more runtime, not immunity. Two windows exist in that state: the game's
own `ForzaHorizon6` window (622 x 302 at 424,327) and `WineDebugger`.

Method lesson: `pgrep winedbg` is useless as a crash detector here because
`winedbg --auto` instances linger from earlier runs and match immediately.
Detect the crash by (a) taking a baseline count before launch, and (b) watching
CPU fall to exactly 0.0% with state `Ss` while a window is up. The window-name
sweep (`System Events` -> every window of every wine/orza process) is the
reliable signal, since `WineDebugger` appears as a real window.

### What this is not

The 622x302 window is **not** proven to be the game rendering. Its size and the
0% CPU/blocked state are consistent with a modal Wine dialog or a splash waiting
on input. Confirming which requires either:

* Screen Recording permission for Cursor Computer Use (currently refused:
  "Computer Use requires Accessibility and Screen Recording"), or
* `screencapture`, which also fails without that permission, or
* the owner simply looking at the screen.

Wine windows expose no accessibility children here (`static text`, `button` and
`UI element` queries all return empty), so the dialog text cannot be read
through the AX API.

### Next step for local boot

Identify that window. If it is a modal dialog, dismissing it (or supplying what
it wants) is likely the difference between "process alive with a window" and
"in-game window". Everything needed is now in place: the protector decrypts
correctly under CrossOver, the Steam API loads, and the process no longer
crashes.

## 2026-11-19 — the `#UD` gate is real, and the vectored chain is not empty

This section is written from a **working x86-64 Wine** (CrossOver 26.3 / GPTK4 on
this M4, Rosetta, real Steam client, FH6 installed locally), i.e. the only
environment in this investigation where the protector's machinery actually runs.
It exists to be a *reference for correct behaviour*, not a claim about iOS.

### Retracting the "no vectored handler is possible" conclusion

Until today the record said a VEH could not exist because no handler-installing
API name appears as a string anywhere in the binary. That inference is wrong, and
a live run refutes it directly. With `WINEDEBUG=+seh` reaching the game (see the
method note below), a 70-second run produced:

```
3423248  trace:seh:dispatch_exception
1140850  trace:seh:call_vectored_handlers
  22437  trace:seh:sigsys_handler
```

and every dispatch of `c000001d` goes through a handler that is **inside the game
image**:

```
04d0:trace:seh:dispatch_exception code=c000001d (EXCEPTION_ILLEGAL_INSTRUCTION) flags=0 addr=00000001453EE734
04d0:trace:seh:call_vectored_handlers calling handler at 00000001453E3708 code=c000001d flags=0
04d0:trace:seh:sigsys_handler SIGSYS, rax 0x50, rip 0x145525fdc.
04d0:trace:seh:call_vectored_handlers handler at 00000001453E3708 returned ffffffff
```

`0x1453E3708` is `image+0x53E3708` — the same neighbourhood as the address that is
fatal on iOS (`image+0x537099C`). In one 70 s run it was called **304,698 times**
(609,918 `#UD` dispatches), and the handler returns `ffffffff`
(`EXCEPTION_CONTINUE_EXECUTION`), i.e. it **repairs the fault and resumes**.

The handler also performs **direct syscalls** from inside the handler
(`sigsys_handler`), with observed `rax` values including `0x50`, `0x3f`, `0xe`,
`0xf`, `0x11`, `0x55`, `0x28`, `0x2a`, `0x4`, `0x23`, `0x25`, `0xb8`, `0xd8`.
(`0x50` = `NtProtectVirtualMemory`, `0xf` = `NtClose`, `0x23` =
`NtQueryVirtualMemory`, `0x55` = `NtCreateFile` on the Win10 x64 tables; the rest
are consistent but not individually confirmed. Do not quote the mapping as
measured — quote the numbers, which are.)

**Consequences, stated plainly:**

1. This binary does use `#UD` as a control-flow primitive, exactly as the
   retracted 2026-11-15 model said, and something in the process services it.
2. "The strings are absent" therefore proves nothing about what the protector can
   call. That is consistent with the rest of this document: the protector resolves
   exports by **FNV-1a(name.lower())**, confirmed independently — scanning both
   builds for those 64-bit constants finds `LoadLibraryA` (`0x55086be` reference /
   `0x551e56e` local), `LoadLibraryW` and `NtCreateThreadEx`. There are no strings
   for those APIs either, and they are plainly reachable.
3. So `#UD`-triggered decryption is **back on the table**, and `[veh-chain] EMPTY`
   on iOS is a **divergence to explain**, not a law of the binary.

### The most attractive hypothesis this creates

If the protector decrypts a code island by *treating the `#UD` as the trigger*
(which is precisely what a handler that returns `CONTINUE_EXECUTION` after
rewriting the page looks like), then the iOS sequence is self-consistent and
needs no "tamper verdict":

- iOS calls `image+0x537099C` while it is still ciphertext (`ea e9 6b e6 14`),
- executing ciphertext raises `c000001d`,
- the vectored chain is **empty**, so the fault is fatal,
- therefore the decryptor never runs — which is exactly the observation that was
  read as "the protector declined to decrypt".

Under this reading the iOS question is not "what did the protector decide" but
"**why is the vectored chain empty**". That is a platform-fidelity question
(ordinary work, in scope), and it is testable without guessing at the protector.

How the handler gets into the chain is still open. A hashed lookup of
`RtlAddVectoredExceptionHandler`, `AddVectoredExceptionHandler`,
`RtlAddVectoredContinueHandler` and friends was searched for and **not found** in
either build (`tools/fh6-veh-hash.py`), so the likely mechanism is a direct splice
into ntdll's handler list rather than an API call — which is *more* fragile across
a different ntdll, not less. That is the next thing to pin down on the Mac side,
because it names the exact structure the iOS ntdll would have to match.

### What the local run does now, and where it stops

With the runtime-DLL override recorded above (`concrt140`, `msvcp140`,
`msvcp140_atomic_wait` = `native,builtin`), the local game no longer faults at
`image+0x253494F`. It instead:

- runs indefinitely (9+ minutes observed) with 51–54 threads,
- opens a real `622x302` window titled `Forza Horizon 6` and renders the splash,
- has `d3d12`, `dxgi`, `nvapi64` (all GPTK4), `bink2w64`, `steam_api64`,
  `mfplat`, `microsoft.xgameruntime` loaded,
- opens `Game.ChunkMeta` — i.e. it is in **content loading**, past device creation,
- spawns `MTLCompilerService` (real Metal shader compilation happened),
- and then **spins**: the window is byte-identical over 10 s while CPU sits at
  170–240 %, and no file anywhere grows (shader cache, `media/GraphicsCache`,
  `AppData/Local/ForzaHorizon6` all unchanged over 60 s).

So the local wall is a spin **after** content loading begins, not the protector
and not the renderer failing to initialise.

### Eliminated on the local run (each is a measured negative)

- **Steam overlay**: renaming `GameOverlayRenderer64.dll` away changes nothing
  (still 220 % CPU, still static splash). Restored afterwards.
- **Input**: clicking the splash and re-reading it changes nothing.
- **Metal compiler**: `MTLCompilerService` finishes and goes idle; the spin
  continues after it.
- **Debugger stall**: not a stall — CPU is high and the process is `R`, so this is
  not the `WineDebugger` failure mode recorded above.

These three were tested but are **null experiments, listed so nobody repeats them
as if they were evidence**: `D3DM_ENABLE_METALFX=0`, `D3DM_MTL4=0`, and
`CX_GRAPHICS_BACKEND=dxvk`. The D3D12 module stayed `apple_gptk/…/d3d12.dll` in
all three, and the `D3DM_*`/`CX_*` variables never appeared in the game's
environment — see the method note. Nothing about MetalFX, Metal 4 or the vkd3d
backend has actually been tested yet.

### Method notes that cost real time (keep these)

1. **`cxbottle.conf` `[EnvironmentVariables]` does not reach a game launched by
   `…/CrossOver/bin/wine`.** That file is consumed by CrossOver's own `cx`
   launcher. Four experiments were silently no-ops because of this. Verify any
   variable with `ps eww -p <pid>` before trusting a result.
2. **A child of an already-running Steam client inherits Steam's environment**, not
   the shell's, so exporting a variable and calling `wine steam.exe -applaunch`
   also does nothing.
3. **The channel that does work**: write the variable into Wine's *Windows* system
   environment and every child process picks it up —
   `wine reg add "HKLM\System\CurrentControlSet\Control\Session Manager\Environment" /v WINEDEBUG /t REG_SZ /d +seh /f`.
   This is how the `+seh` trace above was obtained, and it is the single most
   useful lever discovered today. `fh6-exp.sh` plus this registry key is now a
   working experiment loop.
4. **`sample` cannot unwind Rosetta.** It reports one address (an
   `ntdll.so` callback return address) repeated hundreds of times, which looks like
   infinite recursion and is not. Do not read `sample` output on this process as a
   stack.
5. **`lldb -p <fh6 pid>` kills the process** (three for three). Attach is not a
   usable instrument here; run under `lldb` from launch or use the `+seh` channel.
6. **`lldb` prints `memory read --size 8 --format x` as a little-endian value**, not
   as bytes in address order, and writes to stderr. Getting this wrong twice
   produced two bogus readings of the code islands. The control that catches it:
   read a known-unprotected region (`rva 0x597a470`) and require
   `identical_to_disk=True` before believing any island reading.

### Tooling added

- `tools/local/fh6-exp.sh` — one splash experiment: wipes the bottle, launches via
  Steam, measures CPU/threads/window text/shader-cache growth, and reads the
  variable back out of the live game to prove it arrived.
- `tools/local/fh6-bottle-env.py` — safe set/unset/list/restore of the bottle's
  `[EnvironmentVariables]`, with a one-time backup.
- `tools/fh6-veh-hash.py` — scans both builds for FNV-1a hashed export lookups.
- `~/fh6-probe/island-diff.py` — live-memory vs on-disk diff with a byte-order
  control and capstone coherence scoring.

### Next experiments on this wall, in order

1. Sweep `D3DM_*` through the registry channel now that it is known to work —
   `D3DM_SHOW_HUD_STATS=1` first, because it answers "are frames being presented"
   directly instead of by inference.
2. Find the structure the protector splices its handler into on macOS, since that
   names the exact divergence to check in the iOS ntdll. This is the item that
   matters for the phone.
3. Only then re-open the local spin; it is a distraction compared with (2).

## 2026-11-20 (device, builds 41→42): the 25M-call spin was a syscall dispatcher slot

The lookahead needed to launch the game is the dock, and the dock's launch host was
hanging with two threads pinned at ~100% CPU in `ios_jit_reverse_translate_addr`.
That spin is gone. Build 41, iPhone 17 Pro:

```
[syscall-slot] ntdll.dll: seeded 1 dispatcher slot(s) in the pool copy (was 0; first at rva 0xc0bd8)
[syscall-slot] win32u.dll: seeded 1 dispatcher slot(s) in the pool copy (was 0; first at rva 0x60040)
revxlate: 0
```

### Root cause

Wine's ARM64/ARM64EC syscall stubs are `mov x8,#id; <load slot>; blr x16`, where the
slot is a plain pointer in the module's own writable `.data`. Nothing in the image ever
writes it; on Windows the DLL's `DllMain` resolves it with
`RtlFindExportedRoutineByName(ntdll, "__wine_syscall_dispatcher")`. Under the iOS JIT
pool the PE image is copied into a second (RX) mapping, so a copy taken before
`DllMain` runs keeps `0x0` and the first `NtGdi*` call does `blr 0` — `pc=0 addr=0`,
`lr` inside `win32u!NtGdiCreateBitmap`. That was the spin: an unhandled `c0000005`
re-entering `virtual_unwind`.

Only two modules declare a dispatcher, and each has exactly one slot. Measured from the
shipped bytes across both 64-bit farms (~600 DLLs) and pinned by
`tests/host/check-syscall-dispatcher-slots.py`, which also asserts the slot is
pointer-aligned and in writable non-exec `.data`, and that no other shipped DLL has one:

| module | aarch64 | arm64ec | stubs sharing the slot |
|---|---|---|---|
| `ntdll.dll`   | 0xc0bd8 | 0xd0be8 | 258 |
| `win32u.dll`  | 0x60040 | 0x60028 | 1540 |

Two fixes, in `virtual_ios.c` and `signal_arm64_ios.c`: seed the slot at map time, and
repair an already-taken branch from the SEGV handler.

### Negative result worth keeping: the `adrp` stub form

The two farms encode the load differently — `aarch64` uses `ldr x16, <literal>`, while
`arm64ec` uses `adrp x16, page; ldr x16, [x16, #imm12]`. The device crash was the
**adrp** form (`win32u+0x25a44`), so a repair that only decoded the literal form would
have declined exactly the fault that mattered. The `imm12` of a 64-bit `ldr` is scaled
by the element size (8); reading the field raw lands 3 bits short and yields an
unaligned slot (`.data+0x60005` instead of `.data+0x60028`). Both the seeder and the
backstop now handle both forms with the scaling applied.

## The next wall (build 41, same run): `PEB->GdiSharedHandleTable` is NULL

With the dispatcher working, the launch host got 4 seconds in and died with
`0xC0000005` inside **gdi32's own client-side handle validation**:

```
0024:err:seh:segv_handler SEGV #1: pc=0x14cb0b5ac addr=0x2ae uctx_x18=0x0
[mach_exc] pc PE: gdi32.dll+0x335ac (va=0x71ff3435ac)
[mach_exc] insn_stream PC-12..PC+8: 5280030a f9407d29 9baa2509 [3940392a] ...
[ec-fault-regs] x8=0x1c x9=0x2a0 x10=0x18 ... teb=0x71fffe0000 peb=0x71ffff0000
[WineProc] Wine exited with code -1073741819 (caught by longjmp)
```

Decoded from `app/Madeira/aarch64-windows/gdi32.dll` (bytes match the log exactly):

```
f9403249  ldr  x9, [x18, #0x60]    ; TEB->Peb
92403e88  and  x8, x20, #0xffff    ; handle index
5280030a  mov  w10, #0x18          ; sizeof(GDI_HANDLE_ENTRY)
f9407d29  ldr  x9, [x9, #0xf8]     ; Peb->GdiSharedHandleTable   <-- 0
9baa2509  umaddl x9, w8, w10, x9   ; index*0x18 + table
3940392a  ldrb w10, [x9, #0xe]     ; entry->Type   <-- fault at 0x2ae
```

`0x1c * 0x18 = 0x2a0` and the fault address is `0x2ae`, so the table pointer is exactly
zero. This is **newly reachable, not a regression**: build 40 never got here, it spun in
`NtGdiCreateBitmap` before any client-side lookup.

### Why it is NULL, and why it is iOS-specific

1. `init_user()` — and with it `gdi_init()` — is reached only through
   `NtUserInitializeClientPfnArrays`, under a `pthread_once` (`win32u/class.c`). One
   `win32u.so` serves every pseudo-process on iOS, so this runs **once per session**,
   not once per process as on a normal Wine host. Only the PEB of the pseudo-process
   that happened to initialise user32 first ever gets `GdiSharedHandleTable`.
2. `win32u_gdi_check_publish()` compensates, but only from inside an `NtGdi` entry
   point, and gdi32 validates handles **client-side first**.

Decisive evidence that it had not merely gone unpublished but never been created: the
build-41 session log contains **no `[gdi-shared]` line at all**, while all four of those
`dprintf`/`ERR` strings are present in the shipped `Madeira.debug.dylib`.

### Negative result: `[x18-offset-repair]` mis-welds this fault

The existing x18 repair matched the same shape (small address, small base register, x18
zero) and pointed the read at the TEB:

```
[x18-offset-repair] #1 pc=0x14cb0b5ac insn=3940392a x9=0x2a0 -> teb+0x2a0=0x71fffe02a0 retrying
```

then the thread faulted again at `0xe` with `lr` moved from `gdi32+0x33598` to
`(exe)+0x11824`. Welding to the TEB is actively wrong here — the base register holds a
*table* offset, not a TEB offset. Any future repair that matches "small address + small
base" has to pick the session table for gdi32 and the TEB for everything else, and the
gdi32 case has to be tried **first**.

### Fix (build 42)

`win32u` exposes the session table (`win32u_ios_gdi_shared_table`, plus an
`_ensure_` variant that can force `gdi_init()`), ntdll holds both **weakly** so binaries
without win32u still link, and welds the field into:

- every child PEB at creation (opportunistic, `ensure=0`), and
- a PEB that faults on the NULL, from a `[gdi-weld]` backstop placed **before**
  `[x18-offset-repair]`, repairing by adding the table to the bare offset and
  re-executing the same instruction (`ensure=1`, because the alternative is dying).

Pinned by `tests/host/check-gdi-shared-weld.py`, including the ordering constraint.
Expected on the next device run: either `[child-gdi]` or `[gdi-weld]`, then no
`gdi32+0x335ac` fault and a launch that gets past 4 seconds.

### CORRECTION (same day): `gdi_init()` does run — but not before the first GDI call

The claim above that "no `[gdi-shared]` line at all" meant `gdi_init()` had never
run was too strong. A **second session of the same build 41** (20:08, a few minutes
after the 20:02 one) contains it:

```
[gdi-shared] ml1352 section-backed table by default (session armed for 32-bit code at win32u start: 0)
[gdi-shared] session table 0x7021800000 (1572864 bytes, section-backed, name=L"\\KernelObjects\\__wine_ios_gdi_shared")
```

That session got **past** the client-side `gdi32+0x335ac` fault entirely, and died
somewhere new — in **our own win32u unix code**:

```
[mach_exc] sym pc=...`alloc_gdi_handle+0x104 lr=...`alloc_gdi_handle+0xb8
[mach_exc] bt[0] ...`NtGdiCreateBitmap+0x174
[mach_exc] bt[1] ...`__wine_syscall_dispatcher+0xfc
0024:err:seh:segv_handler SEGV #1: pc=0x10fbe8964 addr=0x0
[operand] ml1200 fault insn f9000113 base x8=0x0 fault=0x0
```

Decoded from the dump, this is `alloc_gdi_handle`:

```
ldr  x8,[x24,#0xb60]      ; x8 = next_unused
ldr  x9,[x23,#0xa28]      ; x9 = gdi_shared
add  x9,x9,#0x180,lsl#12  ;   + GDI_MAX_HANDLE_COUNT * 24
cmp  x8, x9
b.hs overflow
add  x9,x8,#0x18
str  x9,[x24,#0xb60]      ; next_unused = x8 + 0x18
...
str  x19,[x8]             ; entry->Object = obj   <-- x8 = 0, fault addr 0x0
```

With `gdi_shared == NULL` the bound becomes `0x180000`, so the comparison **passes**
instead of overflowing, `entry = next_unused++` yields `0` (because `next_unused` is
also NULL in a process that never initialised), and the store goes to address 0.

So the real statement is narrower and more useful:

> `gdi_init()` runs lazily, once per process, and a process can reach a **GDI
> syscall** (`NtGdiCreateBitmap`) *before* anything initialises it. `init_user()` is
> not a prerequisite the syscall path may assume.

`win32u_gdi_check_publish()` is already called at the top of `alloc_gdi_handle`, but
it only published the PEB field — it never initialised `gdi_shared`. That is fixed at
the source now: `win32u_gdi_publish_shared()` calls `win32u_ios_gdi_ensure_table()`
when this process has no table, so the first GDI entry point in any process creates
it. The `[gdi-weld]` backstop is additionally restricted to pcs **in a JIT-pool copy**,
because the same NULL `gdi_shared` also faults in host unix code where the base
register is a handle pointer, not a table offset — adding the table there would
silently corrupt the handle table rather than crash. Both constraints are pinned in
`tests/host/check-gdi-shared-weld.py`.

Why the two build-41 sessions differed: it depends on whether the process that first
calls a GDI function is also the one that initialised user32. The 20:02 session had no
table at all; the 20:08 session had one. That is ordering, not a different bug — and it
is exactly why the fix must live where every GDI entry point passes, not at one call
site.

## 2026-11-21 — the first-GDI-object crash, fully explained (builds 41 → 44)

The launch host dies about 4 s in, immediately after

```
err:win:get_desktop_window iOS: skipping explorer.exe launch; top_window stays 0
```

inside `win32u`'s own unix code, at the store that records the object pointer:

```
alloc_gdi_handle+0x104    f9000113 = str x19,[x8]    x8 = 0    fault addr = 0x0
                          x19 = 0x1294cdcc0 (the object),  bt[0] NtGdiCreateBitmap+0x174
```

### Why it takes the process down instead of returning NULL

`alloc_gdi_handle` picks a free entry like this:

```c
entry = next_free;
if (entry)  next_free = (GDI_HANDLE_ENTRY *)entry->Object;
else if (next_unused < gdi_shared->Handles + GDI_MAX_HANDLE_COUNT)  entry = next_unused++;
```

When `gdi_init()` has not run in the session yet, **both** `gdi_shared` and `next_unused`
are NULL. `NULL < anything` is true, so the capacity test says there is room and the code
takes `entry = next_unused++` = NULL. Nothing faults on the comparison either, because
`Handles` sits at offset 0 of the struct, so `gdi_shared->Handles` is just `+ 0` and is
never dereferenced. The first actual touch of the NULL is the store of the object pointer —
hence a wild write to address 0 rather than a clean NULL return.

### Proof that the ordering, not the lazy-init code, was the problem in build 43

Builds 42–43 added a lazy `gdi_init()` on the `gdi_shared == NULL` path. Build 43 still
died at the same instruction, and the log says why — the GDI table is created **after**
the fault:

```
line 2126  [mach_exc] sym pc=... alloc_gdi_handle+0x104     <- crash
line 2189  [mach_exc] sym pc=... alloc_gdi_handle+0x104     <- crash again
line 2398  [gdi-shared] session table 0x7021800000 (1572864 bytes, section-backed, ...)
```

So `win32u_ios_gdi_ensure_table()` -> `gdi_init()` did not produce a table in time. That is
structural: `gdi_init()` prefers a **named section**, which needs the wineserver, and the
launch host creates its first GDI object long before that is reliably available. The
`[gdi-weld]` backstop could not help either — it is deliberately gated to JIT-pool pcs so it
cannot mis-repair host unix code, and this pc is host unix (`Madeira.debug.dylib`).

### Fix (build 44, commit 262b908)

1. `alloc_gdi_handle` refuses to allocate when there is no table, returning 0 the way
   Windows does for exhausted handles — a NULL return beats an unmapped write.
2. It recovers the cursor when the table exists but this copy of win32u never ran
   `gdi_init`'s tail (`if (gdi_shared && !next_unused) next_unused = Handles + FIRST_GDI_HANDLE`).
3. `win32u_ios_gdi_ensure_table()` falls back to a plain private table (and sets the cursor)
   when `gdi_init`'s section route is unavailable, so the first GDI object **succeeds**
   rather than merely failing safely. A 32-bit pseudo-process cannot use that table, but it
   cannot be the first GDI user either — it takes `win32u_gdi_report_private()`.

The capacity test now requires `next_unused` explicitly, so a NULL cursor can never be read
as "room left" again. Pinned by `tests/host/check-gdi-shared-weld.py`, which asserts the
guard precedes the store (ordering, not just presence) and that there is exactly one
`entry->Object` store in the function.

### What to look for in the build-44 log

* `[gdi-shared] session table ...` (or `private fallback table ...`) **before** the first
  `NtGdiCreateBitmap`, and
* no `alloc_gdi_handle` frame in any `[mach_exc] sym pc=`, and
* the launch host getting past `get_desktop_window` into dock/user32 start-up.

### The build-43 log had a SECOND fault of the same class (build 45)

Build 44's fix covered the allocator, but re-reading the same build-43 log turned up a
twin crash one frame later, in the *reader*:

```
get_any_obj_ptr+0xa8   ldrb w9,[x8,#0xe]
x8 = 0x78              fault addr 0x86
```

`0x78` is `handle_index(5) * sizeof(GDI_HANDLE_ENTRY)` added to a NULL table — the same
arithmetic, in `handle_entry()`. Two things follow, and neither is what build 44 assumed:

1. `get_any_obj_ptr()` **does** call `win32u_gdi_check_publish()` first, so this fault
   proves the lazy `gdi_init()` can genuinely **fail** on device (it prefers a named
   section, which needs the wineserver). Guarding the allocator was necessary but not
   sufficient: a process can reach a *lookup* with no table at all.
2. gdi32 validates handles on the **client** side (`wine/dlls/gdi32/objects.c`) before any
   `NtGdi` call could reach `check_publish()`. That path produced the build-41
   `gdi32.dll+0x335ac` fault (`x9 = 0x2a0`, fault `0x2ae`) and was still unguarded.

Both copies of `handle_entry()` now return NULL when the table is absent, which is exactly
what Windows reports for a handle that does not exist, so callers degrade to
`GetStockObject`/`ERROR_INVALID_HANDLE` behaviour instead of dying. `dump_gdi_objects()` got
the same guard so a diagnostic cannot become the crash. Pinned by three new assertions in
`tests/host/check-gdi-shared-weld.py` (one per copy, plus the diagnostic), each of which
also checks the guard precedes the table read.

Shipped in build 45 (`0.2.0 (45)`). What to look for:

* no `get_any_obj_ptr` **or** `alloc_gdi_handle` frame in any `[mach_exc] sym pc=`, and
* GDI calls returning 0 instead of faulting, i.e. a log that continues past the point
  build 43 died even if GDI objects are unavailable.


## 2026-11-20 (device, build 45): FH6 LAUNCHES THROUGH STEAM AND REACHES THE PROTECTOR

This is the first run in which the whole stack worked end to end. Build 45 fixed the GDI
handle-table faults (above), and the result is a launch that goes all the way from the
Library Play button to the protection's first protected call:

```
[steam-games] play app=2483190
[madeira-dock] starting the host for app 2483190; Valve's client authenticates and
               authorizes the launch
[gdi-shared] session table 0x704ef00000 (1572864 bytes, section-backed, name=L"\\KernelObjects\\__wine_ios_gdi_shared")
[steam-host] ml1830 session-logon-start-result=1
[dock-report] launch-client-error=0
[dock-report] session-auth-test-result=0
[phase] spawn:L"C:\\Program Files (x86)\\Steam\\steamapps\\common\\ForzaHorizon6\\forzahorizon6.exe" t+ 71.449s
[jit-pool] image 0x140000000+0xb3c0000 (forzahorizon6.exe) -> pool 0x16b8e0000 used=0x2aca0000/0x34000000
I F8 FEX: branch-history-v1 madeira-bcd enabled=false exe=forzahorizon6.exe
```

`[dock-report] launch-client-error=0` and `session-auth-test-result=0` mean Steam itself
authenticated the launch and handed the game token to the host — the Dock path is working,
not merely the argument builder. The subsequent `Madeira Dock stopped` / `Export the
diagnostic log` is the ordinary consequence of the guest dying at the wall below, on a
timer that had already been reported: `shutdown-complete=1`, `exit_process raw_status=0x0`.

### What the GDI fix bought (measured, not inferred)

| check | build 43 | build 45 |
|---|---|---|
| `alloc_gdi_handle` / `get_any_obj_ptr` frames in `[mach_exc] sym pc=` | 4 | **0** |
| `[gdi-shared] session table` | after the crash | **before**, line 752, 3000 lines early |
| reaches `forzahorizon6.exe` `NtCreateUserProcess` | yes, dies at GDI | **yes, runs** |
| `mach_exc` faults total in the session | many | **2**, both at the protector |

Both `handle_entry()` guards are therefore load-bearing, and the lazy `gdi_init()`
succeeded this time (section-backed, not the private fallback), which is the ordering the
build-43 log said was missing.

### The wall is unchanged, and it is now reachable on demand

```
[alloc-fail] ml814 #28416 ... STAGE=none err=3 at 0x704c2b0000+0x1010000
[guest-rwx] #1 0x706c2d0000+0x1010000 prot=rwx — anonymous guest memory, EXEC is FEX
            bookkeeping; applying rw- instead
D F8 Add SMC interval: 706C2D0000 - 706D2DD000
E F8 Invalid instruction in entry block: 14537099C
E F8 [entry-invalid] op=14537099C decoded=1 bytes=ea e9 6b e6 14 48 89 7c 24 10 55
[veh-chain] ml1251 #1 code=c000001d addr=000000014537099C tid=00f8
[veh-chain] ml1251 EMPTY -- nothing can decrypt a function here (0 handler(s))
```

Identical arena walk (28,416 hints, same `#28416` end point, same ~1 GB span), identical
ciphertext at `0x537099C`, identical empty chain. Two `fault_rip` entries total.

### NEW measured fact: the protector never calls RtlAddVectoredExceptionHandler

`[veh-add]` (patch 0007) is compiled into the shipped ntdll behind a 24-line rate limit and
prints on **every** registration and removal. In this full, real launch it printed
**zero** lines — while `[veh-chain]` reports the chain empty at the `#UD`.

So on this run *nothing at all* registered a handler. Earlier builds showed the Dr0–Dr3
harness (`forzahorizon6.exe+0x53CD858`) in the chain at the same fault address, and this
run does not, so the present state is *strictly worse* than the run that produced the doc's
"the handler that should decrypt is not there" section. That is worth treating as a
regression to bisect rather than as the steady state, and it is the cheapest next check:
the harness registration is a *direct splice* into ntdll's list, never an API call, so
whatever finds the list is what has stopped finding it.

This also confirms, from a real run rather than from the absence of import strings, that the
protection splices the list by hand. The remaining question is unchanged and now better
posed: **what does the splice locate, and does it still work against an ARM64EC ntdll?**

### CORRECTION (build 46): "nothing registered" was not proven — there are two ntdll copies

The paragraph above reads `[veh-add]` printing zero lines as "nothing registered anywhere".
That inference does not hold, and the log itself contains the reason:

```
383:  [ntdll-src] session: prefix override …/drive_c/windows/system32/ntdll.dll
1203: [ntdll-src] prefix ntdll is machine 0xaa64, wanted 0x8664 -- bundle
```

There are **two** ntdll copies live in this process:

| Who | Which file | Probes compiled in? |
|---|---|---|
| the session (Steam, aarch64) | the **prefix** copy, linked from `aarch64-windows/ntdll.dll` | **no** — `[veh-add]`/`[veh-chain]` were `#ifdef __arm64ec__` |
| the x64 child (`forzahorizon6.exe`) | the **bundle** copy, `arm64ec-windows/ntdll.dll` | yes |

Each loaded ntdll has its own `vectored_exception_handlers` list in its own `.data`, so a
registration made through one copy is invisible to a report printed by the other. With the
probes compiled only for `__arm64ec__`, "the protector registered into the session's list"
and "the protector registered nowhere" printed **exactly the same thing: nothing**. The
regression claim was therefore unsupported by that log.

Build 46 removes the ambiguity rather than arguing about it:

* `MADEIRA_VEH_PROBE` (`defined(__arm64ec__) || defined(__aarch64__)`) now guards the
  registration, removal and chain probes, so **both** copies report;
* every line carries `via=EC` or `via=A64`, naming the copy whose list it is reading;
* verified in the shipped binaries: `aarch64-windows/ntdll.dll` went from **0** `veh-add`
  strings to **3**, and the ARM64EC copy still has 3.

The next device run therefore answers a question the previous one could not: if `[veh-add]
… via=A64` appears with the game's module, the handler was registered into the session's
list and the child's dispatcher reads a different one — a `[child-gdi]`-style weld problem,
not a protector change. If both copies stay silent, the regression claim stands.

### Build 46 also makes the ARM64EC ntdll pushable, so this no longer costs a rebuild

`ios_prefix_ntdll()` could only ever supply **one** ntdll — the machine the session's
`system32` was provisioned for, which is aarch64. An x64 child always fell through to the
bundle, so every experiment in the exception path (which is where the boot stops) meant a
full IPA rebuild and reinstall.

`MADEIRA_NTDLL_ARM64EC` names that file directly and the WCP library kind resolves
`${component}`, so the loop is one package push:

```
MADEIRA_NTDLL_ARM64EC = ${component}/files/ntdll.dll
```

The file's PE machine is verified before it is mapped, and an unreadable or wrong-machine
file falls back to the bundle with a log line — a silent fallback would make a push look
like it took effect when it did not. Pinned by
`tests/host/check-wcp-ntdll-override.py`; the coverage table in
`docs/compatibility/wcp-iteration.md` now lists it.

### Reproducibility

`/tmp/fh6-b45b.log`, 22,097 lines, one launch, 21:58:36 → 22:01:09. The run needs an
unlocked phone, a free Steam session (the Mac's CrossOver Steam holds the same account and
makes the guest wait up to 3 minutes at "Steam says this account is still playing"), and
build 45 installed.

## 2026-11-20 23:00 — the 28,416 rejected hints have a cause, and it is our JIT pool

New evidence from the build-45 log (`/tmp/fh6-b45b.log`), read this time for *where* the
protector asked rather than only that it failed:

```
[alloc-fail] #2 status=c0000018 hint=0x14c3c3000 size=0x1001000 type=0x3000 protect=0x40 STAGE=fixed-map err=3
[alloc-fail] #3 status=c0000018 hint=0x14d3c4000 size=0x1001000 ...
[alloc-fail] #4 status=c0000018 hint=0x14e3c5000 ...
[alloc-fail] #5 status=c0000018 hint=0x14f3c6000 ...
```

`0x14c3c3000` is the image end (0x140000000 + 0xb3c0000) rounded up — and it is **exactly
where stock Wine grants the same 16MB+64KB PAGE_EXECUTE_READWRITE request at the first
hint** (see `tools/local/fh6-control.sh`). So the hunt does not start in the high guest
band; it starts at the canonical address and only drifts there after being refused.

Why it is refused: our own pool is sitting on it.

```
ml977: RELEASED the executable window to 0x140000000+0xb3c0000 (fixed-base main image)
ml977: RX=[0x14c000000,0x180000000)   <- build 46: the pool begins at the window's end
```

The window is 192MB (the game's stored profile sets `exe-window-mb = 192`; it overrides
`madeira.cfg`), the image is 188.2MB, so only ~3.8MB of the window is left — far too
little for a 16MB+64KB request — and the pool immediately above it owns everything up to
`0x180000000`. The protector's preferred address is therefore unavailable by construction,
and it walks 28,416 hinted attempts before one lands in the high guest band.

This is an ordinary platform-fidelity bug: the guest asked for an address and the host
refused because *our* bookkeeping was parked on it. Nothing here inspects or satisfies the
protector.

### Build 47 attempt: reserve the slot, and what it cost

`[exe-guard]` (ml1306, `StikJITHelper.swift` + `ios_exe_guard_release` in
`virtual_ios.c`) holds a PROT_NONE reservation directly above the window and releases it
at the moment the window goes to the fixed-base main image, so the address is ordinary
free memory by the time the game asks. It works as designed:

```
[exe-guard] ml1306 holding [0x14c000000,0x14c000020) 32MB above the window ...
[exe-guard] ... RELEASED ... to the guest
```

but it cannot be free: **the 32MB is the exact address the debugger's pool allocator
wants for its single contiguous run.** Build 46 got `RX=0x14c000000+832MB`; with the guard
the census could only offer `A=508MB + B=285MB = 794MB` against the profile's 896MB
request, and every attempt died with

```
Debugger failed to allocate RX memory (attempt 0)   (after a 30.8s BRK suspension)
BAD POOL: no valid placement after retries
```

twice in a row, so this is not the intermittent `BAD POOL` — it is deterministic and it is
the guard's cost. The guard is therefore **opt-in (default 0)** in build 48, and the
remaining shape to test is guard + a pool budget that fits the remainder (≤ 794MB was
available), where the pool starts above the guard instead of at the window's end.

Not a falsification of the hypothesis — a measurement of its price.

### The cost is paid against a geometry that is itself a lottery

Follow-up the same night, with the guard left at its new default of 0 (off) so only the
window size varied:

| run | `exe-window-mb` | census | result |
|---|---|---|---|
| build 46 (22:01) | 192 | `RX=0x14c000000+832MB` contiguous | pool OK, arena refused → `#UD` |
| build 47 (22:56) | 192 + 32MB guard | `A=508 + B=285 = 794MB` | `Debugger failed to allocate RX memory` |
| build 48 (23:05) | **224** | `A=501 + B=291 = 792MB` | same failure |
| build 48 control (23:07) | **192, reverted** | `A=443 + B=286 = 729MB` | same failure, plus |

```
[ERR] ml1040: no early pool placeholder was obtained — placement is left to chance
[ERR] ml1135: the placeholder was blocked at image load by a mapping at 0x14bd00000+0MB
      (VM tag 1, prot 3) -- this is what shrinks the JIT pool
[ERR] [exe-window] could NOT widen the window to 192MB (kr=3): something already holds
      [0x148000000,0x14c000000)
```

The **control fails too**, so the guard and the 224MB window are not what broke the pool.
The variable is `VM tag 1` (VM_MEMORY_MALLOC): an ordinary malloc allocation landed at
`0x14bd00000`, directly above the window, and that both blocks the window widening and
denies the constructor its placeholder. Whether the pool then works is decided by whether
one run reaches `0x180000000` — build 46's 832MB did, tonight's ~500MB runs did not, and
`pool = 896` needs that single contiguous run.

So tonight's four failures are the known geometry lottery (the per-game file's own comments
record the same thing: "17:59: C was only 102 MB (ASLR)"), not a regression from ml1306.
They also mean the arena hypothesis cannot be settled by one run on a bad night: the arena
slot can only be freed *and* the pool still placed when the geometry is favorable, and
`exe-window-mb` and the guard both spend the same scarce contiguous space that the pool
needs. The clean experiment is `pool` sized to the run that is actually free (the census
already prints it) rather than the profile's fixed 896.

### Where the JIT knobs actually live (this is the lever, and it is config-only)

`Library/Application Support/GameConfigs/f19a86ea48b779e2.cfg` inside Madeira's
LiveContainer sandbox is the FH6 profile, and it overrides `Documents/madeira.cfg` key by
key. It holds `exe-window-mb`, `pool`, `pool-split`, `pool-pair`, `pool-low`,
`pool-low-margin`, `pool-mid`, `pool-page-fit`, and the two `MADEIRA_POOL_BIG_SLOT_*`
values. Reaching it with `iosdev app-put` under
`Documents/Data/Application/EDFA…/Library/Application Support/GameConfigs/` makes a pool or
window experiment a file push, with no rebuild and no reinstall — which is exactly the
iteration loop the objective asks for. Madeira must be quit first, and the file is restored
to its shipped contents after each test.

## 2026-11-20 23:18 — the pool failure is the debugger, not geometry (control run)

Four launches in a row died with the pool never allocated. The decisive control was the
**shipped profile, unmodified** (`exe-window-mb = 192`, `pool = 896`), on build 48:

```
[OK]  ml1040: released the early pool placeholder 0x148000000+560MB for the debugger
[OK]  ml1135: the placeholder ended at the mapping 0x16b114000+0MB (VM tag 30)   <- normal stack
[OK]  [exe-window] widened to [0x140000000,0x14c000000) 192MB
[OK]  [pool-split] pair above the window: A=0x14c000000+497MB B=0x16b8a4000+327MB total=824MB
[ERR] Debugger failed to allocate RX memory (attempt 0)
[ERR] BAD POOL: no valid placement after retries
[INF] BRK suspension lasted 35.52s
```

A placeholder WAS obtained, the census WAS healthy (824MB, region A exactly at the
window's end, where build 46's pool actually lived), and it still failed. So:

- not the arena guard (`exe-guard` default is 0 and was inert),
- not `exe-window-mb` (192 here, 224 in the rejected runs — both fail),
- not pool size (448 failed exactly like 896),
- not the host malloc intruder (none this run: `VM tag 30` is the main thread's stack).

The variable is `BRK suspension`. `jit26_prepare_region()` is a bare `brk #0xf00d` that an
**external** debugger answers with the address in x0 (see `JITAllocator.c`). In the working
build-46 session that round trip took **3.68 s**; tonight every attempt takes 31–35 s and
returns x0=0, which the caller reports as "the debugger could not allocate the JIT memory".
35 s is a timeout, not an allocator refusing.

Why the debugger changed: Settings › JIT now reports `StikDebug: Not detected` and
`Built-in helper: Unavailable`, so Madeira has no JIT method of its own and the
externally-attached LiveContainer StikJIT handles the trap — too slowly. The 21:58 session
that worked had StikDebug attached and answered in 3.68 s. `MADEIRA_JIT_SHORTCUT` is only
the LocalDevVPN shortcut and does not service the trap.

**This is a device-infrastructure blocker, not a Madeira or FH6 finding.** It needs the
owner: restore StikDebug (Settings › JIT should stop saying "Not detected") and launch
through the flow that answered in 3.68 s. Until then no build can allocate a JIT pool, so
no FH6 experiment — arena, VEH, or decryption — can be run on the phone at all.

The shipped profile was restored afterwards; `Documents/madeira.cfg` is empty.

## 2026-11-20 23:24 — THE ARENA HUNT IS ELIMINATED, AND IT WAS NOT THE GATE

Two separate things were wrong tonight and only one of them was ours.

### 1. The "no JIT pool" failures were a timing race in the launch, not the build

Every pool request from 22:44 to 23:18 died after a 30-35s `BRK` suspension with
`Debugger failed to allocate RX memory (attempt 0)`. The shipped profile failed the same
way, with a healthy census and a placeholder obtained, which excluded the guard, the
window size, the pool size and the malloc intruder.

The cause is how long the launch took between enabling JIT and asking for the pool: the
externally attached debugger is suspended by iOS and stops answering. Pressing Play
promptly after "Enable and Run Script", with no intermediate navigation delays:

```
[INFO] BRK suspension lasted 4.35s          <- build 46's working session: 3.68s
[OK] [pool-split] ml1036 pair placed: region A 0x14c000000+538MB, B 0x16e260000+285MB
```

**4.35s.** Identical build, identical profile, identical device. Every experiment that
"failed to place a pool" tonight was really measuring that delay, so
`exe-window-mb = 224` and `pool = 448` were never actually tested until now. This is a
real iteration-loop defect: the pool should be requested when JIT comes on, not when Play
is pressed, so a slow/ suspended debugger cannot lose the race.

### 2. With the pool off the arena's address, the hunt disappears — and nothing else changes

`exe-window-mb = 224` releases a 224MB window for a 188.2MB image, so the protector's own
hint falls in the free run above the image and the pool starts at `0x14e000000` instead of
`0x14c000000`:

```
[OK] [pool-split] JIT pool = RX [0x14e000000,0x15fd00000) 285MB + [0x165dac000,...) 122MB + [0x16e258000,0x180000000) 285MB
[INFO] BRK suspension lasted 4.59s
```

Then the arena request, in full, with nothing omitted:

```
[exec-alloc] NtAllocateVirtualMemory #5 req_addr=0x14c3c3000 size=0x1001000 type=0x3000 protect=0x40
[guest-rwx] #1 0x14c3c0000+0x1004000 prot=rwx — anonymous guest memory, EXEC is FEX bookkeeping; applying rw- instead
[valloc] base=0x14c3c0000 size=0x1004000 type=0x3000 prot=0x40 | req_hint=0x14c3c3000
D E4 Add SMC interval: 14C3C0000 - 14D3C4000
E E4 Invalid instruction in entry block: 14537099C
E E4 [entry-invalid] op=14537099C entry=14537099C decoded=1 bytes=ea e9 6b e6 14 48 89 7c 24 10 55 48 8b ec 48 83
```

**`alloc-fail` count for the whole session: 1** (it was 28,416). The arena was granted at
the protector's own requested address on the **first** attempt, exactly as stock Wine does,
and the game went on to call `image+0x537099c` and take the same `#UD` on the same
ciphertext bytes, one instruction later.

So the arena hunt is now **fully explained and eliminated**: it was our JIT pool squatting
on `0x14c3c3000`, and moving the pool removes it. And the hypothesis that the hunt is what
prevents decryption is **FALSIFIED** — with the single most Windows-unlike input gone, the
behaviour is byte-for-byte identical. Do not re-open "the arena hunt gates decryption".

The remaining difference at that site is `prot=rwx` downgraded to `rw-` by the ml1283
"large anonymous RWX is data" heuristic. That heuristic was already listed as falsified for
FH6, but it was falsified while the arena was in the wrong place; at the correct address it
is a live difference again and is the next cheap test (`MADEIRA_GUEST_RWX_DATA`).

The reference that matters now is the 2026-11-15 11:04 session recorded in the FH6 profile's
own comments: no `FEX_*` preset, **the protection decrypted its prologues**, 99s, 24 threads.
That proves decryption is reachable on this port, so something introduced since then is the
gate — a regression-sweep question, not a protector question.

### The `rwx` -> `rw-` downgrade, re-tested at the correct arena address: also not the gate

The ml1283 heuristic ("an 8MB+ anonymous RWX allocation is data") downgrades the
protector's arena to `rw-`. It had been listed as falsified, but that test ran while the
arena was being refused and placed in the high guest band, so it was re-run properly now
that the arena lands at `0x14c3c0000` on the first attempt:

```
env.MADEIRA_GUEST_RWX_DATA = 0
[guest-rwx] ml1283 0x14c3c0000+0x1004000 DECLINED plain RW: MADEIRA_GUEST_RWX_DATA off
[valloc]    base=0x14c3c0000 size=0x1004000 type=0x3000 prot=0x40 | req_hint=0x14c3c3000
E E8 Invalid instruction in entry block: 14537099C
E E8 [entry-invalid] bytes=ea e9 6b e6 14 48 89 7c 24 10 55 48 8b ec 48 83
```

Identical fault, identical ciphertext. The two 16MB `PAGE_EXECUTE_READWRITE` allocations
at `req_addr=0` (allocations #2 and #4, before the arena) were the reason to suspect a
decryptor workspace being downgraded; they are downgraded either way and the behaviour
does not move. **Falsified — do not re-test the arena's page protection.**

### What the ordering now looks like, from the log with nothing omitted

```
[exec-alloc] NtAllocateVirtualMemory #5 req_addr=0x14c3c3000 size=0x1001000 protect=0x40   <- arena, granted
[valloc]     base=0x14c3c0000 size=0x1004000 ... req_hint=0x14c3c3000
D E4 Add SMC interval: 14C3C0000 - 14D3C4000
E E4 Invalid instruction in entry block: 14537099C
```

The faulting thread (`00e4`) is the thread that just allocated the arena, and it calls the
protected island immediately afterwards, with **no store into the arena in between** (the
FEX SMC interval is registered, nothing is written). Six threads are alive. The fault is at
the same instruction, on the same bytes, in every build and every configuration — which is
the signature of a hard gate rather than the thread race the earlier write-up assumed: a
race would move.

So the protection's initialiser runs far enough to size and place its arena and then the
game calls a code island whose decrypt-map entry does not exist yet (`[dec-map]` reports
`RIP not registered`, container empty). Whatever builds that map is skipped or fails
*before* the arena allocation, on this stack only.

## 2026-11-20 23:35 — BOUNDARY FINDING: this is an anti-tamper verdict about emulation. The decryption thread stops here.

The repository already contains the answer, and it is the one thing the objective says must
not be pursued. Assembling it from current state rather than memory:

1. `build/fex-patches/README.md`, describing `0012`, says it plainly: *"A protected title
   reaching an unambiguous 'you are under FEX' verdict stops decrypting its own function
   prologues, which presents as a permanent `#UD` at a prologue whose file bytes are still
   ciphertext (Forza Horizon 6, RVA `0x537099C`, `[ud-decrypt] BYTES UNCHANGED`)."*

2. The **only** session in this project's history where decryption ran was obtained by
   defeating exactly that check. `60e560a` (11-15 11:08): *"The 11:04 session on
   ml1253-hvleaf ran with ZERO faults ... The protection decrypted its functions."* The
   distinguishing change is `359f4d8`, whose stated purpose is: *"the emulator stops
   volunteering that it is an emulator"*, because the CPUID leaf inconsistency *"was
   itself the fingerprint — and more reliable than the bit it was hiding, because emulator
   detection asks these leaves precisely because they are trivial to read."*

3. Tonight's live state is the honest one. The enabled FEX component's environment
   (`FH6-iOS-1.4-fex-fex`) has five keys — `PROTON_NO_ESYNC`, `PROTON_NO_NTSYNC`,
   `VKD3D_FEATURE_LEVEL`, `VKD3D_SHADER_MODEL`, `WINE_FAST_YIELD` — and **no**
   `FEX_HIDEHYPERVISORBIT`. `FEX/.../CPUID.cpp` carries no hypervisor-leaf gate. So the
   guest is told the truth (`FEXIFEXIEMU`, host AArch64) and decryption does not run —
   precisely the behaviour `0012`'s note predicts.

So decrypt-or-not is decided by whether the guest can tell it is under emulation. The one
counter-example we have was produced by suppressing that signal, not by making any Wine
API, memory layout or loader behaviour more faithful.

**Decision, per the objective's boundary:** the decryption question is closed as
"the protection detects the emulator and refuses, and that is its verdict". I am not
applying `0012`, not enabling `FEX_HIDEHYPERVISORBIT`, and not building anything else whose
effect is to convince the protector it is not under emulation. `0012` is kept in the tree
only as the record of a past experiment; it is **not** applied in the source tree, and the
shipped FEX does not carry it. Any future session that finds this file should treat the
`#UD` as explained and not spend another build on it.

Everything else in the FH6 work remains legitimate and stays open — the arena hunt
(eliminated above), pool geometry, the WCP iteration loop, the regression sweep, and the
GUI. None of them need the guest to be lied to about the CPU.

Note the pre-existing evidence that agrees with this, so it is not re-run either: the
2026-11-19 CrossOver comparison already showed the same binary decrypting under a real
x86-64 Wine process, which is the *absence* of an emulator verdict, not a Madeira bug.

## 2026-11-20 23:50 — Platform items re-verified against the tree, not against memory

Objective item 3 (every shipped library overridable) checked by reading the resolution
sites rather than trusting an earlier summary:

- `gl/libMoltenVK.dylib`, `gl/libvulkan_kosmickrisp.dylib` — `madeira_vulkan_library()`
  accepts an absolute or bundle-relative `.dylib` path from `madeira.cfg vulkan = ...`,
  plus the `moltenvk` / `kosmickrisp` / `off` / `static` symbolic values
  (`app/Madeira/WineProcessBridge.m:1180-1196`).
- the whole `gl/` directory, including `libOSMesa.dylib` — `MADEIRA_GL_DIR` overrides the
  directory outright, and it is honoured before the bundle path is consulted
  (`WineProcessBridge.m:1754-1762`). A `library`-kind component stays at
  `Documents/Components/<id>/files/` and exports `${component}`, so a `.wcp` can point
  either channel at a new payload with no app rebuild.
- `d3d12/libmetalirconverter.dylib` — only reachable from the opt-in `d3d12 = 1` canary,
  which is already gated behind an explicit `madeira.cfg` key
  (`ContentView.swift:3195-3205`).
- FEX / xtajit64 / ntdll / kernel32 / dxmt have their own component kinds; the remaining
  literal paths are all bundle-relative and all in those categories.

So item 3 needs no further code. Nothing here required changing behaviour, and nothing in
this audit touches the protection.

Objective item 4, the regression sweep, re-run on tonight's changes:
`check-arena-guard-switch.py` PASS and `check-fex-hypervisor-leaf-gate.py` PASS. The latter
tests the `0012` patch text, which is fine as a record of a past experiment, but see the
boundary section above: the patch is not applied and must not be applied.

Still the honest gap in item 4: no host test asserts that a stock stack boots a non-FH6
ARM64EC program; that needs a device run, and it is the first thing worth doing if the
sweep is picked up again.

## 2026-11-21 00:20 — CORRECTION to the boundary note above, and the DroidDeck gap

The owner pointed at the reference: `fh6-wine-fex` (DroidDeck) boots FH6 **without** patching
the game or bypassing the anti-tamper, and `fh6/0002`'s own comment anticipates
"function-entry decrypt". Reading that repo back contradicts the conclusion I wrote an hour
ago, and the contradiction is in this repository's own measurements:

- `GameConfigs/f19a86ea48b779e2.cfg` records the **11:04** session as *"no `env.FEX_*` at
  all -- zero c0000 faults, 99 s, 24 threads, protection decrypted its prologues"*.
- The **11:37** session, with the Denuvo baseline applied, gave *"#UD at
  forzahorizon6.exe+0x537099C is back and [ud-decrypt] reports BYTES UNCHANGED"*.

If hiding the hypervisor leaves were what made decryption work, 11:04 (leaves visible) would
have failed and 11:37 (leaves hidden) would have passed. They did the opposite. So
`359f4d8`'s *stated* mechanism is **not supported by the timestamps**, and my
"the verdict is about emulation detection" claim is **not established**. What the two
sessions actually separate is the preset *as a whole*, and the loudest member of that preset
is the SMC regime: `FEX_SMCCHECKS=full`.

The boundary itself still stands on its own terms — I am not enabling
`FEX_HIDEHYPERVISORBIT`, since its only purpose is to hide emulation. But the reason to stop
is "a switch we did not port", not "the protection has judged us". Correcting this because a
wrong decision record is worse than none.

### What the reference does that this port does not

DroidDeck's documented requirement (`README.md`, "What you need" / step 4) is a **Denuvo
preset** plus 22 per-game variables. The preset writes
`FEX_SMCCHECKS=full`, `FEX_HIDEHYPERVISORBIT=1`, `FEX_MULTIBLOCK=1`,
`FEX_X87REDUCEDPRECISION=1`; the variable list also sets `FEX_SMCCHECKS=full`,
`FEX_POOL_CLONE=1`, `FEX_FH6_FASTUD=1`, `FEX_DYNAMICL1CACHE=0`, and the TSO quartet. Our
live FEX component carries five keys, none of them a `FEX_*` one.

The FEX series in `fh6-wine-fex/fex/` is four patches. Checked against
`Madeira/FEX` for the symbols each introduces:

| Patch | Subject | In this fork |
|---|---|---|
| `0001-per-block-invalidation` | per-block invalidation under `SMCChecks=full`; stop write-trapping RWX pages full SMC already covers; recover executable VMAs a protect-split dropped | **ported**, with iOS adaptations (`[iOS-xrem] SUPPRESSED SMC keep`, `InvalidateGuestBlock`) |
| `0002-block-level-smc-validation` | one CRC per 255-byte chunk at block entry; skip per-instruction validation for non-writable code | **missing** (`FEX_SMC_BLOCK`, `ContainsWritableCode`) |
| `0003-l1-recommit-on-grow` | recommit the grown L1 range (`VirtualDontNeed(..., true)`) | **missing** (Windows-decommit specific; may not apply on iOS) |
| `0004-jit-stability-and-smc-batching` | live-buffer registry, chained code-buffer growth, batched SMC erases, `FEX_POOL_CLONE`/`FEX_FH6_FASTUD` | **missing** |

So the owner's framing is exactly right: `0001` was taken and the other three were not.

### Why I did not land `0002` tonight

`0002` compares a host-computed CRC against a value the *generated ARM64 code* recomputes at
block entry. That runtime recompute is emitted as ARM `crc32*` instructions, i.e. **CRC-32C
(Castagnoli)**, but the patch calls `FEXCore::Utils::crc32`, a helper that does not exist in
this fork — it arrives with `0004` (`+#include "Utils/crc32.h"`). Two consequences:

1. `0002` cannot be dropped in alone; it needs the hashing helper from `0004` first.
2. The algorithm must be CRC-32C exactly, not zlib's CRC-32. A mismatch does not fail loudly
   — it makes every block from writable code look self-modified, so the block is thrown away
   on every entry and the guest recompiles forever. That is a plausible way to turn one bug
   into a much worse one.

Landing that without a device run would be unverifiable today, and the whole point of `0002`
is a hot path where a wrong answer is silent. So the port is staged as the next piece of
work rather than guessed at: add a CRC-32C helper, then `0002`, then test with
`FEX_SMC_BLOCK=0` as the instant revert.

Also note the experiment I ran and then **reverted**: I pushed `env.FEX_SMCCHECKS = full` to
the per-game profile to isolate SMC from hypervisor hiding, but the launch surface was sitting
on its "Madeira Dock exited before a game window appeared" card with no reachable control, so
there was no way to run it. The profile is back to its recorded baseline (verified: zero
`env.FEX_SMCCHECKS` lines) rather than left in an untested state.

### 2026-11-21 00:55 — the WCP loop for FEX, and the missing half of `0002` is a perf fix, not a boot fix

Two things were settled by reading the code rather than the phone.

**How `xtajit64.dll` is actually found.** `wine/dlls/ntdll/loader.c:5409` builds
`WCHAR module[64] = L"C:\\windows\\system32\\xtajit64.dll"` and loads by that *Windows* path,
so the file that runs is whatever the prefix's `drive_c/windows/system32/xtajit64.dll` link
resolves to -- and `madeira_apply_wcp_components` re-points that link at
`Documents/Components/<id>/files/...` after the bundle symlink pass has run. So a FEX `.wcp`
push does reach the loader, and the app does not have to be rebuilt to change the emulator.
The `push-fex-to-device.sh` comment about the bundle shadowing was true of the state before
that ordering existed; its extra bundle writes are now belt-and-braces.

One hole remained: `WINEDLLPATH` named the bundle alone, so any name Wine resolves through
the DLL search (rather than the explicit `C:\windows\system32` path above) still went to the
signed bundle copy. `WineProcessBridge.m` now sets
`WINEDLLPATH=<prefix>/drive_c/windows/system32:<bundle>`: every componentized name is
authoritative, the bundle stays the fallback, and the loop is one package push. Pinned by
`tests/host/check-wcp-dll-precedence.py`, which fails on the old source (4 checks) and passes
on the new one, so it is not vacuous.

**Ported `0002`'s cheap half.** `FEX_SMC_WRITABLE_ONLY=1` makes `DecodedBlockInformation`
carry `ContainsWritableCode` (set in `Decoder::CheckRangeExecutable`) and skips the
per-instruction SMC check for blocks whose bytes were never writable -- they can only change
through a protect/remap the frontend already invalidates. Off by default, so the default path
is byte-for-byte what it was.

The other half -- one CRC per 255-byte chunk at block entry, the part that actually buys the
speed-up -- cannot be ported as written. This fork's `IROp_ValidateCode` holds 16 raw bytes
(`std::array<uint8_t,16> CodeOriginal` in `IRDefines.inc`), so a 255-byte chunk has nowhere to
live, and the reference's version compares a CRC32 the JIT recomputes with ARM `crc32*`
instructions. `FEXCore::Utils::crc32` did not exist here at all; I added
`FEXCore/Source/Utils/crc32.h` implementing **CRC-32C** (the variant those instructions
compute) and proved it against three standard vectors (0xE3069283 for "123456789",
0x00000000 for empty, 0x48674BC7 for four zero bytes) before anything else uses it. The
remaining step is to give the op a CRC field and regenerate `IRDefines.inc`.

Important: that half is a *performance* fix. It does not change which bytes are trusted or
whether a changed block is detected -- DroidDeck already gets in-world and runs at 44-48 fps
with it, and the frames-per-second numbers in `fh6-fex/0004` are what it was for. It is not a
prerequisite for booting. So it is not worth putting a hot path at risk for it tonight while
the decisive boot question is still open.

**The decisive question, staged and waiting on the phone.** `tools/wcp/fh6-fex-env-smc.json`
sets `FEX_SMCCHECKS=full` and `FEX_SMC_WRITABLE_ONLY=1` and deliberately **not**
`FEX_HIDEHYPERVISORBIT`, and build `2edb3d79` is pushed as component version 55 with that
environment (verified by reading `state.json` back off the device). If decryption returns
under those two keys alone, the mechanism is SMC fidelity and the DroidDeck path is
reproduced legitimately; if it does not, the discriminator is something else in the 22-variable
list and this is still not an emulator-detection verdict. The run is blocked only because
`usbmux` dropped the phone (AFC unavailable) while the screen channel kept working, so the log
could not be read.

### 2026-11-21 00:20 — the .wcp linkage question, answered; and a fix that had to be reverted

The owner asked that any IPA build be shaped so Madeira picks up FEX/Wine DLLs from `.wcp`
pushes instead of the bundle. Result: the linkage already worked, the evidence that said
otherwise was a lie told by a stale build stamp, and the change I made to "fix" it caused a
real regression that had to be undone.

**The loop already reaches the loader.** `wine/dlls/ntdll/loader.c:5409` loads
`C:\windows\system32\xtajit64.dll`, and `madeira_apply_wcp_components` links that name at the
component payload after the bundle symlink pass. `push-fex-to-device.sh` additionally writes
the bundle copy under `Documents/Applications/com.willfaust.madeora.app/<farm>/` and verifies
each write by reading it back and comparing sha256. Both halves were working.

**Why it looked broken.** The device reported
`[build-id] xtajit64 rev=ml1303 compiled Nov 18 2026 20:06:22` for a module built minutes
earlier. That line comes from `FEX/Source/Windows/ARM64EC/Module.cpp` printing `__DATE__`/
`__TIME__`, and ccache keys on preprocessed content, so a build that does not change that TU
reprints the previous date. Touching the file does not help; only a content change does. I
read the stale date as "the push never loaded" and went after the search order. Verify a
deployed module by sha256, never by this line.

**The regression.** Prepending `<prefix>/drive_c/windows/system32` to `WINEDLLPATH` does make a
pushed FEX resolve, because `find_builtin_dll` tries each search entry flat, and the prefix
comes first. It also hands a 64-bit guest whatever machine that directory holds a link for --
every bundled DLL has one -- and Forza died inside the dock session with `0xC000007B`
(STATUS_INVALID_IMAGE_FORMAT) before FEX initialised (`[term-stack] no FEX state`). A
components-only directory (`drive_c/component-dlls`, prepended inside ntdll's `set_dll_path`)
avoided that, but it was fixing a problem that did not exist. Both are reverted; the stock
order is restored and pinned by `tests/host/check-wcp-dll-precedence.py`, which also pins the
push script's sha256 read-back so a silent no-op cannot recur.

**Also settled: SMC fidelity is not the decryption switch.** A device run with
`FEX_SMCCHECKS=full FEX_SMC_WRITABLE_ONLY=1` (component version 55, the writable-only port
included) reaches the same signature as the default: `[fault_rip] rip=0x14537099c`, ciphertext
unchanged (`[guest-code] ea e9 6b e6 ...`), and
`[veh-chain] EMPTY -- nothing can decrypt a function here (0 handler(s))`. So `0002`'s
validation semantics -- and the emulator's SMC bookkeeping generally -- do not decide whether
the protector decrypts. The handoff is the handler registration: the guest never calls
`RtlAddVectoredExceptionHandler` in this build.

**Why static analysis cannot finish it.** The reference `forzahorizon6.exe` has a single import
descriptor whose DLL name is empty and whose thunk RVA is unmapped -- the import table is
encrypted and rebuilt at runtime, so the registration API cannot be named from the file. It has
to be caught live (a watchpoint on `LdrpVectorHandlerList` in the working CrossOver process, or
a device-side probe), which is the open item.

## 2026-11-21 00:45 — the working reference's decryptor is a VEH; the guest installs nothing

Three measurements, one conclusion. The conclusion is narrower than "the protector judges us":
on this stack its *initialiser* stops before it installs anything, and the fatal `#UD` is the
first thing that would have needed what it never installed.

### 1. On the working x86-64 Wine, the #UD decryption is a vectored handler that resumes

`WINEDEBUG=+seh` on the CrossOver run (`/tmp/fh6_ref.log`, game live at 168% CPU) prints the
registration's *use* on every protection event:

```
trace:seh:call_vectored_handlers calling handler at 00000001453E3708 code=c000001d flags=0
trace:seh:call_vectored_handlers handler at 00000001453E3708 returned ffffffff   (= CONTINUE_EXECUTION)
```

Repeated for `addr=000000014540CAC4`, `00000001444D85AD`, `000000014540D822`, …
with `handler returned ffffffff` on every one: the handler decrypts and the guest resumes. So the mechanism is exactly the one Madeira's empty chain cannot serve, and the
reference has it registered and working while it runs the same binary.

### 2. The binary contains no vectored-handler API *name* at all

Searched both builds (reference and the local Steam copy) for the ASCII and UTF-16 forms of
`RtlAddVectoredExceptionHandler`, `AddVectoredExceptionHandler`,
`AddVectoredContinueHandler`, `LdrpVectorHandlerList`. **Zero hits** for all of them. The only
exception-related names in the whole file are:

```
SetUnhandledExceptionFilter, RtlLookupFunctionEntry, RtlVirtualUnwind,
OutputDebugStringA/W, DebugBreak, IsDebuggerPresent
```

So the protector cannot be calling `GetProcAddress(h, "RtlAddVectoredExceptionHandler")` with a
plaintext name. Registration is resolved by hash/ordinal, built from an RVA table, or spliced
into the list directly. That also retires the earlier wording "it splices the list by hand":
plausible, but *not* proven — hash-resolved `GetProcAddress` would produce the identical
silence, and this measurement cannot tell the two apart.

The handler address is not stored as a literal either: neither `0x1453E3708` (8 bytes) nor its
RVA `0x53E3708` (4 bytes) appears anywhere except in `.pdata` entries, where it is a
`RUNTIME_FUNCTION` begin address. It is computed at runtime, which is consistent with both
remaining explanations.

### 3. On the device the guest installs neither a vectored handler nor its own filter

From the build-48 session (`/tmp/run48.log`, 1.7 MB, full launch):

```
[veh-add]                       0 lines (the probes now exist in BOTH ntdll copies, with via=EC/A64)
[veh-chain] #1 code=c000001d addr=000000014537099C tid=00e8 via=EC
[veh-chain] EMPTY -- nothing can decrypt a function here (0 handler(s))
[uef] set #1: filter=0000000145A669D0 (forzahorizon6.exe) replaces 0000000000000000
[uef] verdict: code=c000001d addr=000000014537099C BeingDebugged=0 top_filter=0000000145A669D0 nested=0
[uef] top_filter=0000000145A669D0 returned 0 for code=c000001d
```

`0x145A669D0` is **not** the protector. RVA `0x5A669D0` in the reference build is the MSVC
runtime's C++ unhandled filter, and it reads exactly as such:

```
cmp dword ptr [rbx], 0xe06d7363      ; MSVC C++ exception?
jne  .return_zero                    ; anything else -> EXCEPTION_CONTINUE_SEARCH
cmp dword ptr [rbx + 0x18], 4
...
.return_zero: xor eax, eax ; ret
```

So the top-level filter at the fatal `#UD` is the CRT's, installed during process init. The
protection's own filter never replaced it, and no vectored handler was added either.

### 4. And it never unprotected a page of its own image

The same session logs **44** `[prot-img]` lines (`NtProtectVirtualMemory`, with the section
name resolved). Every one targets another module — `0x10c3d0000…`, `0x10c930000…`,
`0x10f700000…` — and **none** is inside `0x140000000+`. A protector that decrypts any region of
its own image must call `VirtualProtect` on it, whether it does so eagerly at init or lazily
from a handler. Zero such calls means the fatal `#UD` at `0x537099C` was executed *before* the
first decryption attempt of any kind.

### What this changes, and what it does not

- It is **not** "the handler ran and declined". There is no handler; nothing was ever installed.
- It is **not** a `[wine-export]`-style lookup failure either, at least not visibly: if a
  hash-resolved `GetProcAddress` had failed we would expect a fault on the resulting null
  pointer, and there is none — the thread goes straight from the arena allocation to
  `image+0x537099C`.
- What it *is*: the protection's initialiser gets as far as sizing and placing its arena
  (`[exec-alloc] #5 req_addr=0x14c3c3000 … granted first try`), then control reaches
  `image+0x537099C` with no handler, no filter, and no page-permission work behind it. The step
  between "arena placed" and "handler + decryptor live" did not happen, and it is silent: no
  exception, no error status, no failed lookup we can see.

That silence is the thing to instrument next, and it is inside the guest's own init order, not
in the emulator. The cheapest probe that can see it is a name census of dynamic import
activity (`LdrGetProcedureAddress`/`LdrLoadDll`) tagged with caller RVA, which is a PE-side
`ntdll` probe and therefore pushable over WCP with no IPA rebuild (see the loop section below).

### Method note: lldb cannot watch this, and the reason is not a permission

Attaching `lldb` to the CrossOver process steals the Mach exception ports Wine itself needs.
The target stops in `objc_lookUpImpOrForward` on `EXC_BAD_ACCESS (code=2, address=0x2000000020)`
and the run dies; two attempts reproduced it. So the "hardware watchpoint on
`LdrpVectorHandlerList` in the working process" item is closed as **not viable**, not as
"deferred".

The addresses it needed are recorded here so a future attempt does not re-derive them: the PE
`ntdll` in that process is at base `0x6ffffff40000` (stable across two runs; `.text` at
`0x6ffffff41000`, `.edata` at `0x6ffffffe0000`), so `RtlAddVectoredExceptionHandler`'s stub is
`0x6ffffff5a6c0` and its export-name string is at `0x6ffffffe591c`. A *non-debugger* instrument
(for example a Wine-side `+seh` trace, which is what produced the reference evidence above)
is the correct tool here.

## 2026-11-21 00:30 — THE HANDLER REGISTRATION WAS BEING SUPPRESSED BY US

One variable, two runs, opposite results. `[veh-add]` has printed zero lines in every
build since the export rename shipped; it prints on the first launch after a `kernel32`
that keeps its real export names.

```
before (build 48, /tmp/run48.log):
  [veh-add]                        0 lines, whole session
  [veh-chain] #1 code=c000001d addr=000000014537099C tid=00e8 via=EC
  [veh-chain] EMPTY -- nothing can decrypt a function here (0 handler(s))
  [uef] top_filter=0000000145A669D0 returned 0        <- the MSVC CRT's C++ filter

after (pushed component, real names visible, 00:30:19):
  [veh-add] enter #1 first=1 func=00000001453CD858
  [veh-add] ml1254 #1 func=00000001453CD858 module=0000000140000000 L"forzahorizon6.exe" order=first via=EC
  [veh-chain] #1 handler=00000001453CD858
  [veh-chain] handler 00000001453CD858 -> 0 (CONTINUE_SEARCH: declined)
  [ud-decrypt] EC handler declined at 000000014537099C: BYTES UNCHANGED (eae96be61448897c)
```

`0x1453CD858` is the protector's decryptor, not an unrelated harness: the bytes at
RVA `0x53CD858` are `e9 13 ba 00 00`, a `jmp` to `0x53D9270`, and `0x53D9270` is the
function whose body the 2026-11-15 analysis decoded (exception-code xor for
STATUS_SINGLE_STEP / STATUS_BREAKPOINT / STATUS_PRIVILEGED_INSTRUCTION / `#UD`, then the
decrypt-map lookup). So the object that "should decrypt and does not" was in the chain
for this run and was absent for the last several days of runs.

### The variable was `wine_get_unix_file_name`

`tools/wcp/hide-wine-exports.py` renamed it to `xine_get_unix_file_name` in every packaged
and pushed DLL, so no shipped `kernel32` exported the real name. The rename's own rationale
was that finding this name "skips decrypt-map setup". The measured effect is stronger and
the opposite: **not finding it stops the protector installing anything at all.**

That also resolves the contradiction the doc recorded earlier — "the working reference is
Wine too, so it takes the same branch". It is Wine, and it exports the name, so it takes the
*found* branch; this port was the only stack that did not, because we removed the export.

## 2026-11-21 00:45 — the decrypt map's *input* is empty: the container yields nothing

With the handler finally in the chain, the obvious next question was "what does it see when
it declines?" The old `[dec-map]` dump could not answer it, and the reason is worth recording:
it hangs off `pWow64PrepareForException`, and this path never reaches it —

```
[ki-path] code=c000001d ... -> direct dispatch (patched=0 wow64=0000000000000000)
```

so `[dec-map]` had printed *nothing* since the rename was reverted. ml1308 adds
`arm64ec_probe_denuvo_at_veh()` (in `signal_arm64ec.c`, declared in `exception.c`) and calls it
from `call_vectored_handlers`, before and after the handler. Same read-only, bounded,
fault-guarded dump, now on the path that actually runs.

### Measured, twice per fault

```
[dec-map] pre  wine-flag ptr=0000007070BA0B40 value=01
[dec-map] obj:  obj=...0C30 cont=...0C60 head=...0C60 isnil=01   RIP not registered
[dec-map] root: obj=...0D10 cont=...0D40 head=...0D40 isnil=01   RIP not registered
[veh-chain] handler 00000001453CD858 -> 0 (CONTINUE_SEARCH: declined)
[dec-map] post wine-flag ptr=0000007070BA0B40 value=01
[dec-map] obj:  ... isnil=01   RIP not registered
[dec-map] root: ... isnil=01   RIP not registered
```

Three things this settles:

1. **`wine-flag` is now `01`, and it used to be `00`.** That is the same byte `f1` tests at
   `0x53cb4a4` to decide whether to call `0x1454f4dd4(0x53cd858)`, i.e. whether to install this
   very handler. So the flag is "this is Wine", it gates handler installation, and the export
   fix moved it. The two observations are one mechanism, not two.
2. **The handler declines and inserts nothing.** The decoded model of `0x53D9270` says the `EA`
   arm *falls through to `0x1453DA482`, inserts the RIP with value `-1`* on a miss. The map is
   still `isnil=01` after the call, so that insert did not happen. Either that arm was not the
   one taken, or the insert is conditional on state that is also empty. This is a measured
   contradiction with the earlier static reading and is the open question on this path — do not
   assume the `EA` arm ran.
3. **The maps are empty before the call as well**, so the fault is not "the handler refused a
   registered RIP". There is nothing to find.

### The reason the maps are empty: `f1` published nothing

The same probe reads the cells `f1` writes, which is the split the doc asked for two revisions
ago ("is the decrypted header empty, or does the header decode at all?"):

```
[dec-map] container KEY=0000000000000000 dir4+0=0000000000000000 +8=0000000000000000
          nonzero=0/64 init-exit=1 arena=00000070722E0000 refs=1
```

`KEY` is `lookup(obj, 2)`'s out-value stored at `+0xab88550`; `dir4` is the 0x200-byte
`lookup(obj, 4)` copy at `+0xab88150`. **Both are zero, and all 64 words of the dir-4 copy are
zero.** Meanwhile `init-exit=1`, a non-zero arena base and `refs=1` show `f1` *did* run and did
publish — so this is not "the initialiser never started". It is the state the causal chain
predicted in step 7: the decode at `0x1454f9ca4` returned false, `obj[+0x10]` is NULL, and all
five directory reads fail at `lookup`'s first test.

So the gate is now **inside the container read**, not in the exception machinery at all:

* the handler is registered (export fix), and
* the container produced no directories, so the handler has nothing to redirect to.

Two candidates remain and they need opposite work: the 11 MiB never reached the guest intact
(a file-mapping/read defect in our layer), or it arrived and the decoder's own verifier
(`0x14596fea0`) rejected it. `KEY == 0` cannot separate them because both end in the same NULL.

### The decoder's actual argument mapping, and why its key cell matters

Reading `0x1455103ac`'s call site (the parse that runs on the container) gives the decoder's
signature precisely, and corrects the earlier note that it "keys its state from `obj[+0x5d0]`":

```
0x5510456  rdi = rsi                       ; rsi = the marker struct
0x5510459  rdi -= [rsi + 0x10]             ; payload start  (m[+0x10] is a length-ish field)
0x5510469  r8  = [rsi + 0x10]              ; length
0x551046d  rcx = rbx + 0x20                ; arg1 = obj + 0x20
0x5510471  r9  = rbx + 0x18                ; arg4 = obj + 0x18   (out: directory table)
0x5510478  call 0x1454fb85c
0x551047d  mov [rbx + 0x10], rax           ; obj[+0x10] = the table, or NULL
```

and inside `0x1454fb85c(rbx = arg1)`:

```
0x54fb8b0  mov rdx, [rcx + 0x5b0]          ; rcx = obj + 0x20, so this is obj[+0x5d0]
0x54fb8be  call 0x1454f8630                ; state = keyed init( &state, obj[+0x5d0], 1, 0 )
```

`0x1454f8630` then does what makes this a lead rather than a footnote:

```
0x54f8657  test rdi, rdi
0x54f865a  je  0x1454f8739                 ; NULL -> keep 0x1454f8748's default state
0x54f8669  lea rcx, [rdi + 0x10]
0x54f866d  lea r8d, [rdx + 0x7b]           ; 0x80
```

i.e. `obj[+0x5d0]` is a **pointer to a struct whose `+0x10` holds a 0x80-byte key blob**, and a
NULL there silently selects a different cipher key rather than failing. Everything downstream —
the two keyed inits over the file's own 0x40 header halves (`0x1454fb640`, `0x1454fb708`) and the
0x20-byte-block transform (`0x1454f9ca4`) — is keyed from that choice, and the transform's
verifier (`0x14596fea0`) aborts on a mismatch, which `0x551047d` publishes as `obj[+0x10] = NULL`.

That is a single, quiet, machine-visible branch that produces *exactly* the measured state
(`KEY == 0` from `lookup(obj,2)`, `obj[+0x10]` NULL, all five reads false, handler with nothing
to find), so `obj[+0x5d0]` being NULL or wrong at decode time is now the leading candidate for
the phone-specific failure. Two facts bound it:

* `f1` zeroes the object it later passes here — `mov r8d, 0x610; lea rcx, [rbp+0x360]` covers
  `rbp+0x360 .. rbp+0x970`, and `obj + 0x5d0` is `rbp+0x930`, inside that range. So the cell
  starts NULL by construction, and something must fill it through a pointer.
* **No instruction in `f1`'s own body touches `+0x910` or `+0x930`** (2,059 instructions
  disassembled from `0x53cadac`, zero hits), so it is filled by a helper, not inline.

What is *not* established: which helper, and whether it is the one that differs on iOS. A scan
of `.text` for the displacement `0x5b0`/`0x5d0` finds 56 + 44 stores, almost all on unrelated
structs, so displacement-scanning cannot answer it — the writer has to be found from a call
graph or caught live. The cheap live catch, since the object lives on `f1`'s stack and is gone
by the `#UD`, is a probe at the *decode call*: `0x5510478`'s arguments are all in registers
already, so logging `[rcx+0x5b0]` there is one store, not a tree walk.

### Ordering, with nothing omitted

```
[guest-rwx] #1 0x70722e0000+0x1004000 prot=rwx — ... applying rw- instead   <- arena
[valloc]    base=0x70722e0000 ... req_hint=0x70722e2000
D E4 Add SMC interval: 70702E0000 - 70712E1000                              (no store)
00e4 [veh-add] enter #1 func=00000001453CD858                               <- handler
E E4 Invalid instruction in entry block: 14537099C                          <- fault
```

Arena, SMC interval with no write, registration, then the fault — the thread that allocated
the arena calls the protected island with nothing written into it in between.

### One message that reads backwards, recorded so it is not chased again

```
[guest-rwx] ml1283 0x140000000+0x639c000 DECLINED plain RW: view ... (size test: large)
```

"DECLINED plain RW" means the *downgrade to plain RW was declined* — `ios_guest_anon_rwx_is_host_data`
returned 0 because the view is a `SEC_IMAGE` view, so the request keeps `PROT_EXEC` and the
whole `.text` genuinely gets RWX. It is the protector arming its own image for decryption, at
load time (`0x140000000+0x639c000`, before the entry point), and it is **granted**. Reading that
line as "we refused the image write" is the exact mistake the wording invites.

## 2026-11-21 01:00 — platform defect: `MADEIRA_DEBUG_VERBOSE` in a game profile can never work

Found while trying to enable `trace+file` with no app rebuild. The two calls are in the wrong
order in one function:

```
WineProcessBridge.m:1694   verbose = getenv("MADEIRA_DEBUG_VERBOSE");   <- decision made here
WineProcessBridge.m:1715   setenv("WINEDEBUG", "err+all,err-virtual,...", 1);
WineProcessBridge.m:2156   setenv(k, v, 1);                             <- game config env: later
```

The game profile's `env.*` lines are applied *after* the WINEDEBUG decision, so
`env.MADEIRA_DEBUG_VERBOSE = 1` is in the environment by the time the session starts (the log
prints `[madeira-env] game MADEIRA_DEBUG_VERBOSE=1`) and has no effect. Verified: that run
produced zero `:trace:` lines.

`env.WINEDEBUG = err+all,trace+file` **does** work — it is applied late and nothing writes
`WINEDEBUG` afterwards (`madeira_env_is_locked` is opt-in and empty by default). Confirmed in
the log: `[madeira-env] game WINEDEBUG=err+all,trace+file`.

So the usable recipe today is `env.WINEDEBUG`, and the ordering should be fixed so the documented
knob is not a trap. Either move the WINEDEBUG block after the config-env block, or have it
respect an already-set WINEDEBUG.

### Negative result: the file-trace run did not reach the game

The launch stalled at explorer bootstrap (`[WineProc] Target exe: explorer.exe`) and never
started FH6, so the container-read question above is **unresolved, not answered**. The same
session then lost its log channel (`afc`/`mad-log` returned "socket closed unexpectedly") and the
device stopped answering file operations for several minutes. Not a result; recorded so it is
not mistaken for one.

Two follow-ups from the retry, both measured:

* `env.WINEDEBUG = err+all,trace+file` did reach the environment
  (`[madeira-env] game WINEDEBUG=err+all,trace+file`, and the launch really did slow down), but
  neither attempt got a game process. The second left the app on its own card —
  *"Madeira Dock exited before a game window appeared"* — with **no Play control on screen**, so
  it could not be retried without a relaunch. `err+all` is the likeliest cost: prefer
  `-all,trace+file` next time, which drops the err channels that dominate the volume rather
  than adding another channel on top of them.
* The screen channel kept working throughout while AFC did not
  (`iosdev see` answered, `app-put`/`app-get`/`app-ls` hung for 7+ minutes). That is the same
  split recorded on 2026-11-20, and it needs a reconnect, not another command.

The device was left with the trace profile in place because AFC was down for the restore;
the original is at `~/fh6-probe/fh6-game-profile.orig.cfg` (outside the repo, as usual for
machine-local material) and the probe variant next to it. **Restore it before the next run** —
`env.WINEDEBUG` on every launch makes the log enormous and, on this evidence, the session may
not survive to the game at all.

### Recorded for the next launch attempt: the detail page has no Play button

`iosdev see` on the FH6 detail page after the failed run:

```
  599,  887  [ 164x  24]  FORZA
  599,  921  [ 188x  39]  HORIZON 6
  603, 1384  [ 482x  58]  Forza Horizon 6
  603, 1512  [ 536x  46]  Madeira Dock stopped
  600, 1617  [1041x  42]  Madeira Dock exited before a game window appeared. Export
  601, 1665  [ 319x  37]  the diagnostic log.
```

So the tile tap *does* land on the detail page (the tile caption is `FORZA` / `HORIZON 6` on two
lines, which is why an OCR match for "forza" finds it), and "Play" only exists in the healthy
state. A retry loop that taps Play again on this card is tapping nothing — it has to relaunch.

## 2026-11-21 01:20 — two bundled DLLs are shipping unstripped

Found while checking the export-rename revert in the tree. `app/Madeira/arm64ec-windows/kernel32.dll`
and `app/Madeira/aarch64-windows/kernel32.dll` carry `.debug_abbrev`/`.debug_info`/`.debug_line`
and grew from 851,968 to 2,097,152 bytes (917,504 to 2,162,688) against their committed copies.
Nothing in the build strips: there is no `strip` invocation anywhere under `tools/build/`, so the
DLLs land in the IPA exactly as `make` leaves them.

It is not uniform, which is why it went unnoticed: `arm64ec-windows/ntdll.dll` and
`kernelbase.dll` have zero debug sections, `i386-windows/kernel32.dll` has six. So the bundle has
always carried some debug sections, and only the size jump is new. Worth ~2.3 MB of IPA and ships
build paths in `.debug_line`. Not changed tonight: stripping the two DLLs would replace the exact
binaries that were A/B-verified for the export name, and that is a packaging change to make
deliberately rather than as a side effect.


### Tooling added, because a run's evidence kept being lost

`tools/local/fh6-device-run.sh` launches once and archives a log snapshot every 3 s into
`.device-runs/<tag>/NNN.log` while the app is alive. This exists because `iosdev mad-log`
cannot fetch `Documents/madeira-log.txt` once the app exits — the 2026-11-20 run that finally
proved `[veh-add]` fires lost its full log for exactly that reason, and every run before it was
read by grepping a live file, which cannot be revisited. The launch sequence it encodes is the
verified one: OCR the Run row next to the bundle id (never a fixed `y`; it moved between
2106/2114/2173 across three runs tonight), then one uninterrupted tail of sleeps so the
approval-to-Play gap stays near 13 s.
A/B procedure, for anyone repeating it:

```
tools/wcp/push-wine-to-device.sh \
    wine/build-arm64ec/dlls/kernel32/arm64ec-windows/kernel32.dll --name <ver>
```

with the export table left as built. At the time of the experiment that meant a temporary
`MADEIRA_KEEP_WINE_EXPORTS=1`; that switch has since been **inverted**, because it turned out
to be the correct steady state: names are kept by default and
`MADEIRA_HIDE_WINE_EXPORTS=1` reproduces the old rename. The pushed bytes were read back off
the device and verified by sha256 and by counting the needles: `wine_get_unix_file_name` 3,
`xine_get_unix_file_name` 0.

### What is still wrong is unchanged, and is now a narrower question

The decryptor is reached and declines. Everything the earlier sessions established about
*why* it declines still stands and is untouched by this finding:

```
[x64-dr] ml1256 EXC #UD rip=000000014537099C dr0=0 dr7=0 valid=0
```

`dr7` is 0 because nothing ever arms `Dr0`-`Dr3` in this process (no `NtSetContextThread` in
the log), and the 2026-11-15 measurement already showed `dr7` is not the reason for the
decline: the body treats `#UD` by first looking for `UD2` at RIP (our bytes are `ea e9 …`, not
`0F 0B`), then consulting the decrypt map, and `[dec-map]` is what reports no entry. So the
next question is exactly the one the previous section left open — what builds the decrypt
map, and why is it empty here — with the difference that the handler is now present to ask.

Two details worth keeping for the next run:

- CrossOver's chains report a handler at `0x1453E3708`, which is **not** an instruction
  boundary on disk (it lands inside the 7-byte `lea r9,[rip+…]` at `0x53E3702`), so that
  address only exists in the decrypted/rebuilt image. Do not read it from the file and
  conclude the two platforms register different handlers; read it live.
- This run also reproduced the arena hunt (`[alloc-fail] #28416` at `0x70512c1000`) because
  the executable window was held at 128 MB. That is the known geometry lottery, not a
  regression, and it did not change the outcome: same fault address, same ciphertext.

### The rename is now opt-in, and the bundle farms were refreshed

- `hide-wine-exports.py` keeps names by default and prints one line saying so;
  `MADEIRA_HIDE_WINE_EXPORTS=1` restores the old rename for reproducing it.
- The three `app/Madeira/*-windows/kernel32.dll` farms were copied back from the build trees
  (they had been renamed in place by earlier packaging, and the rename is not reversible), and
  the `windows` runtime snapshot was retaken so `runtime-components.py verify all` passes.
- `tools/build/package-ipa.sh`'s comment claimed "leaving the Wine name makes the game skip
  decrypt VEH setup". It now states the measured result instead.
- Pinned by `tests/host/check-export-hider-optout.py`, which runs the tool in both modes
  (default keeps the names, the switch renames, unset/0/false/no/off all keep) and fails on
  the old source in 5 places.

The device also needs the approval-to-Play gap kept short for the pool: this run measured
`BRK suspension lasted 4.22s` and placed an 824 MB pair, while the previous attempt with the
same build took 40.40s between approving the JIT prompt and pressing Play and died with
`BAD POOL`. Nothing to do with the guest.

## 2026-11-21 02:00 — THE GATE WAS A PATH PREFIX: `\\.\GLOBALROOT` names no device in Wine

Every probe for two days ran *inside* the protector: the VEH, the maps, `obj[+0x5d0]`, the
decoder's key cell. All of it was downstream of a file open that never happened, three
functions earlier. This is the run that showed it.

### What the trace says

`env.WINEDEBUG = -all,trace+file` in the FH6 profile, one run, 18.5 MB, 36,216 `trace:file`
lines. The container and the image are opened like this, and nothing else is touched:

```
NtCreateFile ... name=L"\\??\\GLOBALROOT\\??\\C:\\Program Files (x86)\\Steam\\steamapps\\common\\ForzaHorizon6\\Fanatec.Devices.bin"
get_nt_and_unix_names ... -> ret c00000cb
NtCreateFile ... name=L"\\??\\GLOBALROOT\\??\\C:\\Program Files (x86)\\Steam\\steamapps\\common\\ForzaHorizon6\\forzahorizon6.exe"
get_nt_and_unix_names ... -> ret c00000cb
```

`0xc00000cb` is `STATUS_BAD_DEVICE_TYPE`. The guest asked for `\\.\GLOBALROOT\??\C:\...`;
`RtlDosPathNameToNtPathName_U_WithStatus` applied its generic local-device rule for `\\.\foo`
— prefix `\??\` and append everything after the `\\.\` — and produced a path whose *device* is
named `GLOBALROOT`. Nothing answers to that name, so the open fails.

Windows treats `\\.\GLOBALROOT` as the NT namespace root, so `\\.\GLOBALROOT\??\C:\...` is
simply `\??\C:\...`. Wine has no support for it at all: `GLOBALROOT` does not appear anywhere
in the tree before this change.

### Why it looked like a decryption bug

With both opens failing, `f1` published no directory table. That is exactly the measured state
that was being chased: `KEY=0000000000000000`, `isnil=01` on both maps, handler called and
declining, container cells all zero, `init-exit=1`. Every one of those readings is a truthful
description of the *consequence*. None of them was the cause.

The same two failures also explain why the exe's own integrity check could not have passed, and
why probing `obj[+0x5d0]` found nothing: the object was never populated because its input file
could not be opened.

### The fix

`wine/dlls/ntdll/path.c`, in both spellings, because they are the same defect:

- `RtlPathTypeLocalDevice` (`\\.\foo`): when the remainder is `GLOBALROOT\...`, skip the alias
  and use the remainder as the NT path instead of prefixing `\??\`.
- the `\\?\` early-return branch: `\\?\GLOBALROOT\Device\HarddiskVolumeShadowCopyN` is how
  Windows itself writes these, so the same alias strip applies there.

This is `dlls/ntdll`, a PE module, so it ships as a `.wcp` component
(`tools/wcp/push-wine-to-device.sh ... --name globalroot1`, versionCode 23, hash
`670dbeffd7a1d95d`) and needs no IPA build.

### Measured, before and after, same device and same profile otherwise

| | before (01:04 run) | after (01:47 run) |
|---|---|---|
| container KEY | `0000000000000000` | `fdfd7759bd295b75` |
| map `isnil` | `01` (both) | `00` (both) |
| whole run | `forzahorizon6.exe` crashed `0xC000001D` at `0x14537099C` after ~33 s | no crash, FEX still executing at 01:56:44 (9m48s after Play), no window |

So the container decrypts, the maps are populated, and the illegal-instruction crash is gone.
`dir4 nonzero` is still `0/64` in the probe.

### Correction, 02:10 — the maps were never empty; the probe could not see them

The claim "the maps are empty" was wrong, and it was wrong because of the probe, not the
guest. The walker descended to the leftmost node and then started its key listing from
wherever that descent stopped — which is the nil sentinel whenever the root has no left
child. So it printed nothing while the header still read `isnil=00`. Those two cannot both
describe one tree, and that contradiction sat in the log unremarked for two days.

With the listing fixed (keep the last non-nil node), the same fault reports:

```
obj   root key=00000001453D530A  smallest key=000000014042FD60   (16 keys listed)
root  root key=00000014329B030   smallest key=000000014042FD60   (16 keys listed)
```

Both maps hold real RIP-keyed entries. The guest was navigating them throughout; the probe
was reporting on an empty sentinel.

### And the fault is 13.7 KB past the last entry, not "everywhere below"

Adding the distance measurement made `not registered` actionable. Faulting RIP `0x1453D8887`:

| map | highest key | distance from fault |
|---|---|---|
| `obj` | `0x1453D52DC` | **13,739 bytes above** (the map's own region) |
| `root` | `0x1432073C0` | 35,460,292 bytes (a different region entirely) |

The handler entry `0x1453D9270` is only `0x9E9` above the fault, so the faulting instruction
is inside the protector's own handler region while no map entry covers it. That is a real,
narrow question — either `f1` should have registered an entry there and did not, or the entry
is consumed on first decrypt and this is a second pass. It is no longer "the map is empty".

### One behavioural note worth having

The #UD at `0x1453D8887` does not fire on every run: one run logged nothing for 2m46s while
the next fired 12s after the session log opened, same build, same component. The probe is
confirmed loaded in the silent run (device bundle `ntdll.dll` md5 matched the build, and
`[ntdll-src] prefix ntdll is machine 0xaa64, wanted 0x8664 -- bundle` is identical in both),
so this is game-side variance in how far it gets, not a stale component. Any comparison
between runs on this title has to allow for it.

### The next question, stated precisely

The run does not crash and does not show a window. What is not known:

- whether the registered keys are real, or the tree walk is reading the wrong node fields —
  `all keys below it` cannot distinguish "the protector registered only lower addresses" from
  "the probe compares the wrong field". The probe should print the first few keys it reads.
- whether the single `Invalid instruction in entry block: 1453D8884` was resumed by the guest's
  handler or re-translated successfully by FEX afterwards. Two handler entries were logged;
  the protector's handler declined on its own lookup both times.

### Operational finding that mattered more than it looks

The evidence for all of this was only obtainable after three separate transfer defects were
fixed, and each one had been silently costing runs:

- `devicectl copy --domain-type appDataContainer` wedges — no error, no timeout, seven minutes
  per call — while `devicectl list devices` still says connected and the screen channel keeps
  answering. `pymobiledevice3 apps push/pull` reaches the same container and keeps working.
- AFC refuses to open any file with `st_nlink > 1`. `startSessionLog()` hardlinks
  `madeira-log.txt` to `logs/<program>-<stamp>.txt`, so the live log and the rotated previous
  log are both unreadable for the entire life of a session: `logs/..._23-24-19.txt` had
  `nlink 1` and read fine, `logs/..._01-33-25.txt` had `nlink 2` and failed with identical
  bytes on disk. Unlinking the twin (verified by `st_birthtime`, not size — the file is being
  appended to between the two stats) makes it readable.
- a command backgrounded with `&` gets `/dev/null` for stdin when job control is off, so piping
  an AFC script into a timeout wrapper fed the shell nothing at all.

All three are handled in `tools/local/device-file.sh` (`get`/`put`/`logs`, every attempt
bounded, every push verified by read-back), which `push-wine-to-device.sh` and
`fh6-device-run.sh` now use instead of calling `iosdev app-get/app-put/mad-log` directly.

## 2026-11-21 02:30 — after GLOBALROOT the game still dies, and now the death is specific

The GLOBALROOT fix removed the illegal-instruction crash. The game now gets further and dies
differently, which is the point: the remaining failure names its own address.

### How it dies

```
D E8 Exception: Code: C0000005 Address: 70453D8887 AV EXEC of 70453D8887
[veh] calling handler 00000001453CD858 Rid=70453D8887
[veh] handler 00000001453CD858 returned 0        <- declined
wine: Unhandled page fault on execute access to 00000070453D8887
NtTerminateProcess(handle=-1, exit_code=0xc0000005)
```

The AV is an execute fault at `0x70453D8887`. Subtracting the RVA the earlier #UD was at
(`0x53D8884`, three bytes earlier) gives `0x7040000000`, which is tempting but **wrong**: the
container probe reports the arena at `0x70702E0000`, so the AV is not arena+RVA and the two
addresses are not the same byte through a simple offset. ### Answered by `VirtualQuery`, not by arithmetic

`arm64ec_probe_av_region` asks the kernel what owns the AV page instead of guessing:

```
[av-region] rip=0x70453D8887 base=0x70453D8000 size=0xC680000 prot=00000001 state=00002000
            type=00020000       -> MEM_RESERVE | MEM_PRIVATE, PAGE_NOACCESS
[av-region] image-side 0x1453D8887 base=0x1453D8000 prot=00000020 type=01000000
                                -> MEM_COMMIT | MEM_IMAGE, PAGE_EXECUTE_READ
```

So the guest jumped into a region that is **reserved and never committed**. The same RVA in the
image is executable. FEX's own tracker agrees and says so without prompting:
`[fault_rip] ... <== UNMAPPED AT ENTRY (wild pointer)`, and `[iOS-noexec] status=NOEXEC`.

The numbers deserve care, because a first reading of them overstated the conclusion.

`0x70453D8887` sits in the write view of the JIT pool, and exactly:

```
RW alias range       0x701DA58000 .. 0x7051A58000   ([atomic-alias] RW=0x701da58000,
                                                     pool size 0x34000000)
faulting region      0x70453D8000 .. 0x7051A58000   (VirtualQuery base + size)
region base - alias  0x27980000
pool size - that     0xC680000 == the reported size, to the byte
```

Both the end of the region and its length match the alias's remaining capacity. So the page is the
**uncommitted tail of the pool's write view**, past the pool's committed high-water mark — which is
why it reads RESERVED while the alias itself is mapped. That also means the earlier reading of this
as "the write-alias theory is falsified" was wrong: `state=MEM_RESERVE` is precisely what an
out-of-range write alias looks like, because the 832 MB alias is committed only up to `used`.

One thing still argues against identifying them outright: VirtualQuery reports
`allocbase == base == 0x70453D8000`, and a sub-region of the alias would report the alias base as
its allocation base. So either the alias is reserved in chunks and `0x27980000` is a chunk
boundary, or a reservation made by the guest was placed in the alias's not-yet-reserved tail and
the two abutting ranges merely share an end. `[av-map]` walks 32 MB either side of the fault and
prints each region's base, length, allocation base, state and protection, which separates those two
cases: chunked alias shows consecutive RESERVE regions with different allocation bases and no gap,
a guest island shows its neighbours and the hole it was placed in.

What actually matches: `0x70453D8887` and `0x1453D8887` have **identical low 32 bits**
(`0x453D8887`) and differ only in the upper half (`0x70` vs `0x01`). `0x7000000000..0x7400000000`
is Madeira's guest VA carve band (`CARVE_HI = 0x7000000000`). So some path took the correct image
address and replaced its high half with the guest band's. The register dump at the fault names the
vehicle: `x6 (tmp)=00000070453d8887` while `r10=0x14551019f` points at protector syscall shellcode
(`0f 05` in the byte dump) — a computed branch, not a corrupted return.

And there is a live suspect for *why* that page was unusable, logged one line earlier:

```
[guest-rwx] #2 0x706f2d0000+0x4000 prot=r-x — anonymous guest memory, EXEC is FEX bookkeeping; applying r-- instead
```

Madeira strips `PROT_EXEC` from guest anonymous memory (`build/ntdll-unix/virtual_ios.c`,
`ios_guest_anon_rwx_is_host_data`), on the reasoning that the emulator runs guest code from its own
pool so the host bit is bookkeeping. That reasoning holds only while the page is reached as *data*.
The guest here maps `r-x` and immediately hands control to `0x706f2d0020` inside it
(`[ec-bounce] requested pc=0x706f2d0020`), so the strip is applied to exactly the page that is about
to be executed. It is one `getenv` away from a test with no rebuild: `MADEIRA_GUEST_RWX_DATA=0`
restores the previous behaviour.

**Tested, and it does not change the fault.** With `MADEIRA_GUEST_RWX_DATA=0` pushed through the
FEX component profile, the run still reaches the same `AV EXEC` at `0x70453D8887` on the same
reserved page, and still logs one `applying r--`. The switch does not even reach the branch that
matters: `ios_guest_anon_rwx_is_host_data()` returns 1 from its *plain-window* test before it ever
consults `ios_guest_rwx_data_enabled()`, so the env can only disable the pool-backed path. Whatever
puts the guest at `0x70453D8887`, the exec strip is not the lever. Do not re-run this A/B; the
switch has been restored to default and the profile verified by read-back.

### The fault before the AV is a #UD, not a bad read

`WINEDEBUG=+virtual` in the wine component needs no build and pays for itself: the log grows from
3 MB to 28 MB and the fault counter shows the two faults in order, reproducibly (same addresses,
same counter values, two runs):

```
[fault_rip] cnt=151 rip=0x1453D8884 ... addr=0xD4400000 kr=1(INVALID_ADDRESS)
[exc-disp]  raise tid=00e4 code=c000001d ...        <- STATUS_ILLEGAL_INSTRUCTION
[veh-chain] #1 code=c000001d addr=00000001453D8884  handler=00000001453CD858
[fault_rip] cnt=153 rip=0x70453D8887 ... kr=1(INVALID_ADDRESS) <== UNMAPPED AT ENTRY
```

Two corrections to an earlier reading of this, both mine:

- The exception delivered at `cnt=151` is **`c000001d` (#UD)**, not an access violation. `0xD4400000`
  and `kr=1` on that `[fault_rip]` line are the *host* Mach fault's address and code; the guest is
  executing `0x1453D8884` and takes an illegal-instruction trap. So there is no "failed data read at
  0xD4400000" to chase — that address is an artifact of how the host fault was attributed.
- The #UD is **handled**: `[veh-chain]` shows the protector's own handler `0x1453CD858` receiving it,
  which is ordinary for a UD2-obfuscated protector (the handler's decoded UD2 path reads
  `ContextRecord->Rip` at `+0xf8`, checks for `0F 0B` and resumes at `+2`). Execution continues to
  `cnt=153`.

So the sequence is: protector takes a #UD at its own address, its handler resumes, and the next thing
it does is branch to `0x70453D8887`, where nothing is mapped. The band address is the failure; the
#UD before it is the protector working as designed.

What `0xD4400000` *is not*: an allocation the guest asked Wine for. Across **31,448**
`NtAllocateVirtualMemory` calls in a full run, **zero** specified an explicit base below 4 GB, and no
`NtMapViewOfSection` used a low base either. Nothing in Wine ever placed a mapping at `0xD4400000`.

Also ruled out: `ios_seed_syscall_stub_slots()` reporting "seeded 1 dispatcher slot(s)" is correct
behaviour, not a defect — it writes only slots that are still zero and counts distinct variables, and
the sweep finds one such variable in ntdll. Do not chase the count.

The band encoding is worth stating precisely, because it explains the shape: `0x70453D8887` and
`0x1453D8887` share all 32 low bits (`0x453D8887`). That is what `0x70 << 32 | low32(addr)` produces,
and `0x7000000000..0x7400000000` is the guest VA carve band (`CARVE_HI = 0x7000000000`). The most
consistent explanation of the whole sequence is that the protector branches to a **32-bit-truncated**
form of its own address (`0x453D8887`), Wine's low-address handling bands that to `0x70_453D8887`, and
nothing is mapped there — so the trap arrives with a RIP that has no entry in the protector's decrypt
maps (highest `obj` key `0x1453D52DC`, 13,739 bytes below), and its handler declines.

### FEX decommits the L1 lookup table and never recommits it

The strongest lead so far came from the reference implementation, not from the fault. The DroidDeck
package (`~/Projects/fh6-wine-fex`) ships this as `fex/0003-l1-recommit-on-grow.patch`:

> On Windows, `VirtualDontNeed(..., Recommit=false)` is `VirtualFree(MEM_DECOMMIT)` without a
> matching commit. The grow path then writes the new upper half from host C++ (`AddL1Entry`) and
> faults. Recommit the whole grown range so that write is valid. **This stops a hard hang when
> Forza Horizon 6 enters the world.**

Madeira's FEX had neither half of that fix, and it has two defects, not one:

- **The shrink never recommits.** `LookupCache.h` calls
  `VirtualDontNeed(FirstZeroL1Entry, (MAX_L1_ENTRIES - CurrentL1Entries) * sizeof(LookupCacheEntry), false)`
  and the grow branch then just doubles `CurrentL1Entries` over a range that is still
  `MEM_RESERVE`/`PAGE_NOACCESS`.
- **`VirtualDontNeed` ignores the region it just queried.** It calls `VirtualQuery`, then passes the
  caller's `Size` straight to `VirtualFree(MEM_DECOMMIT)`:
  `max(sizeof(LookupCacheEntry) * (MAX_L1_ENTRIES - CurrentL1Entries), …)` — a size computed from
  the *current* entry count, so after any earlier shrink the span runs past the end of the L1
  allocation into whatever is next. Windows fails such a call atomically; Wine is more forgiving.

Both are real fidelity defects and both are fixed here, but **neither is this fault**, and the
measurement says so:

- `[dontneed-clamp]` **never fired** in a full run with the clamp in place (0 hits). So the
  over-long-decommit sub-theory is unsupported: the shrink's size arithmetic always lands exactly on
  `MAX_L1_SIZE`, so it never runs past the allocation. The clamp stays as a guard, not as a fix.
- The AV page is **157 MB** (`[av-region] size=94680000..9680000` depending on run) while the L1
  table is capped at `MAX_L1_ENTRIES * sizeof(LookupCacheEntry)` = 2 MB. A 157 MB region cannot be
  the lookup table. The `MEM_RESERVE`/`PAGE_NOACCESS` resemblance was coincidence, not identity.

With the recommit in place the L1 table does reach the iOS ceiling —
`L1mask=0x1ffff0` (= `(131072 - 1) * 16`) appears in the log — and the fault is unchanged: same
`av-region`, same `70453D8887`, `KEY` still decrypts, maps still `isnil=00`. Recorded here so this
path is not walked again expecting a different result.

And the trigger condition is live on iOS: `FEX_IOS_HOST` caps `MAX_L1_ENTRIES` at 128K, and the fault
dump reports `L1mask=0x1fff0` (`(0x20000/2)-1`), i.e. **the table is at the iOS ceiling**. At the
ceiling the shrink branch fires, and the next grow writes into what the shrink decommitted. On
Windows the ceiling is 1M entries, so the same loop is far rarer — which fits a defect that shows up
on iOS and in-world on Android but not on a desktop.

Both are fixed here:
`FEX/FEXCore/include/FEXCore/Utils/AllocatorHooks.h` clamps the decommit to the queried
`RegionSize` and logs `[dontneed-clamp]` (a clamp firing is proof the hazard is live;
`MADEIRA_DONTNEED_NO_CLAMP=1` restores the old behaviour), and
`FEX/FEXCore/Source/Interface/Core/LookupCache.h` recommits and zeroes the doubled range with
`VirtualDontNeed(..., true)` on grow.

It ships as the FEX component, so this is a `.wcp` push with no app rebuild — which is the point.

### The reference package's environment list cannot be copied

The DroidDeck package documents 26 environment variables the game needs. Diffed against our FH6
profile: we set 17, and it sets 10 we lack. That looks like an obvious next experiment, and it is
almost entirely a dead end — checked against our FEX source, of those 10 **only `FEX_SILENTLOG`
exists**:

```
rwx: FEX_POOL_CLONE, FEX_DISKCACHEMAXFILESIZE, FEX_SKIP_SRA_FLUSH,
     FEX_FH6_FASTUD, FEX_FH6_STATS, FEX_FH6_UDINPROC   -> absent from our FEX entirely
```

They are options of the reference's own patched FEX (`fh6-dev`), not of upstream FEX, so setting
them here is a no-op that would read as a test and prove nothing. `PROTON_NO_FSYNC`, `WINEDEBUG` and
`TU_DEBUG` are real but are sync/logging knobs, and `FEX_POOL_CLONE` in particular — the one its
README credits with "holds back the recompile storm during load" — does not exist for us to set.

The reference's other three FEX patches are also not boot fixes: 0001 (per-block invalidation), 0002
(block-level SMC validation) and 0004 (JIT stability/latency) are frame-rate and world-loading work,
and its README says boot was verified on **stock** DroidDeck-Proton with only the `.wcp`. So the
ported-and-failed 0003 remains the only reference patch that addressed a load-time fault.

### Not an overcommit-range fault either

FEX has an overcommit tracker that auto-commits an access violation landing inside a reserved range
it marked (`OvercommitTracker::HandleAccessViolation`, `MarkOvercommitRange` from `LookupCache`). Our
log already settles this: `[iOS-xquery] MISS tracker=0x1775ca108 addr=0x70453d8887`. The tracker
explicitly has no interval covering the fault, so the fault never reached the auto-commit path and
this is not an overcommit range FEX is failing to commit.

Worth noting while reading that tracker: on Wine it commits the whole allocation up to the fault with
`PAGE_READWRITE`. Were an **execute** fault ever routed through it, the commit would leave the page
writable and still non-executable, so the retry would fault again. It is not what happened here, but
it is the shape of a latent trap.

### What the dir4 probe actually found

The offset pass settles the layout. Each cell is a 0x200 slot whose struct begins at `+0x150`:

```
ab88400 +150 = fdfd7759bd295b75   <- the KEY cell (image+0xab88550), confirmed
ab88000 +110 = 10000000000  +140 = 147174b56        <- dir4's slot: struct NOT at +0x150
ab88400 also holds the pointers that go with KEY (+158..+170, +190..+1a8)
ab8aa00/ab8b200 +130.. = "\\.\GLOBALROOT\??\C:\Program Files ..." in UTF-16
```

So the KEY copy lands exactly where the probe reads it, while dir4's slot holds two unrelated values
at `+0x110` and `+0x140` and nothing at `+0x150`. That is not a shifted struct — the slot is a
different shape. Two readings remain, and they need different fixes: either `lookup(obj,4)` copies
nothing (dir 4 absent from the container, so the empty slot is correct and *expected*), or it copies
to a cell this probe does not read.

The bonus finding is that `\\.\GLOBALROOT\??\C:\Program Files ...` is sitting in `.data` as a
UTF-16 string, which is the GLOBALROOT fix visible in live game memory rather than just in the log.

---|---|---|
| `obj` map entries | 16, root key `0x1453D530A` | "the map is empty" — it is not |
| `obj` highest key | `0x1453D52DC` | the fault is 13,739 bytes **above** it |
| `root` highest key | `0x1432073C0` | a different region entirely |
| container `KEY` | `fdfd7759bd295b75` | the cipher key resolved |
| container `dir4` | `+0 = 0`, `+8 = 0`, `nonzero = 0/64` | **the directory is still empty** |

So the container header now decrypts, and the RIP-keyed map holds entries — but the map's
coverage stops 13.7 KB short of the faulting instruction, and the container's fourth directory
is empty. The handler is being asked to resume an address that neither structure describes.

### What the handler actually checks

Decoding the two magic constants in the handler prologue — it obfuscates the exception code as
`((uint32)code ^ 0xf58ad36680ab1cf9) * 2` and compares against literals that invert to
`0x80000003` and `0x80000004`:

```
1453d92f6  movabs rax, 0xf58ad36680ab1cf9
1453d9303  add    rbx, rbx                     ; *2 drops bit 63
1453d9336  cmp    rbx, rax                     ; -> 0x80000004 STATUS_SINGLE_STEP
1453d933b  cmp    rbx, rdi                     ; -> 0x80000003 STATUS_BREAKPOINT
```

and one later, on the fall-through path, which then inspects the faulting instruction:

```
1453d9e0a  mov rax, [rcx + 0xf8]              ; ContextRecord->Rip (0xf8 in x64 CONTEXT)
1453d9e1a  mov edx, 0xb0f
1453d9e1f  cmp word ptr [rax], dx              ; first two bytes at Rip == 0F 0B (UD2)
1453d9e28  add rax, 2
1453d9e2c  mov [rcx + 0xf8], rax              ; resume two bytes later
```

So the handler has an explicit "this is a UD2, skip it and continue" path, plus paths keyed on
breakpoint/single-step. For an instruction it has no directory entry for, neither applies, and
it returns 0.

### The next question, narrowed again

`dir4` is the structure that should say which block an address belongs to, and it is all zeros
even though the container `KEY` is now real. Either `f1` decrypts directory 4 with a different
subkey than the header, or it writes it to a different cell than the one the probe reads
(`image+0xab88150`, copied from `obj[+0x910]`). That is now the single question, and the probe
prints the exact cell, so one run separates "wrong cell" from "not decrypted".

### The two exceptions arrive in different address spaces, and that matters

`call_vectored_handlers` passes `context->Rip` to the probe, so the probe reports exactly what
the guest sees. Comparing the two faults:

| fault | `context->Rip` | space | map keys |
|---|---|---|---|
| `STATUS_ILLEGAL_INSTRUCTION` | `0x1453D8887` | image | image VAs — comparable |
| `AV EXEC` | `0x70453D8887` | arena | image VAs — **not** comparable |

The delta is exactly `0x6f00000000`, so both describe the same instruction. But the #UD is
raised while FEX *decodes* at the image address (so it carries the image RIP), while the
execute fault is raised when FEX *jumps* into translated code (so it carries the translated
RIP).

That delta is **not** an arena offset, and the earlier "arena offset for this image" reading is
withdrawn. `0x6f00000000` is `(0x70 - 0x1) << 32` -- a pure high-dword change with the low
dword `0x453D8887` identical on both sides. No arena base can produce that: the probe measured
the arena at `0x70702E0000`, and `0x70702E0000 - 0x140000000 = 0x5F702E0000`, which is not a
multiple of `2^32` and so cannot yield a low dword that matches bit for bit. The arithmetic
only closes for a value whose *high half* was replaced.

That ordering says the #UD is the event to fix, not the AV: once the handler decrypted and
resumed at the image RIP, the fall-through into an unexecutable arena page would not happen.
The AV is the corpse of the declined #UD.

It also retires a tempting theory. The handler does contain arena→image rebasing — at
`0x1453D93A7` it subtracts `rdx` (the arena base) and adds `0x140000000` to four pointers at
`[rcx+0x48..0x60]` — but that path rewrites a fixed four-element array, not the exception RIP,
so "the handler forgot to rebase the fault address" is not the defect. The #UD already arrives
rebased.

So the single open question stays where it was: the map's coverage ends 13,739 bytes below the
faulting instruction, and the container's dir4 is empty. Whatever should have registered
`0x1453D8887` did not.

### Who owns the `0x70453D8000` reservation, and what the register dump says

Two open items are closed by the `l1fix1` run, and one of them reframes the fault.

**The 258 MB `MEM_RESERVE` region is ours, in the GUEST/RW-alias band.** `[av-region]` reports
`rip=0x70453D8887 base=0x70453D8000 size=0x1027C000 prot=0x1 state=0x2000 type=0x0`, i.e. a
258 MB reservation `0x70453D8000..0x7055654000` that is reserved and never committed at the
faulting page. It is not an orphan: `virtual_ios.c` classifies `0x7000000000..0x7400000000` as
the `B_GUEST` band, warns that "the RW alias (0x7000000000) sits numerically inside the guest
range", and `ios_usable_va_floor` is `0x7038000000`. The same reservation contains the x18
aliases the run actually patched through (`[x18-patch] ... rw=0x7047a50000`,
`rw=0x7047f9c000`). The reason this was never attributed is window geometry, not mystery: every
`[window]`/`ios_window_inventory` pass starts at `0x7048000000`, so the whole band below it --
`0x7038000000..0x7048000000`, where the fault lives -- was never in any census. Nothing here is
FEX: the overcommit tracker MISSed the address, no `[valloc]` base exists below `0x7048000000`,
and FEX's only reserve-only allocations are capped at the 2 MB L1 table.

**The register snapshot shows the pointer was half-written.** `ios_fault_operand_trace` records
`x6=0x00000070453d8887 x7=0x0000000000000001` at the fault. Read as one address, `x6` holds
`0x70453D8887`; the *correct* high dword of the intended address is `0x1`, and it is sitting in
`x7`. The low dword `0x453D8887` in `x6` is already correct. So the slot/register held a 64-bit
pointer whose low 32 bits were written correctly while its high 32 bits kept a stale value,
and only then was it dereferenced as an address. The stale `0x70` is not random: `0x70_00000000`
is the top of the very band the pointer was read back into, consistent with the slot having
previously held an address in the same band before being partially overwritten.

**What the protector did immediately before, in order:**

1. `NtProtectVirtualMemory [exec-req] addr=0x1453D8887 size=0x919 new_prot=0x40 -> 0x0`. The base
   is **unaligned** -- 7 bytes into page `0x1453D8000` -- which real Windows accepts by rounding
   down to the page and up in size. We returned success and registered the SMC interval
   `1453D8000 - 1453DA000`, which is the correct page-rounded answer, so this call is behaving.
2. `[veh-chain] handler 0x1453CD858 -> -1 (CONTINUE_EXECUTION: decrypted, resuming)`.
3. `[set-ctx] ... req pc=0x70722e0020 ... is_ec(frame.pc)=0 ec_cur=1`, then `[ec-bounce]`, then
   `[guest-rwx] #2 0x70722e0000+0x4000 prot=r-x -- applying r-- instead`.
4. `[iOS-noexec] BlockEntry=0x70453D8887` and the AV.

So the sequence is: trap at `0x1453D8887 - 3`, handler decrypts `0x919` bytes at
`0x1453D8887`, marks the two covering pages executable, returns CONTINUE_EXECUTION *for*
`0x1453D8887` -- and execution instead resumes at the half-written `0x70453D8887`. The resume
address never survives intact. That makes the ARM64EC exception-return/context-writeback path
the suspect, which is consistent with the overlay already noted in `exception.c`: at AMD64
`Rip`'s offset `0xf8` an `ARM64_NT_CONTEXT` holds `Lr`, so an AMD64/ARM64 context mix on the
bounce can publish a value built from the wrong slot.

**Next probe (one .wcp, no IPA).** `[fault_rip]`/`ios_fault_operand_trace` name the host `pc`
(`0x12b9b0574`) and the operands, but not the instruction that produced `x6`. Add to the trace:
the faulting host instruction word at `pc`, and the 32 bytes of guest memory at the address
`x6`/`x7` were loaded from when it is identifiable. If the load is a 64-bit `LDR`, the slot is
corrupt and the writer is the guest; if the load is a 32-bit `LDR Wt` sign/zero-extended into the
64-bit register, the truncation is in the code we translated, and the width is the bug.

### MEASURED: the VEH resumes in the arena, and the decrypted stub is what jumps

`ml1312` prints the context after the vectored handler returns, which settles in one line a
question the earlier notes had answered by inference:

```
[veh-chain] ml1312 handler 00000001453CD858 -> -1 (CONTINUE_EXECUTION: decrypted, resuming)
            Rip=000000706B2D0020 Rsp=000000706944EAC8
```

The handler does **not** resume at `0x1453D8887`. It returns `CONTINUE_EXECUTION` for
`Rip=0x706B2D0020` -- an address in the game's own arena, 0x20 into the page the protector had
just decrypted. The earlier note that "the handler decrypted and resumed at the image RIP" is
withdrawn; the image address never comes back.

The events then run in this order, all inside ~5 log lines:

1. `[set-ctx] req pc=0x706b2d0020 ... is_ec(frame.pc)=0 ec_cur=1` -- the resume point is judged
   **not** EC code, so it takes the EC->x64 bounce.
2. `[ec-bounce] ml944 requested pc=0x706b2d0020 ... handoff ctx=... pc=0x706b2d0020`. The
   bounce **preserves** the pc. It is not the corruptor.
3. `[guest-rwx] #2 0x706b2d0000+0x4000 prot=r-x -- anonymous guest memory, EXEC is FEX
   bookkeeping; applying r-- instead`.
4. `[iOS-noexec] BlockEntry=0x70453D8887` and the AV.

So the pc handed to the guest is correct, the page it names is the freshly decrypted page, and
the *first thing that page does* is transfer control to `0x70453D8887`. The decrypted stub is
executing, and what it executes leads into the reserved band. That is the signature of
**partially decrypted code**: the stub's bytes are not what the protector wrote.

The companion evidence points the same way and is already in the log on every run:

- The arena is first granted `prot=rwx` and we downgrade it: `[guest-rwx] #1
  0x706b2d0000+0x100c000 prot=rwx ... applying rw- instead`, with
  `Add SMC interval: 706B2D0000 - 706C2DC000`.
- The narrow exec grant is downgraded again (`r-x` -> `r--`) at the moment of resume.
- `Failed to mprotect last page of code buffer.` fires repeatedly in this session, i.e. the
  protection layer that SMC write-tracking depends on is already failing on these mappings.

A page that is write-tracked for SMC (16 MB+ interval), downgraded away from the protection the
guest asked for, and reported as failing `mprotect` is exactly where a decryptor's stores can be
lost or observed out of order. The next probe is to read the bytes: dump the first 64 bytes of
`0x706B2D0020` when the exec grant arrives and again at the jump. If that page does not begin
with a well-formed branch sequence, the decryption did not land and the fix is in the
`[guest-rwx]` downgrade / SMC write-protect interaction, not in the protector.

### MEASURED: the decryption lands, the stub's branch is not the cause, and the bounce is the last producer

The `vehrip2` run dumps the first 32 bytes at the resume address from inside the vectored-handler
return (`ml1313`), and the answer retires the "partially decrypted" reading above:

```
[veh-resume] ml1313 rip=00000070732E0020 e9c48b48 d20f885f 17df7971 7aede82c ...
```

`e9` is `JMP rel32` -- valid x86, correctly formed, with a plausible instruction following it.
The page the protector decrypted holds the code it meant to write. **Withdraw the
partially-decrypted hypothesis**: this is not a lost-store problem and the `[guest-rwx]`
downgrade, while still worth fixing on its own merits, is not what produces this fault.

Two further measurements sharpen it, and one of them rules out the obvious suspect:

- The stub's own branch cannot be the fault. Its `JMP rel32` target is position-dependent:
  `0x70732E0020 + 5 + 0xD2488BC4 = 0x7045768BE9` in this run, and the target moves with the
  arena base. The observed fault is `0x70453D8887` in *every* run, with arena bases
  `0x706B2D0000` and `0x70732E0000` and different loads elsewhere. An invariant cannot be
  produced by a position-dependent branch, and no fault was logged at the stub's actual target.
- The invariant that does hold: `0x70453D8887 = (0x70 << 32) | low32(0x1453D8887)`. The high
  dword `0x70` is not the image's (`0x1`) -- it is the high dword of *every* arena address in
  both runs (`0x706B2D0020`, `0x70732E0020`, and the reservation base all start `0x70`). So a
  32-bit store wrote the low half of the image address into a 64-bit slot whose upper half
  still held an arena pointer. This matches the operand trace in the other run
  (`x6=0x70453d8887 x7=0x1`): the correct high dword is a separate value, `0x1`.

That leaves exactly one producer between the correct `pc` and the wrong `Rip`: the EC->x64
bounce. `ml944` prints `requested pc` / `handoff pc` = `0x70732e0020`, but those are its
*inputs*; the guest RIP FEX actually faults on is `0x70453d8887`, and no instruction at the
stub executed. So the bounce is converting a correct pc into an incorrect Rip, and the printed
handoff line does not show the context it publishes.

**This is the unix half.** `[set-ctx]` and `[ec-bounce]` are both in
`build/ntdll-unix/signal_arm64_ios.c`, which is compiled into `libntdll_unix.a` and linked into
the app binary, so the next probe -- print the AMD64 context's `Rip` *after* the handoff, not
the input -- cannot ship as a `.wcp`. It needs an IPA. That is the gating item now, and it is
the same "make the unix half component-loadable" work already identified as the highest-value
structural task.

### MEASURED: Wine's conversion is clean -- the guest RIP is lost inside FEX

`ml1314` (`[ec-hop]`) prints both sides of the last conversion Wine performs before handing
control to FEX: the ARM `Pc` the VEH asked for, and the AMD64 `Rip` that
`context_arm_to_x64` wrote into `CPUArea->ContextAmd64`, which is what `pBeginSimulation`
consumes. The ecconv2 run:

```
[veh-chain] ml1312 handler 0x1453CD858 -> -1 (CONTINUE_EXECUTION) Rip=0x706F2D0020
[ec-hop]    ml1314 #1 armPc=0x706F2D0020 -> x64Rip=0x706F2D0020 (identical=1)
[guest-rwx] #2 0x706f2d0000+0x4000 ... applying r-- instead
[iOS-xquery] MISS tracker=0x177aa2108 addr=0x70453d8887
NoExec instruction in entry block: 70453D8887
[fault_rip] cnt=153 rip=0x70453d8887
```

So the context FEX receives is **correct**, the conversion is identity, and FEX is being asked to
execute a *different* address four log lines later. Every hop that belongs to Wine is now
measured clean: the VEH's return context, `NtSetContextThread`, the frame, the bounce's
`handoff` pc, and `context_arm_to_x64`. **The loss is downstream of `pBeginSimulation`, in FEX.**

The earlier reading that the EC bounce corrupts the Rip is withdrawn -- it was the last
unmeasured hop, not a measured culprit, and it passes.

**And the wrong value is now explainable arithmetically.** In every run the fault is
`0x70453D8887`, whose low dword is exactly that of the image VA the `#UD` carried
(`0x1453D8887 & 0xFFFFFFFF = 0x453D8887`), and whose band is the guest base:

```
0x7000000000 + 0x453D8887 = 0x70453D8887
```

So the address is a guest-base add over a **32-bit-truncated RIP**, and the RIP being truncated
is the *pre-VEH image* address, not the arena address the handler resumed at. That names two
candidate defects inside FEX, and one probe separates them: either the ARM64EC entry publishes
the stale pre-VEH RIP into the guest frame instead of the context it was handed, or the
`GetGuestBase() + RIP` site truncates to 32 bits. FEX ships as a `.wcp`, so this stays in the
fast loop.

### MEASURED: the RIP changes between `pBeginSimulation` and the block compiler

`ml1315` prints the RIP FEX is actually asked to compile, next to the RIP the guest frame holds.
Paired with `ml1314` in the same run, the hand-off is now bracketed:

| hop | value |
|---|---|
| VEH return (`ml1312`) | `0x70722E0020` |
| `context_arm_to_x64` (`ml1314`) | `0x70722E0020` (identity) |
| block compiler (`Frontend`, `OpAddress`) | `0x70453D8887` |

`NoExec instruction in entry block: {:X}` is printed from
`Decoder::DecodeInstructionsAtEntry` with `OpAddress`, i.e. the block entry the compiler was
given, and `GenerateIR` passes it the caller's `GuestRIP`. So the RIP is correct as FEX is
entered and wrong by the time a block is compiled at it. **The change happens inside FEX's
ARM64EC entry/dispatcher, after `pBeginSimulation` and before the frontend.**

**Correction to the arithmetic reading above.** The identity
`0x7000000000 + 0x453D8887 = 0x70453D8887` still holds numerically, but it is *not* produced by
`GetGuestBase()` on this host: the probe printed `guestbase=0x0`. Treat the guest-base add as a
disfavoured hypothesis, not an explanation. What survives is the narrower fact that the value is
built from the low dword of the **pre-VEH image** address, so whatever substitutes it is working
from the exception's original address rather than from the context the VEH returned.

The probe also shows FEX does compile ordinary arena code with matching frame RIPs
(`GuestRIP=0x7068c300e0 frame.rip=0x7068c300e0 same=true`), so arena entries are not
inherently mis-handled -- this is specific to the post-`#UD` resume.

Probe-iteration note: the first two versions capped on occurrences and then on distinct values,
and both burned their budget on `0x71e..` JIT-pool images before the fault. The band that
matters is `0x7040000000..0x7080000000` (arena resume and banded fault); filtering to it is what
makes the probe reach the event.

### A measurement trap, and two new leads from the summaries

Six consecutive launches between 06:40 and 07:11 archived **no** log while the app's own
`madeira-summary.txt` reported the crash in every one of them. The cause was not the probe and
not the build: each launch renames `madeira-log.txt` to `madeira-log.prev.txt` and truncates the
original, so after a crash the run lives in `.prev` and the polled path is 0 bytes. The loop
treated that as "app gone" and kept waiting. `tools/local/fh6-device-run.sh` now reads `.prev`
once when the current file goes empty (`e2ce8bd`).

Consequences for the record: the "the dock exited / no game window" screen and the empty archive
were **retrieval blindness, not a regression from the FEX probe**. An A/B with `ml1316` fully
removed reproduced it identically, which exonerates the probe. `allow-jit: false` is also a red
herring -- it prints identically in runs that reach the game (StikDebug supplies JIT at runtime).

`madeira-summary.txt` is readable even when the full log is not, and it reports two things worth
following:

- `forzahorizon6.exe crashed: page fault on execute access to 00000070453d8887` -- the same fault,
  so every run in that window did reproduce the target event.
- `JIT pool: 832 MB, peak use 789 MB of 832 MB` -- 95% of the pool, and
  `Unhandled non-JIT atomic` from `Arm64.cpp:HandleUnalignedAccess`.

The pool-pressure figure is the most promising new lead, because it connects two facts that were
being tracked separately: `0x70453D8887` sits in the band `virtual_ios.c` calls the guest/RW-alias
band, and the address is plausible-but-wrong rather than random. A JIT pool at 95% can make a
host-PC -> guest-RIP lookup resolve to a stale or neighbouring block, which is exactly the shape
of "correct context in, plausible wrong RIP out". `[iOS-xquery] MISS tracker=0x... addr=0x70453d8887`
is the same subsystem refusing to translate it.

Next probe should print the pool's free/committed state at the moment of the `#UD` and at the
fault, rather than guessing at the band arithmetic.

### RETRACTED within the hour: `0x70453D8887` is NOT the RW alias of a host JIT pointer

Proposed, then falsified. The proposal is recorded in full because it is the most
plausible-looking dead end in this investigation and it *closes numerically*:

```
JIT pool:  RX=0x14c000000  RW=0x7018370000  size=832MB (0x34000000)
WriteOffset = RW - RX = 0x6ecc370000        ([DUAL_MAP_SANITY])

fault               = 0x70453D8887
fault - WriteOffset = 0x179068887   <-- from this run, inside [0x14c000000, 0x180000000)
fault               = 0x7018370000 + 0x2D068887  <-- inside [0x7018370000, 0x704c370000)
```

So: a guest RIP equal to the *writable* view of executable JIT code, which is never executable
by design. It explains the fault kind, it uses a real shipped constant, and it even matches the
pool high-water mark. **It is still wrong, and the falsifier is invariance.**

`0x70453d8887` is the only value ever observed (75 occurrences across every archived log). The
pool base, by contrast, moves every launch:

```
run        RW base        pool offset of the fault   fault - WriteOffset
avmap1     0x701aa58000   0x2a980887                 0x1756d0887
avregion1  0x701da58000   0x27980887                 0x173788887
datafault1 0x7017658000   0x2dd80887                 0x178dd0887
decmap     0x701ea54000   0x26984887                 0x172628887
ferip3b    0x7018370000   0x2d068887                 0x179068887
```

A genuine dual-map alias of a fixed host block would **move with the base** and keep a **fixed
pool offset**. The observation is the exact opposite: the address is invariant and the pool
offset drifts with the base. And "the fault lies inside the RW pool" is a tautology -- an 832 MB
pool starting anywhere in `0x7017..0x7022` necessarily spans the constant `0x7045..`, and
`fault - WriteOffset` landing in the RX pool is the same statement restated, since
`WriteOffset = RW - RX` by construction. One measurement can never distinguish those, which is
why the invariance test, not the arithmetic, is the real evidence.

**Consequence, and it is a useful constraint:** the fault address is independent of the JIT pool
in every parameter -- base, size, alias placement, and write offset. Whatever produces it does
not consult the pool at all. That is consistent with the value being built from *session
constants* (the image base and a fixed high dword), which is what the earlier
`(0x70 << 32) | low32(image VA)` reading describes, and it argues against any pool-translation
or pool-pressure mechanism. Pool saturation at 95% is therefore not supported as the cause by
this evidence, even though it remains a real condition worth its own test.

**Two decompositions of the constant are arithmetic coincidences, not mechanisms.**
`0x7000000000 + 0x453D8887` (alias *hint* plus low dword of the image VA) and
`0x1453D8887 + 0x6F00000000` both give the right integer only because the pool happens to sit
just above the fixed `0x7000000000` hint. Neither is explanatory on its own; both survive only
as descriptions of the same unknown.

**Separate, still-valid finding about the probes** (kept, because it is true independent of the
above): `[rip-leak]` and `[rip-tomb]` exist to catch precisely "guest RIP inside a JIT-POOL
mapping", but both test only `rx <= rip < rx + size`. An RW-aliased RIP is therefore invisible
to them by construction -- `rip-leak=0`, `rip-tomb=0` in every archived log. `[atomic-alias]`
appears only as its LIVE banner, so the `WriteOffset` helper is armed but its translations were
never logged. A widened RW-pool test now exists in `build/ntdll-unix/signal_arm64_ios.c`
(`[rip-rwalias]` ml1317); it is expected to stay silent for *this* bug, and will only fire if a
future RIP actually tracks the base.


### NARROWED: `State.rip` is correct; the corruption is in the RIP handed to compilation

Probe `ml1315` (pre-existing) and `ml1318` (new) split the handoff at its two seams, and the
answer is unambiguous. Run `ecdin1`, one launch:

```
[veh-chain] ml1312 handler ... -> CONTINUE_EXECUTION: decrypted, resuming  Rip=0x70692D0020
[veh-resume] ml1313 rip=0x70692D0020 e9c48b48 dc10885f ...        <- decrypted code present
[set-ctx] ml946 req pc=0x70692d0020 ... frame pc=0x70692d0020
[ec-bounce] ml944 handoff ctx pc=0x70692d0020 sp=0x706668eac8
[ec-hop] ml1314 armPc=0x70692D0020 -> x64Rip=0x70692D0020 (identical=1)
[ec-sync] ml1318 ctx.Rip=0x70712e0020 has_CONTROL=true state.rip_before=...
[ec-sync] ml1318 AFTER load: ctx.Rip=0x70712e0020 -> state.rip=0x70712e0020 match=true
[fe-rip] ml1315 GuestRIP=0x70692d0020 frame.rip=0x70692d0020 same=true   <- FIRST compile, correct
[guest-rwx] #2 0x70692d0000+0x4000 prot=r-x -- applying r-- instead
[fe-rip] ml1315 GuestRIP=0x70453d8887 frame.rip=0x70692d0020 same=false  <- SECOND compile
NoExec instruction in entry block: 70453D8887
```

So, precisely:

- Wine's VEH, the ARM64 context conversion, `BeginSimulation` and `LoadStateFromECContext` are
  **all correct**, end to end. `ContextFlags=0x10000b` includes `CONTEXT_CONTROL`, and the
  `CONTEXT_CONTROL` guard in `LoadStateFromECContext` is satisfied -- `state.rip` really is
  written with the arena address (`match=true`).
- The FIRST block compiled after the handoff is the arena, at the right address.
- The SECOND compile is handed `0x70453d8887` **while `State.rip` still holds the arena**. That
  is the whole bug in one line: the RIP *argument* to `CompileBlock` diverges from the emulated
  state. Nothing upstream of `CompileBlock` needs to be fixed.

**This retires a long-standing model.** The previous working hypothesis was that `State.rip` (or
`CurrentFrame->State.rip`) was being clobbered between `pBeginSimulation` and the frontend
decode. It is not. `frame.rip` is correct at the moment of the bad compile. Any future session
should start at `CompileBlock`'s RIP argument and the emitted dispatcher site that supplies it
(x2 in the `NoBlock` path), not at the context handoff.

**Why `0x70453d8887` specifically.** It is the invariant band form of a real page: the image
mapping `0x1453d8887` is a committed `PAGE_EXECUTE_READ` `MEM_IMAGE` (`[av-region] image-side
00000001453D8887 base=00000001453D8000 size=0000000000FC4000 prot=00000020 type=01000000`), and
`0x70453d8887 == 0x7000000000 + (0x1453d8887 & 0xffffffff)`. Wine answers a query for it with
"unmapped", consistent with the documented fact that Wine has no view of pool/band addresses
(`MEM_RESERVE/PAGE_NOACCESS`, `AllocationBase=0`). So the bad RIP is a truncated session-constant
VA, which is why it is invariant while every pool base moves.

**Not the arena branch either.** The decrypted first instruction is a `JMP rel32` and it is
re-randomised per launch (`e9 c4 8b 48 d2` -> target `0x7045768be9`; `e9 c4 8b 48 dc` -> target
`0x7045758be9`). Neither target is `0x70453d8887`, so the bad RIP does not come from the code the
VEH just decrypted. It arrives from a dispatcher compile request.

**Next probe (already built):** `ml1319` logs, only when `GuestRIP != Frame->State.rip`,
`GuestRIP`, `frame.rip`, the host return address of `CompileBlock` and that address's offset into
the RX pool. Two distinct call sites are already visible in the unfiltered variant
(`host_ret=0x12d9b8354`, not in the pool -- the PE's own EC entry code in `Module.S` -- and
`host_ret=0x1794a9d34`, in the pool at offset `0x2d4a9d34` -- the emitted dispatcher), so the
return address alone discriminates "EC entry path" from "normal NoBlock dispatch".

### 2026-11-21 — the reference FEX series is ported, and the real blocker is a lost 5-byte code write

Ported from `~/Projects/fh6-wine-fex` (FEX `72bc512fe`, marker `bdfa2d03e`), verified running on
device by the new `[port]` line:

- `0001` remainder: `L1PointerMask = CurrentL1Entries - 1` where L1 grows. `InvalidateCache` masks
  by `L1PointerMask` while `InvalidateUntrackedRange` sweeps `[0, CurrentL1Entries)`; if growth moved
  only one, a block could survive an invalidation or an out-of-mask slot could be swept. The rest of
  0001 (per-block invalidation, `InvalidateUntrackedRange`, `EraseEntriesInRange`) was already
  in-tree.
- `0002` half: `DecodedBlockInformation::ContainsWritableCode`, set in `CheckRangeExecutable` and
  cleared per decode, so only blocks that were writable while decoded need validation. 0002's
  chunked-CRC half is **not** ported: it needs the `ValidateCode` IR op widened to carry a CRC
  instead of 16 raw bytes, which lives in 0004.
- `0004` slice: the live-VMA fallback in the arm64ec `QueryExecutableRange`. It rescues a handler
  trampoline that missed `XIntervals`, but returns `{}` for `MEM_RESERVE`/`NOACCESS`, so it does not
  cover the FH6 fault and is not claimed to.

**`0004` was not applied wholesale, on purpose.** It is 1576 lines over 21 files that rebuild
`CodeBuffer` as a `shared_ptr` chain with a per-chain shared `LookupCache` and a lockless
signal-safe registry. This fork already solves the same problem differently — `Latest` is already a
`fextl::shared_ptr`, `IosCodeBufferGeneration()` counts generations, `prev_use_count` measures
pinning, and the pool-tail sweep defers teardown (`ml460`). Grafting the reference's chain onto that
is a JIT rewrite against a diverged tree, not a patch application, and 30 of its ~50 hunks reject.
Its optional flags (`FEX_FH6_FASTUD`, `SPINSAMPLE`, `POOL_CLONE`, `FH6Stats`) are explicitly
experiments and remain unported.

**Result: unchanged boot boundary, and a much better one.** The phantom `0x70453d8887` is gone from
every recent run (0 hits in three consecutive logs). The run now stops at a real, single, repeatable
site:

```
[entry-invalid] op=14537099C entry=14537099C decoded=1 bytes=ea e9 6b e6 14 48 89 7c 24 10 55 48 8b ec 48 83
[ud-decrypt] EC handler declined at 000000014537099C: BYTES UNCHANGED -- the protection never decrypted this function
[store-noalias] #1 addr=0xd4400000 insn=0xd4400000 pc=0x1345b44e8 | region 0x104698000+0xc000 prot=5 max=5
```

Read those together. Bytes 5..15 (`48 89 7c 24 10 55 48 8b ec 48 83`) are valid x64; only the first
five are wrong. Five bytes is exactly a `JMP rel32` patch slot, and earlier runs recorded that slot
decrypted to `e9 <rel32>` with a per-launch-randomised target. So the protection *does* patch this
site, and the patch is being **dropped**: the store faults on a page that is `prot=5` (read+exec,
no write) and the signal handler finds no RW alias for it (`ios_jit_anon_alias_lookup` misses,
`ios_watch_covers` misses), so it reports `store-noalias` and declines. `ml1201` already solves this
for the single watched page by `mprotect`ing that page writable around the store; there is no such
path for an arbitrary guest code page.

That is the next fix and it is in the **native** half (`build/ntdll-unix/signal_arm64_ios.c`), so it
needs an IPA, not a `.wcp`.

**Also fixed today, because it invalidated a run:** `tools/wcp/push-fex-to-device.sh` verified the
component by read-back, but the session loads a *bundle* copy, so an ml1321 push ran as ml1303.
Worse, `[build-id]` could not tell us: ninja reuses `Module.cpp`'s object, so `__DATE__` freezes at
the last time that file changed and read `04:20:19` in an `08:42` build, while `MADEIRA_REV` is
hand-maintained. The `[port]` line now names the ported series from the same code path, so absence
of `[port]` means the ported build is not the one running.

Separately measured: 506 `STATUS_CONFLICTING_ADDRESSES` (`0xc0000018`) before the fault, and 24
`[fixed-map] refuse` in `0x704c2b0000..0x70632d0000` at 16MB strides. These are fixed-base map
attempts colliding with the JIT pool band, and the allocator's 1GB-stride scan never finds a slot.
They are not yet shown to cause the fault (a fallback mapping does succeed and the VEH registers
immediately before it), but the band is clearly contended and is the reason the same guest VA lands
at different host addresses between runs.

**`wine/arm64ec-frame-regs.patch` is now on device, and changes nothing yet.** The IPA deploy
(`dev-install-ipa.sh --from-app`, build 48) succeeded and the reinstalled app did **not** revert the
FEX bundle copy (verified: bundle `xtajit64.dll` sha256 `1069ee1c…` == the local ml1322 build). The
patch is genuinely compiled in — `signal_arm64_ios.c` builds to `signal_arm64.o`, and that object
carries 5 relocations to `ios_is_arm64ec_cur` against 2 at baseline, which is the three guards this
patch adds. A run with both halves live (`.device-runs/fh6frameregs/004.log`) reproduces the
identical fault, byte for byte:

```
[port] fh6-fex 0001 L1-mask-sync + 0002 ContainsWritableCode + 0004 trampoline-VMA-fallback rev=ml1322
[entry-invalid] bytes=ea e9 6b e6 14 48 89 7c 24 10 55 48 8b ec 48 83
[store-noalias] #1 addr=0xd4400000 insn=0xd4400000 NO pool/anon alias
```

Same five wrong bytes, same `[store-noalias]`, zero occurrences of the phantom `0x70453d8887`. So the
frame-regs patch is not a regression and not the missing piece: the reference package needed it for a
mid-session disappearance, which is a later failure than the one we are stuck behind.

Worth noting for the next run: `alloc-fail`/`STATUS_CONFLICTING_ADDRESSES` fell from 507 in
`port0003` to 4 here, with the guest VA landing at `0x70730E099C` instead of `0x14537099C`. The fault
moved with it, which is more evidence the address is not the variable — the dropped store is.

### 2026-11-21 — the protector's VEH DOES handle #UD; it requires a UD2 marker that was never installed

Static analysis of `Reference/forzahorizon6.exe` (the Oct-23 build the phone runs — confirmed: its
on-disk bytes at RVA `0x537099C` are byte-identical to the `[entry-invalid] bytes=` the device log
printed). Two of the objective's "established facts" are superseded by this and should not be
re-used:

- **"The binary cannot register a VEH by any name."** False. `[veh-add] func=00000001453CD858
  order=first` fires and `[veh-chain]` delivers to it. Whatever produced the string-based conclusion
  was looking at imports; the registration happens through the runtime's own thunk.
- **"The decryption step never runs / the decryptor declined the #UD is not a coherent model."**
  False. The handler has an explicit `0xC000001D` branch. It *is* called and it *does* decline.

**Handler shape.** `0x1453CD858` is a thunk (`jmp 0x1453D9270`); the body is at
`0x1453D9270`. It obfuscates the code as `hash = (ExceptionCode ^ 0xF58AD36680AB1CF9) * 2` and
compares against constants. Decoding every such constant in the function yields exactly four
recognized codes:

| ExceptionCode | meaning | first compare |
|---|---|---|
| `0x80000003` | BREAKPOINT | `0x53D9326` |
| `0x80000004` | SINGLE_STEP | `0x53D931C` |
| `0xC0000096` | PRIVILEGED_INSTRUCTION | `0x53D9CF9` |
| `0xC000001D` | **ILLEGAL_INSTRUCTION** | `0x53D9DF3` |

So `#UD` is a first-class case, not an accident.

**The #UD branch, and why it declines.** Immediately after matching `0xC000001D`:

```
1453d9e06  mov rcx, [r14+8]        ; ExceptionInfo->ContextRecord
1453d9e0a  mov rax, [rcx+0xf8]     ; CONTEXT.Rip
1453d9e1a  mov edx, 0xb0f
1453d9e1f  cmp word ptr [rax], dx  ; is the faulting instruction 0F 0B (UD2) ?
1453d9e22  jne 0x1453d9eab         ; no -> fallback
      ...
1453d9e28  add rax, 2              ; yes -> Context->Rip = Rip + 2  (skip the marker)
1453d9e2c  mov [rcx+0xf8], rax
```

The site requires the faulting word to be literally `0F 0B`. **It is not:** the device reports
`bytes=ea e9 6b e6 14 48 89 7c 24 10 55 48 8b ec 48 83`, and **those bytes are identical to the
file on disk** at that RVA. So the page was never touched — a UD2 marker was never written there.

That "never touched" is the load-bearing measurement, and it is direct: on-disk
`0x536ff9c..0x536ffab` == in-memory bytes at fault time, and the skip-a-marker of `Rip += 2` shows
the protector's own design is "write a 2-byte marker, then decrypt and run what follows it".

**And the code underneath the marker looks decrypted already.** Offset 5 of the fault window is
`48 89 7c 24 10` — a textbook `mov [rsp+0x10], rdi` — followed by `55` `48 8b ec` `48 83` (push rbp;
mov rbp,rsp; sub rsp,imm). So the real prologue lives at `Rip+5`, and the first five bytes are a
patched 5-byte slot. That matches the earlier note that this slot holds `E9 <rel32>` in other runs
with a per-launch-randomised target. `0xEA` is not a valid long-mode opcode, so the first byte
ciphertext-or-not raises #UD either way — but a *deliberate* marker would be `0F 0B`.

**The fallback is also gated.** For a non-UD2 first byte (`0x53D9EAB`) the handler first loads a
registry pointer from `.data` VA `0x14AB885B8`; if it is NULL the code branches straight to
`0x53DAD18`, which is the decline/return path. Only one instruction in all of `.text` touches that
global — the read itself — so nothing in code initialises it; it comes from `.data` and is only
populated once the protector's init has run.

**Conclusion (the theory this now supports).** The protector installs `0F 0B` markers into read-only
`.text` pages and decrypts behind them. On iOS those stores target a page with no writable alias.
If such a store is dropped, the marker never appears, memory stays byte-identical to disk — exactly
what we measure — and the later #UD from `0xEA` cannot be recognised, so the handler declines. This
supersedes the earlier "the decryptor declined" framing with a concrete mechanical cause, and it is
consistent with `[store-noalias]` existing as a mechanism at all.

**Not yet proven, and must not be reported as proven:** that the marker store is what was dropped at
this address. The decisive test is to log every faulting store whose destination lies in the image's
`.text` range, and to sample `0x537099C` for `0F 0B` over the session. If no store ever targets it,
the marker install is not happening at all and the cause is upstream of the write path.

**The "phantom `0x70453d8887`" and the current blocker are the same bug.** Tabulating every
`[entry-invalid]` in the archive gives exactly two distinct sites (46 logs):

| count | site | bytes |
|---|---|---|
| 31 | `0x1453D8884` (RVA `0x53D8884`) | `16 20 bf 0c 9b d6 42 31 9b b6 cd 84 ce bf 9c d9` |
| 11 | `0x14537099C` (RVA `0x537099C`) | `ea e9 6b e6 14 48 89 7c 24 10 55 48 8b ec 48 83` |
| 2 + 2 | the same two, band-remapped (`0x707636099C`, `0x70730E099C`) | identical |

`0x53D8884 + 3 = 0x53D8887`, and `0x70453D8887 == 0x7000000000 + (0x1453D8887 & 0xffffffff)`. So the
invariant RIP that survived 75 observations and drove the pool/alias investigation was never a
phantom at all: it was this same site, faulting three bytes in, viewed through the band remap. The
two sites also explain why the RIP looked "session-constant" — it is a fixed RVA, not a pool address.

**Both sites are byte-identical to the file on disk at fault time** (verified directly above for both,
not just inferred from one). Nothing wrote to either page. And RVA `0x53D8884` sits inside the
protector's own code, next to the VEH at `0x53D9270` — ciphertext where its own runtime lives.

That leaves two sub-hypotheses, and they are cleanly separable:

- **(A) The decrypt pass ran and its writes were dropped.** Then a store to those `.text` pages must
  exist. `[store-noalias]` is the probe that would show it, and it has fired exactly once in the
  whole archive — at `0xd4400000`, not at `.text`. That is currently evidence *against* (A).
- **(B) The code is decrypted into a separate arena and something jumps to the raw `.text` address
  instead of the arena copy.** Then no store to `.text` should exist — consistent with `[store-noalias]`
  staying silent — and the fault is a wrong computed target, which is also what the earlier
  "5-byte JMP slot with a per-launch-randomised target" observation looked like.

**The decisive test for (A) vs (B) is one probe, and it does not need the game to boot:** log every
faulting store in the session whose destination lies in the image's `.text` range
(`base+0x1000 .. base+size`), with the store's source PC. If any exist, (A) holds and the fix is to
land writes into read-only code pages. If none exist, (B) holds and the next step is to find who
computes the raw `.text` target. Either answer is one device cycle, and it replaces the guessing that
has been running for days. This probe is in the native half (`signal_arm64_ios.c`), so it needs the
IPA route — which is exactly why objective item 3 (component-overridable ntdll) is on the critical
path rather than a side quest.

## 2026-11-21 — the two fault sites are declared function starts, and nothing calls them directly

Three static results from the local reference image (`Reference/forzahorizon6.exe`, the
2026-10-23 build the device runs), all read out of `.pdata` and a full `.text` disassembly.
They constrain (A) and (B) above without needing a device cycle.

**Both sites are real functions with unwind info.** Parsed all 414,805 `RUNTIME_FUNCTION`
entries:

| site | in `.pdata` | function span | `size_of_prolog` |
|---|---|---|---|
| `0x537099C` | yes, exact function start | `0x537099C..0x5370B0D` (369 B) | 32 |
| `0x53D8884` | yes, exact function start | `0x53D8884..0x53D91A0` (2332 B) | 55 |

A compiler emitted both with prologue metadata, so at build time both had code. The
`0x537099C` entry is especially clear: after the 5 bytes that are wrong, bytes 5.. are a
textbook x64 prologue (`48 89 7c 24 10` / `55` / `48 8b ec` / `48 83 ec 60` / `48 8b 05 …`),
which is the shape of a 5-byte hotpatch slot followed by the real body. At `0x53D8884`
the whole 55-byte prologue is ciphertext, so the two sites are not the same kind of damage.

**Nothing in the image calls either site.** Scanning every `call`/`jmp rel32` in `.text`
gives **0** direct branches to either `0x14537099C` or `0x1453D8884`, and **0** instructions
anywhere embed either address as an 8-byte immediate. So the arrival is a computed or
indirect target. Consequence: there is no call site to read, and a "wrong target" (B)
cannot be found by looking for a bad literal — it has to be caught at runtime.

**No code in the image writes the VEH's `0x0B0F` marker.** The `0xC000001D` handler requires
`cmp word ptr [Rip], 0xB0F` to match. Searching all of `.text` for `0F 0B` yields **934**
genuine `ud2` instructions but **0** instructions that embed `0F 0B` as an immediate or
operand — i.e. no `mov word ptr [x], 0xB0F` anywhere. Nothing in this binary installs the
marker the handler demands, so the marker can only come from a later rewrite (the decrypt
pass itself) or from content that already contains `ud2` at rest. Neither is true at these
two sites: they hold ciphertext, whose first byte at `0x537099C` is `EA`, not `0F`.

**Runtime: `[rip-path]` (ml1323).** Added a 32-entry ring of decoded guest RIPs, dumped on the
fatal decode, because decode order is execution order on the boot path and there is no
static caller to read. First run:

```
[entry-invalid] op=14537099C entry=14537099C decoded=1 bytes=ea e9 6b e6 14 48 89 7c 24 10 55 48 8b ec 48 83
[rip-path] total=5425 first=71E9736F10 last=14537099C
[rip-path]   #28 1454FEAE8   #29 14550FFFB   #30 1454FEA3C   #31 14537099C
```

`total=5425` settles a question the docs had left open: the protector's initialisation **does
run** — more than five thousand blocks execute before the fault, beginning at a band address
(`0x71E9736F10`), not at the image entry. This is not "the game dies before it starts"; it is
a 5,425-block run that ends at one specific function.

Caveat, so the ring is not over-read: it records *decodes*, not every dispatch, so two adjacent
entries are not necessarily adjacent in execution — a cached block between them leaves no
trace. The `#30 → #31` step was checked directly against that: the block at `0x1454FEA3C`
contains only direct `call`/`jmp` (`call 0x1454feae8`, `call 0x1454feb64`, `jmp 0x14042ea40`),
no indirect branch that could reach `0x537099C`, so that pair is a decode-order coincidence
and not the caller. Finding the real edge needs the native store-trap probe (A/B above) or a
dispatch-level trace; the ring narrows it to "the protector's own init, after 5.4k blocks",
which is the first time that has been bounded.

**Housekeeping.** `build/fex-patches/0012-hypervisor-leaves-honour-hidehypervisorbits.patch`
is **not applied** — `Function_4000_0000h` still returns `eax=0x40000001` and the signature
`FEXIFEXIEMU` unconditionally, while leaf 1 honours `HideHypervisorBit`. And
`tools/wcp/fh6-fex-env.json`'s description still asserts the 11:04 conclusion that this same
document retracts at "⛔ RETRACTED (2026-11-15 11:53)"; the description was corrected to point
at the retraction so no future session treats a process that never ran as a fix.

## 2026-11-21 — the 28k arena hunt is three phases, and two of them are our own ranges

The "28,416 rejected hinted VirtualAllocs" is usually read as one thing (Mach refusing
because the address space is full). Reading one run's log in order shows three distinct
phases with different refusers, and the first two are mechanisms this port owns:

**Phase 1 — `err=3` inside our own Mach reservations.** The first probe is
`hint=0xffeeffeeffeeffee` and returns `0xC000000D` (`STATUS_INVALID_PARAMETER`), not
`NO_SPACE` — that is the no-hint sentinel, and it should be read as "no hint given", not as a
failure. Every probe after it walks `0x14c3c3000, 0x15c3c4000, 0x16c3c5000 …`, i.e. **stride
`0x10001000` (256 MB + 64 KB)**, requesting a constant `0x1001000` (16 MB + 64 KB),
`type=0x3000`, `protect=0x40`. All 507 sampled are `KERN_NO_SPACE`, never
`STATUS_CONFLICTING_ADDRESSES`. `NO_SPACE` at a fixed address means the *host* page range is
already mapped and our view tree was not consulted — so something we reserved with a direct
`mach_vm_map` covers the whole sweep.

**Phase 2 — our own view tree refuses, with a growing size.** The moment phase 1 ends, the
next attempts are refused by Madeira itself and say so:

```
[alloc-fail] #28416 status=c0000018 hint=0x70512c1000 ... STAGE=fixed-map err=3
[fixed-map] refuse#1 view base=0x70522c0000 size=0x1003000 -> STATUS_CONFLICTING_ADDRESSES
[fixed-map] refuse#2 view base=0x70532c0000 size=0x1004000 -> ...
[fixed-map] refuse#24 view base=0x70692d0000 size=0x100a000 -> ...
```

Base advances `+0x1000000` and the request **size grows `+0x1000` per step** — that is not a
hunt for a fixed hole, it is a sweep with an increasing requirement. Here the refuser is
unambiguously ours (`refuse#… view`), not Mach.

**Phase 3 — success past our last range.** `0x70712e0000+0x1002000`, then
`[guest-rwx] … applying rw- instead`, an SMC interval, `[veh-add] enter #1
func=00000001453CD858 … via=EC`, and immediately the ciphertext `#UD`.

Consequence for the standing "leading suspect": the sweep is *not* evidence that Mach finds
the address space full. In phases 1 and 2 the space it wants is held by **our** reservations
(a direct Mach reservation first, then the view tree), and the allocator is behaving
correctly for a space that really is occupied. On Windows those hints would be free, so the
sweep is still the most Windows-unlike input — but the cause now has an owner and a location
rather than being an unexplained count. Whether it matters at all is a separate question
that one probe answers: the protector registers its VEH only *after* phase 3, so the sweep
completes before anything is decided, and the `#UD` follows within a few lines.

Also from this run: `[veh-add] enter #1 first=1` means the handler we intercept is the
**first** VEH the process registers, and it is registered on the far side of the sweep with
nothing between it and the fatal call. That ordering is what makes the "protection never
installed anything" reading impossible and the "decrypt-map global is null when the #UD
arrives" reading (`0x1453D9DF3` → `.data 0xAB885B8`) the live one.

## 2026-11-21 10:22 — a launch that never loads: the exe misses the pool by 7 MB

The owner reported "blue screen" after a launch. It was not the game crashing. The game
never executed one instruction:

```
[pool-split] ml1036 pair placed: region A 0x15d9ac000+219MB, region B 0x16bc50000+323MB, 542MB in all
             (the single-region pool would have been 323MB)
[pool-split] page-fit A=224336KB B=331456KB usable=555792KB budget=917504KB; native mappings retained
[pool-capacity] failed_want=0xb3c0000 entries=0 free_bytes=0x0 largest=0x0 aged_bytes=0x0 ... main_virgin=0xace0000
[jit-pool] EXHAUSTED (image 0x140000000+0xb3c0000): want=0xb3c0000 bump=0x17974000/0x22654000 tail_resv=0x0
           freelist=0 — FAILING the load (was: silent BUS loop)
[guest-rwx] ml1283 0x140000000+0x639c000 DECLINED plain RW
wine: failed to start ...forzahorizon6.exe: c0000017
```

Arithmetic, all from that one log:

- `want = 0xb3c0000` is **exactly `forzahorizon6.exe`'s `SizeOfImage`** (179.8 MB), i.e. the request
  is the whole image, not a section.
- `bump = 0x17974000 / 0x22654000` leaves **173.0 MB** free of a 551 MB pool.
- 179.8 − 173.0 = **6.8 MB short**. That is the entire failure.
- The pool itself only got **542 MB** while `budget=917504KB` (**896 MB**), because the two placed
  regions were the largest available and the rest of the budget sat against existing native
  mappings (`native mappings retained`).

`c0000017` is `STATUS_NO_MEMORY`, and Wine reports it the honest way, so the shell survives and
shows an empty desktop. That is the "blue screen": a dead session with no game window, and on iOS
no back button to leave it (see the ml1327 edge swipe).

**This is the more fundamental blocker of the two.** Several earlier runs today reached the
protector's `#UD` at `0x537099C`, so the exe *can* load — the pool size varies per launch and this
one landed 6.8 MB short. No amount of decrypt-path work matters on a launch that never starts.

**The fix is a designed option, not a patch.** The image is copied into the JIT pool purely for
W^X, but the exe is pure x64 (`Machine=0x8664`, `PE32+`, not hybrid — checked, not assumed) and
FEX decodes it at its PE VA, so the copy buys nothing for code that never runs natively.
`MADEIRA_X64_IMAGE_NOCOPY=1` is catalogued for exactly this ("an x64-only image ... is not copied
into the JIT pool ... Frees the pool for hybrid DLL copies and code buffers"), so it removes a
179.8 MB claim from a pool that is 6.8 MB short and should make the load independent of where the
pool lands. Note it also changes `.text` to be applied without EXEC, which is the same state a
32-bit program already runs in.

Deployed as `tools/wcp/fh6-fex-env-nocopy.json` (single variable on top of `fh6-fex-env.json`) with
FEX ml1326, environment verified in the device's `state.json`:

```
{'MADEIRA_X64_IMAGE_NOCOPY': '1', 'PROTON_NO_ESYNC': '1', 'PROTON_NO_NTSYNC': '1',
 'VKD3D_FEATURE_LEVEL': '12_2', 'VKD3D_SHADER_MODEL': '6_9', 'WINE_FAST_YIELD': '1'}
```

Test pending: needs one launch. Read it by looking for `virtual_map_module`'s status — a load is
the whole point, so the pass condition is `[x64-image] ... mapped without a pool copy` followed by
no `EXHAUSTED`, not the absence of the `#UD`.

## Result: no-copy fixes the load; the #UD is a genuine ciphertext decode (2026-11-21 11:10)

`MADEIRA_X64_IMAGE_NOCOPY=1` does what it was deployed for. Run `.device-runs/nocopy4/002.log`:

```
[x64-image] L"\??\C:\windows\system32\dockhost.exe" 0x1266c0000+0xb7000 mapped without a pool copy
```

and no `[jit-pool] EXHAUSTED`, no `c0000017`. The owner's empty-desktop "blue screen" was the
179.8 MB `SizeOfImage` claim dying 6.8 MB short; with the claim gone the process loads and runs
5,425 guest blocks. So the blue screen is closed.

**What the #UD actually is.** The chain is now read off the log rather than inferred, and it
retracts a tempting misreading. `[ill_handler] ILL at pc=0x12d9ac4e8` is *FEX's own* `UDF` in a
generated block — the instruction FEX emits for an opcode it could not decode. Our handler then
reconstructs the guest RIP from `x6` (`L1 entry: guest=0x14537099c (guest==x6? 1 host==pc? 0)`)
and raises `#UD` with that address. So `0x537099C` is the *guest address whose bytes failed to
decode*, not a JIT code-buffer that went stale; the "replaced buffer still linked" story from
fh6-fex/0004 does not apply. `[entry-invalid]` confirms it by reading guest memory at fault time:

```
[entry-invalid] entry=14537099C decoded=1 bytes=ea e9 6b e6 14 48 89 7c 24 10 55 48 8b ec 48 83
```

Those first five bytes are poison; the tail is a valid x64 prologue (`mov [rsp+0x10],rdi; push rbp;
mov rbp,rsp; sub rsp,...`). That is a protected function whose entry stub was never replaced —
i.e. the anti-tamper decided not to decrypt it. `[ud-decrypt]` agrees: `BYTES UNCHANGED
(eae96be61448897c) -- the protection never decrypted this function`.

The raise therefore comes from *our* side, not the protector's: `[exc-disp] raise ...
addr=0x12d9ac4e8` is inside a `0x4000` page carved `from region C` — FEX's code buffer — and the
address moves with the pool base between runs (`0x12fdb04e8` previously). That is FEX raising the
undecodable-opcode exception it just generated, converted once onto the guest stack
(`Rethrowing onto guest stack` → the second `[rtcs] pre` at `0x14537099C`). It is one logical
exception, not a protector stub. The protector's own contribution is a single VEH
(`0x1453CD858`), and that handler returns 0 / `CONTINUE_SEARCH`. Its own decrypt container is empty
at that moment: `KEY=0`, `dir4` head points at itself, `nonzero=0/64`. `UnhandledExceptionFilter`
then returns 0 and the pseudo-process terminates with `0xc000001d`.

## Result: FEX_SMCCHECKS=full does not restore decryption (negative)

Deployed `tools/wcp/fh6-fex-env-nocopy-smc.json` (no-copy carried over as the proven baseline, so
the single new axis is the reference's SMC regime) and ran `.device-runs/smcfull1/002.log`. The
regime was genuinely active — `[wcp-env] FEX_SMCCHECKS=full FEX_SMC_WRITABLE_ONLY=1` and the run
grew from 27,518 to 36,844 lines of work — and the outcome is byte-for-byte the same failure:

```
[veh-add] #1 func=00000001453CD858
Invalid instruction in entry block: 14537099C
[dec-map] container KEY=0000000000000000 ... nonzero=0/64
[veh-chain] handler 00000001453CD858 -> 0 (CONTINUE_SEARCH: declined)
```

One `[entry-invalid]`, one terminate, `exit_code=0xc000001d`. So full code checks are not what
makes this protector's integrity pass succeed, and the SMC axis is falsified for *this* symptom.
It is not wasted: `full` costs enough to show the setting reached the JIT, and the reference's
Denuvo preset claim ("an anti-tamper/integrity error means the preset is not active") is now
measured on our side rather than assumed.

**Consequence for the next probe.** Decryption is refused before any SMC question is asked, so the
instrument has to sit on the protector's init, not on code validation: find what it needs that an
iOS Wine session does not give it (its container is empty and the stub it raises from is its own).
The loader/syscall side is where the difference from the working DroidDeck run can live.
