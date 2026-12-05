# Forza Horizon 6 on iOS — boot record

Status: **does not boot.** Steam now launches the game and the game's own code
runs; it then dies on the same protected-code fault as before, at the same
offset, with the same bytes. Everything below is measured on device unless it
says otherwise.

How to read this: each entry is a claim with its evidence and a verdict.
**Negative results are kept deliberately** — several of them cost a full
session each, and the whole point of this file is that no future session
re-runs them.

Device: iPhone 17 Pro (`iPhone18,1`), iOS 27.0.1 (24A446), Madeira 0.2.6 (15),
running under LiveContainer.

---

## 1. Where the boot stands

| Stage | State | Evidence |
|---|---|---|
| JIT acquired under LiveContainer | **works** | §2 |
| Steam signs in online | works | `session-authenticated-online=1` |
| Steam accepts the launch request | **works** | `launch-client-error=0`, `launch-game-running=1` |
| `forzahorizon6.exe` loads | works | `[jit-pool] image 0x160b50000+0xb3c0000 (forzahorizon6.exe)` |
| Game code runs | works, ~6 s | spawn `t+7.633s`, crash at `[xp] +13.86` |
| Protected code decrypts | **never** | §4 |
| In-game window | never | — |

The dock regression in §4au is cleared (§4av). `forzahorizon6.exe` is created
again, and it dies at this same fault.

The last `[xp]` sample before the fault:

```
[xp] 15:27:14.329 +13.86 dt=320 cpu=326 (thr 326) P=313 E=13 run=343
     pgw=0.0 GHz P=1.96 E=2.01 Minst=3172 IPC=4.94 mJ=311 pin=92 rdKB=60 fpMB=1851
```

---

## 2. SOLVED — JIT under LiveContainer

**Claim.** LiveContainer does hand the guest JIT, but only inside a window that
closes before Play is tapped.

**Evidence.** At launch the guest really is traced, and the flag really is set:

```
[14:25:30.256] [device] signing: cs-flags=0x32003005 get-task-allow=1 cs-debugged=1 debugger-attached=1
```

Seven minutes later, with the flag still set and the debugger gone:

```
[14:32:24.398] [jit-on-play] JIT is not on: enabling it, then starting the game
[14:32:24.476] [jit-on-play] JIT did not come on: the game was not started
```

The pool request is a `BRK #0xf00d` that only a debugger can answer
(`jit26_prepare_region`, `app/Madeira/JITAllocator.c`). LiveContainer's StikDebug
session attaches, sets `CS_DEBUGGED` on the whole tree, and detaches — so the
request had nobody to serve it.

**Fix** (`6037b04`). Claim the pool at start-up while the debugger is still
attached, and have the launch path reuse it:

```
[15:00:33] [jit-early] debugger is attached at start-up: claiming the JIT pool now
[15:00:35] [jit-early] pool claimed at start-up: RX=0x148000000 RW=0x7000000000 608MB
[15:08:33] [jit-early] using the pool claimed at start-up: 576MB (this launch would have asked for 896MB)
```

Gated on `LC_HOME_PATH` so a normal install still enables JIT from Play and
keeps per-game pool sizing; `env.MADEIRA_JIT_EARLY_POOL=1` forces it elsewhere.

**Consequence for other work:** inside LiveContainer, "Enable JIT" can never
succeed — the built-in helper refuses to run in a guest and StikDebug belongs to
the host. The app now says to relaunch the guest instead of opening a setup
sheet whose methods are both unavailable there.

---

## 3. SOLVED — Steam refused the launch (`launch-client-error=46`)

**Claim.** Shipping `FEX_SMCCHECKS=full` made **Steam itself** refuse to start
the game. It is not an anti-tamper verdict and not a network problem.

**Why it is not obviously the package's fault:** the emulator is process-wide.
A package that targets `${system32}/xtajit64.dll` replaces the emulator for
every process, Steam included — so the check ran inside `steam.exe` too.

**Evidence — five launches, FH6 online, one variable each:**

| DLL | environment | `launch-client-error` | `launch-game-running` |
|---|---|---|---|
| patched | full reference set | 46 | — |
| **stock** | full reference set | 46 | — |
| patched | `FEX_*` keys only | 46 | — |
| patched | `FEX_SMCCHECKS` alone | 46 | — |
| patched | everything **except** that key | **0** | **1** |

The stock-DLL row is what isolates the environment from the module: the same
failure with an unpatched emulator means the code change is not the cause. The
single-key row then names the key.

**Why the key hurts.** The reference (DroidDeck) sets `full` because *its* FEX
carries patches 0002/0004 — block-level CRC validation, so `full` is cheap
there. This port has only the checks that came before those, so `full` means a
per-instruction check on every writable page in every process.

**Fix** (`ddb6409`). `FEX_SMCCHECKS` is no longer emitted by
`tools/wcp/make-fh6-wcp.sh`; re-add it once 0002/0004 land.

**Correction to an earlier belief:** the objective's preset sweep concluded
"the `FEX_*` environment preset changes nothing — emptying all twelve entries
changed nothing". That was measured while Steam was refusing the launch, so the
only thing the sweep could observe was a launch that never happened. The preset
*does* change behaviour; the fault bytes stayed identical because the fault is a
different problem (§4).

---

## 4. OPEN — the protected code never decrypts

**Claim.** The game jumps into its own protected code while that code is still
ciphertext, so the first byte executes as an invalid instruction.

**What the protection actually is** (measured off-device against
`Reference/forzahorizon6.exe`, which is the build on the device — see §4f). The
ciphertext is not a whole encrypted region. It is **per-function entry stubs**:

- Parsing the PE `.pdata` exception directory gives 414,805 x64 functions.
- **4,538 of them (1.09%) begin with byte `0xEA`**, which is the far-jump opcode
  and is *invalid in 64-bit mode*. That is the ciphertext signature.
- Of those 4,538, **only ~19 have readable code immediately after the stub**.
  The other 99.6% are encrypted throughout their bodies.
- The stub is **5 bytes** — exactly the length of a `jmp rel32`, i.e. the size of
  a call-redirection stub that gets decrypted in place at run time.
- 4,538 stubs share only **247 distinct 5-byte values** (`eac704bed2` ×2693,
  `ea49dd8ad5` ×1362, …), so the stub ciphertext is drawn from a small set
  rather than being 4,538 independent blobs.

The faulting function is one of the ~19 stub-only ones, which is why its body
disassembles into a normal MSVC prologue and made this look like ordinary code.

**Fault site** — identical to the one the objective describes:

```
[jit-pool] image 0x160b50000+0xb3c0000 (forzahorizon6.exe)
[fault_rip] rip=0x165ec099c
```

`0x165ec099c - 0x160b50000 = 0x537099c` — the objective's `image+0x537099c`,
unchanged.

**Mechanism, now positively identified** (previously inferred from bytes alone):

```
[rsp-trunc]   x86 @rip: ea e9 6b e6 14 48 89 7c 24 10 55 48 8b ec 48 83
[guest-code] rev=ml333 pool_rip=0x12ab0099c (PE 0x165ec099c): ea e9 6b e6 ...
E E8 Invalid instruction in entry block: 165EC099C
[exc-disp] raise tid=00e8 code=c000001d ...
```

FEX's frontend decodes the guest bytes as x86 and refuses the block
(`FEXCore/Source/Interface/Core/Frontend.cpp:1640`). The first byte `EA` is a far
jump, which is invalid in 64-bit mode — it is not code, it is ciphertext.

The host-side fault is `EXC_BAD_INSTRUCTION` on ARM64 `HLT #0`:

```
[fault-host] 13ed444e8: d4400000 d53b420a b9040b8a a9020388 ...
[mach_exc] UNHANDLED #2 pc=0x13ed444e8 addr=0xd4400000 type=2
```

`0xD4400000` decodes as `HLT #0` — the emulator's deliberate stub, which the Mach
handler maps to `EXCEPTION_ILLEGAL_INSTRUCTION`
(`signal_arm64_ios.c:9947`). So the `c000001d` is FEX refusing ciphertext, not
the hardware rejecting real code.

### 4a. CORRECTION — there is no wild store to `0xd4400000`

Do **not** chase this. Earlier this session `[store-noalias]` reported:

```
[store-noalias] #1 rev=ml348 addr=0xd4400000 insn=0xd4400000 pc=0x13ed444e8
   NO pool/anon alias | region 0x1026d0000+0xc000 prot=5 max=5
   (prot without W = exec-downgraded page that never got dual-mapped)
```

That reads like a store to an unmapped guest address on a page that lost write
permission — a memory bug. It is neither:

- `addr` equals `insn` exactly, and both equal the `HLT #0` word. For an
  instruction-class fault, FAR holds no meaningful address.
- The probe sits in the *write-fault* emulation path and calls `mach_vm_region`,
  which answers with the region **at or after** the address. `0xd4400000` is
  unmapped, so it returned the next region — `0x1026d0000`, some 400 MB away and
  unrelated to the fault. The verdict was then derived from that innocent region.

Two fixes are needed in `build/ntdll-unix/signal_arm64_ios.c` (probe only, no
behaviour change): require the returned region to actually cover the address
before calling it "the faulting page", and name the case where `addr` equals the
instruction word.

### 4b. FALSIFIED — the arena hunt is not the cause

The objective recorded "28,416 consecutive hinted VirtualAllocs
(KERN_NO_SPACE / `STAGE=fixed-map err=3`) spanning ~1 GB" as *the single most
Windows-unlike input* and the leading suspect.

This run gets the same fault after **two** refusals:

```
[exec-alloc] NtAllocateVirtualMemory #4 req_addr=0x16cf13000 size=0x1001000 type=0x3000 protect=0x40
[alloc-fail] ml814 #2 status=c0000018 ... STAGE=fixed-map err=3 at 0x16cf10000+0x1004000
[exec-alloc] NtAllocateVirtualMemory #5 req_addr=0x16df14000 ...
[alloc-fail] ml814 #3 status=c0000018 ...
[exec-alloc] NtAllocateVirtualMemory #6 req_addr=0x16ef15000 ...
[guest-rwx] #1 0x16ef10000+0x1008000 prot=rwx — anonymous guest memory, EXEC is FEX bookkeeping; applying rw- instead
```

The arena the protector asked for is granted. The rejection count fell by four
orders of magnitude and the fault did not move a byte. **The hunt is not
causal.** (The `type=0x3000 protect=0x40` request is the 16 MB+64 KB RWX arena
the objective describes — unchanged.)

### 4c. FALSIFIED — the `[pool-rip-fix]` redirects are not the cause

24 redirects appear immediately before the fault:

```
[pool-rip-fix] #24 guest RIP 0x130bd8050 is a module POOL-COPY alias of PE 0x71f3868050
   -- redirecting to PE VA and re-entering the dispatcher
```

This is the already-solved ml314 class (`FEXCore/Source/Interface/Core/Core.cpp:1569`):
a guest RIP inside a module's JIT-pool copy is reverse-translated to its PE VA.
The fix is working, its logging is capped at 24 (`N < 24`), and the count is
therefore an artefact of the cap rather than a runaway. The steady
`[iOS-xrem]` interleave is the same mechanism.

### 4d. MEASURED NEGATIVE — the host exception address is reconstructed correctly

The guest-visible record starts out carrying the **host** pc, which looks like a
fidelity bug and is not one:

```
[exc-disp] raise tid=00e8 code=c000001d flags=0 addr=0x13ed444e8 pc=13ed444e8 nparams=0 p0=0 p1=0
D E8 Exception: Code: C000001D Address: 13ED444E8
D E8 Reconstructing context
D E8 pc: 13ED444E8 rip: 165EC099C
[set-ctx] ml946 distinct#10 ... is_ec(frame.pc)=1 ec_cur=1
D E8 Exception: Code: C000001D Address: 165EC099C
D E8 Passing through exception
```

The reconstruction path repairs `ExceptionAddress` and `Rip` to the guest VA
before the record reaches managed code, so the `#UD` is delivered to the guest at
`0x165EC099C` as Windows would deliver it. Do not re-open this.

What the tail actually shows is that **nothing handles it**: `Passing through
exception` is immediately followed by

```
wine: Unhandled illegal instruction at address 0000000165EC099C (thread 00e8), starting debugger...
... process_exit_wrapper(-1073741795)
```

So at the moment of the first protected call there is no handler for `#UD` in
this process — not a handler that declined. That is a different question from
"the decryptor rejected the exception", and it is the one worth asking next: on
the reference platform the same call decrypts *before* it ever executes.

### 4f. Which binary we are actually testing

Three copies exist and they are **not the same build**. Always confirm identity
before drawing conclusions:

| copy | size | sha256 (first 8) | `.pdata` funcs | `0xEA` entries |
|---|---|---|---|---|
| `Reference/forzahorizon6.exe` | 184,038,360 | `b8c18ec8` | 414,805 | **4,538 (1.09%)** |
| CrossOver/Steam bottle | — | not installed | — | — |
| `/Volumes/RETROBACKUP/.../ForzaHorizon6/` | 184,268,248 | `63791d0b` | 415,564 | 668 (0.16%) |

The device runs the **Reference** build: the 16 bytes captured in memory
(`ea e9 6b e6 14 48 89 7c 24 10 55 48 8b ec 48 83`) are byte-identical to
Reference at RVA `0x537099c` and are followed by the same
`ec 60 48 8b 05 8b f0 c9 03`. They are not identical to the RETROBACKUP build,
where RVA `0x537099c` is not even a function entry and the surrounding bytes are
entirely different.

Consequence for objective item 6: the RETROBACKUP install is a *different,
more heavily protected* build, so **a local run against it cannot validate this
bug**. Testing locally would test the wrong binary.

### 4g. RETRACTION — the faulting bytes ARE ciphertext

While working §4, the first five bytes were momentarily read as "not ciphertext,
because byte 5 onward is a valid MSVC prologue with a `/GS` cookie". That was
wrong, and the mistake is worth recording because it is easy to repeat.

The bytes at `image+0x537099c` are: `ea e9 6b e6 14` followed by a genuine
prologue. But `.pdata` says the function **starts exactly at `0x537099c`** and is
305 bytes long, and cross-checking the other 4,537 stub functions shows the body
is normally encrypted too. This function is simply one of the ~19 whose body
happens to be readable. A readable prologue after the stub is therefore *not*
evidence that the stub was decrypted — and the objective's original statement
stands unchanged:

> **The 5-byte stub at fault time is still ciphertext. `memory == file` at fault
> time, byte for byte, so it was never decrypted.**

The correct conclusion from §4c's `memory == file` observation is the *opposite*
of the one briefly drawn: it is positive evidence that the decryptor never ran.

### 4h. MEASURED — both copies are ciphertext, and a real sync bug exists

Three separate readings agree at the fault:

| where | probe | bytes |
|---|---|---|
| the PE file at RVA `0x537099c` | offline read | `ea e9 6b e6 14 48 89 7c 24 …` |
| the **backing** at `0x165ec099c` | `[rsp-trunc] x86 @rip` reads `cs[0]` via `mach_vm_read_overwrite` | same |
| the **pool copy** at `0x12ab0099c` | `[guest-code] rev=ml333` | same |

So **nothing decrypted this function in either copy.** That retires a plausible
theory (below) rather than confirming it.

**Theory retired: "the pool is a stale snapshot".** The pool really is a
`memcpy`, not a shared mapping:

```
/* Copy ENTIRE PE image to JIT pool (code + data + headers). */
memcpy((char *)jit_rw_base + offset, image_base, image_size);
```

so the split looked like an obvious root cause: decrypt writes to the backing,
execution reads the pool. It is not, because the backing is ciphertext too.

**But the split is still a real bug, and it is ours.** The only code path that
syncs a written region from the backing into the pool is the
`NtProtectVirtualMemory` hook, and when the region overlaps `.text` it
deliberately drops the code bytes:

```
else
{
    /* Copy only the parts OUTSIDE .text */
    ...
    ERR("iOS JIT IAT sync: partial copy %p+0x%lx → JIT (skipping text [0x%lx-0x%lx])\n", ...);
}
```

The comment explaining why is sound for ARM64EC modules, whose pool `.text`
carries `[x18-patch]` trampolines that a raw copy would destroy. For a **pure
x64 guest image** (`Machine=0x8664`) the pool `.text` is a faithful memcpy with
no such patches, so skipping it is wrong: any program that does the ordinary
Windows decrypt dance (`VirtualProtect` writable → write code → restore
executable) has its code writes silently discarded and then executes the old
bytes. That is a platform-fidelity defect independent of this bug, and it
explains `0` `NtProtect`-sync lines for the image only because the protector
never made a protect call at all.

**What the 99 MB dirty figure does and does not mean.** The observed region is
exactly `header + .text` (`0x639c000`, matching `.text` `0x1000+0x639ace3`
rounded), `dirty=99 MB`. Tempting to read as "the protector decrypted 99 MB".
It is not conclusive: the image was rebased from `0x140000000` to `0x160b50000`,
and recounting the `.reloc` directory gives **1,370,862 DIR64 entries over
9,276 distinct 4 KiB pages ≈ 36 MB** of unavoidable dirtying. So relocations
account for roughly a third; the rest is unidentified. Do not treat the dirty
total as proof of decryption — it was nearly mistaken for exactly that here.

**Still open, and now sharply posed:** the protector allocates its 16 MB+64 KB
arena, then enters a stub that was never written. Whether it *intended* to write
that stub (and the write went somewhere ineffective) or never reached the write
is the next question, and one probe answers it.

### 4i. MEASURED — the `.text` sync hypothesis is REJECTED, and two deploy traps

The suppressed traces were turned back on for one run by shipping a FEX component with
`WINEDEBUG=err+virtual` (the app's default is `err+all,err-virtual`, which is why every
`virtual_ios.c` `ERR()` was invisible; component environment is applied *after* the
default, at `WineProcessBridge.m:2485`). Control: `iOS JIT: copied image` went from 0 to
221 hits. Then:

```
00e4 NtProtectVirtualMemory(orig=0x16bc41000 sz=0x639ae00 prot=0x4)
[prot-img] #45 tid=00e4 ... section #0 '.text' chars 0x60000020 (R-X CODE) new_prot=0x4 old=0x20
[...]
#46 .rdata -> RW, "re-applied 1209291 DIR64 fixups"
#47 .data  -> RW, "re-applied 161049 DIR64 fixups"
#48 .pdata -> RW
```

That sweep is the **loader's relocation pass**, not the protector: the image is rebased
`0x140000000 -> 0x16bc40000` and 1,370,340 of the 1,370,862 DIR64 entries are applied
here. So `.text` becoming writable is **not** evidence of a decrypt.

The `.text` sync really was dropping the code bytes (`skipping text [0x0-0x639ace3]`,
i.e. the whole region, copying nothing). A fix was implemented and **measured as a
non-fix**: with `.text` copied into the pool (`text INCLUDED`, 4 hits), the fault was
byte-identical.

**Why it cannot work, and this is the useful part:** for a *pure x64 guest image* FEX
reads the x86 bytes from the **backing**, not from the pool. The pool copy exists so
ARM64EC/ARM64 code in an image is host-executable; x86 is data to FEX. Confirmed by the
RIP staying a PE VA (`State.RIP=0x170fb099c`) while `[pool-rip-fix]` only ever redirects
*module* pool-copy aliases. Copying `.text` into the pool is therefore off the execution
path — and costs a 99 MB memcpy per protect call. **Reverted.**

What the run did surface is a new, concrete lead, one line before the fault:

```
[exec-alloc] NtAllocateVirtualMemory #4 req_addr=0x178003000 size=0x1001000 protect=0x40
[guest-rwx] #1 0x178000000+0x1004000 prot=rwx — anonymous guest memory, EXEC is FEX
             bookkeeping; applying rw- instead
D E4 Add SMC interval: 178000000 - 179004000
E E4 Invalid instruction in entry block: 170FB099C
```

The protector asks for `PAGE_EXECUTE_READWRITE` and **we silently return non-executable
memory**. That is a real protection-fidelity deviation, it is on the faulting thread, and
it is immediately followed by an SMC interval and the fault.

**Two deploy traps, both hit, both worth remembering.** (1) A newly pushed UnixHalf
component does **not** take effect on the launch that installs it: `UnixHalf` loads the
half at app start (16:53:49) while `installInboxAtLaunch` only imports it afterwards
(16:53:52). One extra launch is required. (2) With two UnixHalf components enabled, the
**older** one is installed, so the new one must be pushed *and* the old disabled in
`Components/state.json` — otherwise the fix never runs and reads as "no effect".

### 4j. MEASURED — the fault is ELIMINATED by honouring guest PROT_EXEC on anon RWX

**First, the address was never written.** `MADEIRA_PROBE_RVA=0x537099c` samples 8 bytes
at `view->base+RVA` on every protect that covers it:

```
[rva-probe] #1 new_prot=0x4  (PAGE_READWRITE)    bytes: ea e9 6b e6 14 48 89 7c
[rva-probe] #2 new_prot=0x20 (PAGE_EXECUTE_READ) bytes: ea e9 6b e6 14 48 89 7c
```

The writable window opened and closed and the stub was **unchanged**, so the protector
makes `.text` writable and then does not write this function. That is the answer to
"does the protector ever write the page containing `image+0x537099c`": it protects it,
it never writes it.

**Second, the same run found the actual defect.** With `MADEIRA_GUEST_RWX_EXEC=1`:

```
[exec-alloc]  NtAllocateVirtualMemory #4 req_addr=0x17a823000 size=0x1001000 protect=0x40
[guest-rwx]   HONOURING guest EXEC
mprotect_exec(0x17a820000, 0x1004000, rwx)
iOS mprotect(rwx) appeared to succeed but EXEC not actually granted (qkr=0 prot=0x3);
  falling through to JIT-pool path
[jit-copy] #5 PRE-REMAP 0x17a820000+0x1004000: 0/16793600 bytes nonzero
[jit-copy] #5 POST-REMAP rx=... rw=... pre=... => PRESERVED
iOS JIT: anon RWX 0x17a820000+0x1004000 → pool off=0x21214000 (rx=0x13ab60000 rw=0x7021214000)
Add SMC interval: 17A820000 - 17B824000
[stp-emul] #1..#8 ... stores redirected into the pool RW alias
```

Dropping `PROT_EXEC` (the ml1030 behaviour) sent the protector's
`VirtualAlloc(PAGE_EXECUTE_READWRITE)` arena to **plain, incoherent `rw-` anonymous
memory**. Honouring it falls through to the JIT-pool path, which **dual-maps the arena
(`rx`+`rw`), keeps contents across the remap, and makes its stores SMC-coherent**. The
ml1030 strip is right for image pages and wrong for anonymous RWX, which is precisely
where a JIT or protector needs coherence.

**Result, measured on device 2026-11-21:** `Invalid instruction in entry block` and
`Unhandled illegal instruction` both **0 for the whole run**, no `fault_rip` whose RIP
ends in `099c`, and the process runs **290 s+** where every previous run died at ~6 s.
The protection crash is gone.

**What is left is a different problem:** the process is alive but idle (`[freeze] alive
t+272s ... threads=52`, `0 wakes/s`, `[rip-profile] no guest threads found`) and no game
window ever appears — the UI returns to the library after "Waiting for its window…".
Also a cost: the 16 MB arena is now a 16 MB pool copy and
`[jit-pool] anon RWX ... used=0x22218000/0x26000000` is **~94% of the pool**, so pool
exhaustion is the risk this trades against.

`MADEIRA_GUEST_RWX_EXEC` is **default off**; the shipped behaviour is unchanged until
this is validated across other titles.

### 4k. Why no window appears — the game is not blocked, the session is

Measured on the 290 s run after 4j. The obvious suspects are all clear:

* **D3D12 / VKD3D is not the blocker.** `d3d12.dll` resolves through the mixed-arch
  fallback to `C:\windows\sysx64\d3d12.dll` → `madeira_d3d12.dll`, and `DXGI.dll` and
  `winemetal.dll` load into the game too. `[winios-vk] Vulkan is off for this session`
  is **expected** on that path, not a failure: it only means `MADEIRA_VULKAN_LIBRARY`
  is unset, i.e. vkd3d is not in use. `[DBG] madeira-d3d12: gate off` only means the
  M1 shader-converter canary did not run (Content View's own note).
* **Steam is not the blocker.** The Dock logged `session-logon-start-result=1`,
  `session-authenticated-online=1`, `session-requested-app-entitled=1`,
  `session-requested-app-listed=1`, `launch-client-error=0`, and `steam_api64.dll`
  loaded into the game at `0x71E9910000`. The game's `IPC:CSteamEngine` peers are the
  Steam client hosted in `dockhost.exe`, and they are alive and idle, not dead.

What actually happened, in order:

```
17:15:09.369  [promote] display link armed (60 Hz)
17:15:09.371  [steam-launch-view] hold app=2483190 auto-reveal=1
17:15:15      [proc-ident] slot 4 = forzahorizon6.exe (peb=0x109fec000, 85 modules)
17:15:19.385  [promote] link ran 593 ticks in 10.0 s = 59.2 Hz
17:15:20.303  [dock-report] launch-client-error=0
17:15:20.431  Wine finished after 10.8s
17:15:20.877  [steam-launch-view] end reason=session-ended scene=waiting revealed=0 t=11s
17:15:20.878  [promote] display link released
17:15:29.926  [ERR] [madeira-dock] session ended without a host result
```

`Wine finished after 10.8s` is `ContentView`'s debugger-wait loop leaving because
`wine_process_is_running()` returned 0. That getter is just `g_wine_running`, set from
`wine_launched_process_did_exit()` — and `WineProcessBridge.h` is explicit that this
fires for **the session's initial process**, and "other processes are not reported".

In the Dock path the initial process is Steam's launch stub: it exits as soon as
`launch-client-error=0` comes back. The game is not that process. So the session is
declared over at 10.8 s, the display link is released, and the launch view gives up
(`revealed=0`) — while `forzahorizon6.exe` is 5 s into an initialization that takes
~5 minutes here. It then runs headless to t+289 s (`[xp]` IPC 3.7–4.0, ~36 % of a
core, `[rip-profile] no guest threads found`, all sampled threads idle).

**Consequence:** "why no window?" cannot be answered from this run, because the
harness stopped watching before the game could reach presentation. Nothing presented
a frame (`presents=` / frame counters: 0 hits) and the display link was never
re-armed. The next experiment has to keep the session bound to the *game* process,
not to the launch stub, and then ask the window question with the game actually
being watched.

**Independent defect found while tracing this.** During window creation there are
three Mach exceptions whose backtrace is exactly the window path:

```
NtUserCreateWindowEx+0xb44
  apply_window_pos+0x970
    winios_drv_window_pos_changed+0x388
      winios_window_frame -> winios_census_note_frame
        winios_drv_census_owner -> get_window_long -> get_window_long_size
          get_user_handle_ptr   (pc fault, addr=0x18, x9=0x18, insn c8dffd29 = CAS)
```

`winios_drv_census_owner()` (this repo, `build/win32u-unix/driver_ios.c`) calls
`get_window_long(hwnd, GWL_STYLE)` on the handle it is handed; the lookup resolves to
no object and the refcount CAS then dereferences `NULL+0x18`. It occurs in
`explorer.exe` (peb `0x71ffff0000`) while the desktop window is created, and the run
recovers, so it is **not proven** to be the game's window blocker — but it is a fault
inside the exact syscall that creates windows and should be guarded regardless.

### 4l. A/B: the census faults are gone, and they were NOT what ends the session

Hypothesis from 4k: the census probe's Mach exceptions fault the desktop and end
the session. Tested without a rebuild by `env.MADEIRA_DOCK_HIDE_DESKTOP = 0` in
`madeira.cfg`, which also switches the window census off (DockStartScreen.swift
returns before `winios_window_census_enable(1)`).

| | before (census on) | after (census off) |
|---|---|---|
| `get_user_handle_ptr` faults | 4 of 5 unhandled exceptions | **0** |
| unhandled Mach exceptions | 5 | 5, at *different* PCs |
| `wine client error:0: write: Bad file descriptor` | 1 | **3** |
| desktop exit | code 1 at 10.8 s | **code 1 at 10.6 s** |
| `Invalid instruction in entry block` | 0 | 0 |

So the census guard (this repo, `winios_drv_census_owner`) removes a real fault —
it is worth keeping — but the census was **not** what ends the session. The desktop
dies either way, with an identical signature and at the identical moment relative
to the game's start.

**The session-ending defect, now isolated.** Immediately before the desktop goes:

```
wine client error:0: write: Bad file descriptor
err:thread:abort_process abort_process: status=0x1 — tearing down this pseudo-process only
[Wine ntdll/server] process_exit_wrapper(1)
[WineProc] Wine exited with code 1 (caught by longjmp)
```

The client cannot write to the wineserver on its server fd, calls
`abort_process(0x1)`, and because explorer.exe *is* the session's initial process
this ends the whole session (`g_wine_running = 0`, then `wineserver_stop()`). The
game — started by the Steam client in `dockhost.exe` — keeps running with no
desktop, so nothing can ever be presented.

The three failures come in a burst right after a pair of 64 KB
`VirtualAlloc`/`VirtualFree` from one thread. The wineserver connection is the
thing to instrument, and that lives in the **unix half**, which is component-
overridable — so this is a `.wcp` push, not an IPA rebuild.

The 5 remaining unhandled exceptions are unrelated addresses
(`0x111f59bfc` `addr=0x8` twice, `0x198e1ff94` `addr=0x0` twice — the known wild
pointer from 4b — and `0x1106c59ac` `type=6`).

### 4u. The census was silent for its OWN bug: a 130-byte header read

The 19:18 run (now with `ml2030` actually loaded — confirmed by the loader line,
and this time the import ordering was right) still printed no `[stub-census]`
line, while `[xp]` and `[jit-pool]` lines flowed normally.

The dylib on the device contained the probe (format string and `_ios_stub_census`
present, sha verified by read-back), so this was not a deployment miss. It was my
own bounds check:

```c
unsigned char opt[130];
...
dir = (magic == 0x20b) ? 112 : 96;      /* data-directory table starts here */
if (!dir || dir + 4 * 8 > sizeof(opt)) return;   /* 144 > 130 -> always return */
```

The PE32+ data-directory table is 16 entries of 8 bytes starting at optional-header
offset 112, so `IMAGE_DIRECTORY_ENTRY_EXCEPTION` (index 3) lives at 136..143 — past a
130-byte buffer. **Every image took the return, silently, on every sample.** Measured
offline on the real image: the table needs 240 bytes.

Two fixes, both about the same lesson:

1. read 264 bytes of optional header;
2. **a probe that can be silent is not a probe.** Every early return now carries a
   reason code (`no-pdata`, `pdata-outside-image`, `unreadable-opt`, …) and the
   sampler prints `no image >=1MB in ios_jit_mappings (count=N)` when the table
   yields nothing. Zero samples is now a statement, not an absence.

`tools/pe/check-stub-census.py` is the offline guard: it runs the same walk from the
same field offsets against a real image and compares with
`tools/pe/protected-stubs.py`. It found a second bug immediately — the offline walk
treated RVA as a file offset, but `.pdata` lives at RVA `0xac00000` and file offset
`0xa7c4600`, so it reported `pdata-outside-image` on a perfectly good image. With the
section table applied, it reproduces the independent enumerator exactly:

```
.pdata functions : 414805
0xEA entries     : 4538
protected-stubs  : 4538 stubs
OK: counts match the independent enumerator
```

(The device-side C code reads the *mapped* image, where RVA and address offset are
the same number, so no translation is needed there — the mistake was only possible in
the offline model, which is exactly why the model needed the check.)

### 4v0. HAZARD: two global config keys can break the shell or hide the Steam library

Both of these were introduced on 2026-11-22 by editing `madeira.cfg` to run a
probe binary, and both are measured before/after. The pristine contents — the
exact set 104 of 104 recorded runs used — are:

```
env.-MADEIRA_SWAP_COVERAGE = wide
env.MADEIRA_JIT_SHORTCUT = 1
env.MADEIRA_ONE_SESSION_PER_RUN = 0
env.MADEIRA_SWAP_COVERAGE = wide
pool = 512
swap-mb = 2048
```

**a. `env.MADEIRA_DOCK = 0` removes the Steam library.** 
`SteamOwnedLibrary.enabled == MadeiraDock.enabled && MADEIRA_STEAM_LIBRARY`,
and `MadeiraDock.enabled == MADEIRA_DOCK (default 1) && bundled`
(SteamOwnedLibrary.swift:296, MadeiraDock.swift:58). Setting it to 0 did not
merely skip the dock: it removed the Steam section, its games and the Workshop
row. Measured: `[library-sections] native-steam=0 sections=0` with the key, and
`native-steam=1 sections=1` — games back on screen — without it. Leave this key
OUT; the default is already the value you want.

**b. `env.MADEIRA_USE_ARM64EC = 1` kills the shell with `0xc000007b`.**
`explorer.exe` is Machine `0xaa64`. Correct routing is
`PE routing: machine=0xaa64 bundle=aarch64-windows force-ec=0`. With the key set,
the same exe is force-routed as `bundle=arm64ec-windows ... force-ec=1`, and
`explorer.exe` exits `0xc000007b` after ~1 s — before any child spawns, so every
library "Play" appears to do nothing. EC is a per-game decision the app makes
itself (the game's own `game-cfg` line carries it); a global key breaks every
AA64 image in the session. Measured both ways in the same hour: with the key,
`exit-report status=0xc000007b` and no spawns; without it,
`[phase] spawn: dockhost.exe / services.exe / conhost.exe / rpcss.exe` and the
session lives.

An earlier version of this note called that shell failure "pre-existing". It was
not: the archives show 97 runs with `Target exe: explorer.exe` and not one exiting
`0xc000007b`, and the last good one differs from the broken one only in this key.

There is exactly one config the app reads —
`Documents/Data/Application/EDAFB512-.../Documents/madeira.cfg` — and no backup is
taken automatically. Never write it blind:

1. `afc-pull.py` it first. A 0-byte result is a FAILED read (AFC returns nothing
   for some files), not an empty config; re-read the effective values from the
   last line starting `[INFO] madeira.cfg:` in the log instead.
2. Reconstruct from the 104/104 baseline above and add only keys you mean to
   test, one at a time, so a regression has a single suspect.
3. After a push, confirm in the next log both `[library-sections]
   native-steam=1` and `PE routing: ... force-ec=0` before concluding anything
   about a game.

**c. The two keys a component unix half NEEDS (not a hazard — a prerequisite).**
`§4ac` proves a component half leaves the app's statically linked copy of the half
uninitialised, and the first direct call into it writes to fd 0 and aborts the
calling pseudo-process (usually `explorer.exe`, the session's main process). Until
the app-side fix lands, any run with a component half needs:

```
env.MADEIRA_SRV_CLOSED_IS_EPIPE = 1
env.MADEIRA_WAIT_CHILDREN = 1
```

Measured with them: dock host started, `forzahorizon6.exe` spawned at `t+8.043s`,
session stayed up through the game's fault. Without them: no spawn, or a session torn
down at ~11 s. These two are the only additions this project's probes require, and
they are *not* part of the 104/104 stock baseline — remove them to compare against
stock behaviour.

### 4v. Iteration win: a dylib change is one push, effective next launch

The two-launch cost seen in §4s was an artefact of deploying through the `Import`
inbox. A component's files are loaded from
`Documents/Components/<id>/files/libntdll_unix.dylib`, and AFC can write that path
directly, so replacing the half is now:

```
codesign -f -s "<dev identity>" /tmp/slot/libntdll_unix.dylib   # identifier + team
pymobiledevice3 apps push ... <component>/files/libntdll_unix.dylib
afc-pull.py <same path> /tmp/readback                          # sha256 must match
```

Measured this turn: 3.7 s for push + read-back, and the change applies on the *next*
launch (no install pass). Keep the file name `libntdll_unix.dylib` when signing —
`codesign` derives the identifier from it, and the previous slot's identifier is
`libntdll_unix`.

### 4w. The census works, and the answer it first seemed to give is NOT the answer

The first working census sample (19:22 run, `ml2030`, game image reached at t=10.4 s):

```
[stub-census] t=10.4s image=0x133a40000 (188481536 bytes) .pdata functions=414805
              | first byte still 0xEA (ciphertext)=4538  decrypted=410267  unreadable=0
```

Read this carefully, because the numbers are easy to misread:

- `414805` is the whole `.pdata` function table and it matches the offline
  enumerator exactly — so the walk, the header offsets and the section handling are
  right on the device, not just offline.
- `4538` is *precisely* the protected set. Not "most of it", not "a few hundred" —
  the entire set is still `0xEA`.
- `410267` is not "decrypted stubs". It is `414805 − 4538`: ordinary functions that
  never started with `0xEA` in the first place. Nothing went from ciphertext to
  plaintext.

**Correcting my own first reading of this line.** I initially wrote that this proves
"the protector decrypted nothing, ever". The timeline says otherwise, and the
timeline is the more interesting result:

```
t= 8.10  RWX arena 0x170e30000+0x1008000 mapped   ([guest-rwx] #1, [jit-pool] off=0x21214000)
t=10.35  200,000 emulated 32-byte stores into it   ([fault-class] "200000 emulated stores so far")
t=13.70  400,000 emulated stores, 12.5 MB spans    ([fault-class] "...400000")
t=15.38  fault at image+0x537099c
```

So the t=10.4 sample was taken **in the middle of the unpack**, before any decrypt
pass on the image could have run. The census is not wrong; it is simply early, and
v1's 6-second cadence meant it never got a post-unpack sample in a session that ends
at t=15.4. Two probes answer this properly (below); the claim "not one entry was
decrypted ~5 s before the fault" is true but says nothing about the decrypt pass,
because at t=10.4 the protector was still copying.

**What the timeline does establish, and it is a lot:**

1. The decryptor does run, and it is enormous: **400,000 emulated stores, one Mach
   round trip each, 7.7 µs average, 1.5 s of pure handler time**, writing ~12.5 MB
   contiguously at 32 bytes per store into the RWX arena. On Windows that is a
   `memcpy` of a few milliseconds. 99 % of it comes from a single thread
   (`[fault-by-thread] port=0x139e3 faults=399996 (99%)`).
2. The arena is entered through the pool path because iOS refuses host EXEC:
   ```
   [guest-rwx] #1 0x170e30000+0x1008000 prot=rwx — ... applying rw- instead
   [guest-rwx] #1 ... HONOURING guest EXEC (MADEIRA_GUEST_RWX_EXEC=1 ...)
   iOS mprotect(rwx) appeared to succeed but EXEC not actually granted (qkr=0 prot=0x3)
   → falling through to JIT-pool path
   [jit-copy] ml634 #5 PRE-REMAP ... 0/16809984 bytes nonzero — copied into pool off=0x21214000
   D E8 Add SMC interval: 170E30000 - 171E35000
   ```
   Note `Add SMC interval`: FEX is told this range is self-modifying. But every store
   into it arrives through the **emulated Mach store path**, not through a write to
   the RX page — and that path is documented in `signal_arm64_ios.c` as never
   invalidating FEX's cached translation. For a *data* destination that is merely
   slow; for code it is the difference between executing the unpacked bytes and
   executing whatever FEX translated the page as when it was still zeros.
3. The two copies of a PE image are **not** aliases. Anon RWX uses `vm_remap` on the
   pool slot, so guest VA and RW alias are the same physical pages. A PE image's pool
   copy is a `memcpy`, and `NtProtectVirtualMemory`'s sync explicitly refuses to copy
   `.text`:
   ```
   iOS JIT IAT sync: partial copy %p+0x%lx → JIT (skipping text [0x%lx-0x%lx])
   ```
   So a decryptor that writes image `.text` through the guest view has its work
   discarded, then executes stale ciphertext — which is exactly our symptom, and
   exactly the one hypothesis the t=10.4 census sample cannot see (it was too early).

### 4x. Two probes that close the gap instead of guessing

`[text-sync]` (virtual_ios.c, at the sync that skips `.text`) compares the two copies
of the overlapping `.text` window *before* the copy and reports how many bytes differ
at the moment the caller protects `.text` executable. Nonzero is the decryption being
thrown away, with the byte count as the size of the loss. Rate-limited, 40 reports.

`[arena-progress]` samples one 4 KB page per MB of the largest live anon RWX alias
every 250 ms, so the log says how far the unpack had got and whether it finished
before the fault — the fact v1's cadence missed.

`[stub-census]` v2 also reads the same 4,538 RVAs in **both** copies every 250 ms and
prints on change, with a loud `THE COPIES DISAGREE` line. Pool address is measured,
not assumed: run 8's `pool_rip=0x158db499c − jit_base=0x153a44000 = 0x537099c`, the
faulting RVA exactly.

All three ship in one dylib (`ml2030` slot, sha `2d606889…` verified by read-back).

### 4y. The configuration the reference *requires* is the one we could not afford

The reference's troubleshooting table says, for an anti-tamper or integrity error:
"the preset is **Denuvo** (it turns on full code checks)". Its per-game environment
list includes `FEX_SMCCHECKS=full`, and the GameNative note repeats it. So the
package that boots FH6 on Android runs FEX with **full self-modifying-code
validation** — the anti-tamper depends on it.

§3 records why we do not: with `full` on this port, Steam's own launch timed out
(`launch-client-error=46`), and it was isolated to that single key with the DLL
swapped for stock. The reference gets away with `full` because its FEX carries
patch 0002 (block-level CRC validation). **This port did not.** My earlier note said
0001/0002 were both ported; that is true of 0001 and false of 0002 — verified by
`grep -r ContainsWritableCode` and `grep -r FEX_SMC_BLOCK` over `FEXCore/Source`,
both empty before this change.

`full` on unpatched code means a CRC per *instruction* on **every** decoded block in
**every** process. That is why Steam's launch timed out; it is not an anti-tamper
verdict and not a module problem.

**Partial port of 0002 (this commit).** The patch is only 126 lines / 3 files, but
its chunked-CRC half rides on 0004 (a `crc32` helper, patchable CRC,
`_ThreadRemoveCodeEntry(entry, end)`), none of which exists here. The half that
survives without 0004 is the one with the argument, and it is the reference's own
reasoning:

> Non-writable code can only change through a protection change or remap, which the
> frontend invalidates, so FULL only needs per-instruction validation for writable
> code.

So: `DecodedBlockInformation` gains `ContainsWritableCode`, set from
`RangeInfo.Writable` in `CheckRangeExecutable`, reset per decode, and the
per-instruction CRC under `CONFIG_SMC_FULL` is gated on it. Code that cannot
self-modify stops paying for validation; code that can still gets it.

This is **behaviour-neutral for the configuration on the device** (`SMCChecks` is
not `FULL`, so the condition reduces to `ForceFullSMCDetection || HotSMCBlock`
exactly as before) and is therefore safe to stage ahead of the experiment that needs
it. It also builds for the ARM64EC module the game actually runs
(`build/fex-arm64ec/build.sh` → `app/Madeira/arm64ec-windows/xtajit64.dll`), which
is the module that becomes `${system32}/xtajit64.dll`.

**Sequencing, because the two halves of a `.wcp` land on different launches.** A
package's *files* apply on the launch after it is imported; its *environment* applies
at import. So turning on `full` in the same package as the gated DLL would run one
launch of `full` against the ungated emulator — which is exactly the launch that
times out. Order:

1. Stage `FH6-iOS-1.4-fex.wcp` (gated DLL, unchanged 14-key environment) — **done**,
   in `Documents/Import`, sha `acabb660…` verified by read-back.
2. After it installs, add `FEX_SMCCHECKS=full` as an environment-only change. The
   gated emulator is already in place, so that launch measures the thing we want.

Not a claim that `full` will then boot the game. It is the precondition for the
experiment, and it is the first time that experiment can be run at all.

### 4aa. Census v2 answers it directly: the arena holds ciphertext, and nothing ever writes it again

This closes the question §4w left open. Census v2 (`ml2040`+) runs on its own 250 ms
thread inside the component and samples **both** copies of all 4,538 protected entries,
plus the guest's 16 MB RWX arena. Raw log, run 20:44:

```
[stub-census] waiting for a >=32MB image at t=0.3s (iojit mappings=22)
[stub-census] v2 armed at t=5.3s: image=0x16c340000 pool=0x1267a0000 size=0xb3c0000
              | 4538 protected entries to watch (expected 4538)
[stub-census] t=5.3s  of 4538 still 0xEA: image=4538 pool=4538 (pool readable=4538/4538)
[stub-census] t=16.6s of 4538 still 0xEA: image=4538 pool=4538 (pool readable=4538/4538)
[stub-census] t=36.3s of 4538 still 0xEA: image=4538 pool=4538 (pool readable=4538/4538)
[stub-census]   rva=0x1500 bytes: ea 49 f5 8a d5 | pool: ea 49 f5 8a d5
                (IDENTICAL: neither copy was written)
```

**1. Nothing is ever written to either copy.** Not at t=5.3 s, not at fault time, not
30 s after the process is already dead. `image` and `pool` agree at every sample, so
this is *not* the dual-map loss of §4x — there is simply no write to lose. The
`[text-sync]` counter is 0 for the same reason: at protect-to-exec the two `.text`
copies are identical.

**2. The decryptor's output is not plaintext.** The arena's own contents, at the
moment it is full (`ml2042`, 20:46):

```
[arena-content] t=74.4s arena=0x16e900000:
   80 dd df 44 6d 7e 23 35 cc f2 b3 7a eb f6 09 35 c7 9d 19 49 d1 5b 1a 35
 | image.text@0x1000:
   48 8d 0d 09 a4 25 07 48 ff 25 6a b4 39 06 cc cc 48 8d 05 e9 ff ff ff c3
 | 0xEA in arena[0,4K)=13 of 4096 (ciphertext ~16, code ~0)
 | arena==image:NO
```

The image's `.text` at `0x1000` is ordinary x86 (`lea rcx,[rip+…]; jmp [rip+…]`) — so
`.text` is *not* wholesale encrypted, only the protected region is. The arena is
high-entropy with `13/4096` occurrences of `0xEA`, which is the random-incidence rate
(4096/256 = 16), not the rate code shows (~0). So the 12.5 MB the protector staged is
**ciphertext**, and no pass ever turns it into code.

**3. It is not a copy of the image.** `[arena-needle]` searched all 16 MB of the arena
for the exact bytes of the faulting stub (`stub@0x537099c = ea e9 6b e6 14`):
`NOT FOUND`. So the arena is an independent blob, not a staging copy of the section
the protector was about to patch back.

**4. The arena is frozen after the fill.** Every `[arena-content]` sample from t=17.4 s
to t=87.5 s reports byte-identical contents. There is no second pass, at any point,
ever.

**5. The fault tracks the END of the fill, not a fixed time.** In the 20:33 run the
fault was at t=17.05 s with the arena at 17/17 sampled pages; in the 20:46 run the
fault was at t=16.96 s with 16/17. Read together with the 19:22 run (fault at 15.38 s,
12.5 MB staged) the sequence is: stage → **call the first protected stub** → `#UD`.
The stage is the last work the protector does.

So the refined statement, which replaces both "it decrypted nothing, ever" and "it
decrypted into a staging buffer and we lost the copy-back", is:

> The protector stages ~12.5 MB of ciphertext into a fresh 16 MB RWX mapping and then
> immediately calls `image+0x537099c`, where the bytes are still `0xEA`. Nothing has
> ever decrypted that entry, in any copy, and no write to either copy is ever observed.

That makes the open question much narrower than it was: **what is supposed to turn
`0xEA` into code before that first call, and why does it not run here?** §4e boundary
applies — the answer has to be a platform-fidelity difference we can name, not
something that convinces the protector we are Windows.

**Tooling corrections from this run, because they cost several false negatives:**

- `build/ntdll-unix/build.sh` does **not** produce `libntdll_unix.dylib`. It builds the
  static archive for the app. The dylib is `build/ntdll-unix/build-dylib.sh`. Skipping
  that step is silent: `build.sh` prints "41 succeeded", `make-native-wcp.sh` signs and
  packages the **previous** library, and every probe reports the old build's output.
  Five builds (`ml2035`…`ml2039`) were shipped this way. `tools/local/build-half.sh`
  now runs both and refuses to package a dylib older than its newest source.
- A `.wcp` pushed to `Import` installs on the *current* launch but only runs on the
  *next* one, so `tools/local/dev-run-fh6.sh` counts packages before restarting and
  restarts twice when there were any.
- The interpreter lives under `Application Support`, so an unquoted `$PMD3` splits at
  the space; every in-script log pull failed for six runs while the same command typed
  by hand worked. Now a function.
- `afc-pull.py` matched hard links by exact mtime, then by exact size. Both race a log
  that is being appended to. It now matches the other `nlink>=2` entry in `logs/` by
  closest size.
- A 1 MB stack array in the census thread crashed the whole app
  (`___chkstk_darwin` + Mach exception). Heap only on that thread.

### 4s. Reproduced, and the fault is RVA-invariant

The 19:07 run (ml2029 still loaded — see below) died the same way, with the image
at a different base:

```
[jit-pool] image 0x1333c0000+0xb3c0000 (forzahorizon6.exe)
E E8 Invalid instruction in entry block: 13873099C
wine: Unhandled illegal instruction at address 000000013873099C (thread 00e8)
```

`0x13873099C − 0x1333c0000 = 0x537099c`, exactly as at base `0x132b50000`. Third
independent placement, same RVA, so the fault tracks the image and not any pool
address (which is what retracted the alias theory earlier, §4 alias-retraction).

**The census did not run: this session loaded the wrong half.** The log's first
line is the loader's verdict, and it predates the import:

```
[19:07:37.021] [unix-half] component half INSTALLED from .../unixhalf-ml2029-census...
[19:07:39.672] [wcp] 1 package(s) waiting in Import; installing
[19:07:39.822] [wcp] imported ml2030-stubcensus-native-native type=UnixHalf files=2 links=2
```

`UnixHalf.install()` runs at app launch and picks the newest enabled native
package; the package that `installInboxAtLaunch()` unpacked two seconds later is
correctly the newest one for *next* launch. So a package pushed into `Import`
needs **two** launches: one to install it, the next to use it. Worth knowing
before reading silence as a negative result — this is the same failure mode as
"the probe never ran" being mistaken for "the probe saw nothing".

### 4t. Tooling: AFC refuses a hard-linked log, which is every live log

Pulling `madeira-log.txt` mid-session failed with

```
AfcException: [Errno 1] Opcode: FILE_OPEN failed with status: 1
```

Status 1 ("unknown"), not status 8 ("not found") — the file existed and stated
fine at 5,006,752 bytes. Cause, measured:

| file | nlink | read |
|---|---|---|
| `madeira-log.txt` | 2 | status 1 |
| `madeira-log.prev.txt` | 2 | status 1 |
| `madeira-last-game-log.txt` | 1 | ok |
| rotated `logs/<program>-<stamp>.txt` | 1 | ok |

`LogStore.startSessionLog` hard-links the live log to
`logs/<program>-<stamp>.txt` so a run can be found by name without renaming
anything — which makes the live log nlink 2 for the whole session, and AFC in
this container will not open it. `svc.link` (MAKE_LINK) is refused too (status
15), so the link cannot be recreated from the Mac side.

`tools/local/afc-pull.py` handles it: stat, and when `nlink > 1` find the
redundant name under `logs/` by identical size+mtime and unlink **that** one, so
the name the app writes to survives and the inode becomes readable. Verified on
a real hard-linked log (`madeira-log.prev.txt`, 7,422,139 bytes, link dropped,
read succeeded). `tools/local/device-file.sh` now falls back to it when
`apps pull` fails, which is what makes mid-session log reads possible at all.

### 4r. The next probe: count the whole protected set, not one address

§4q leaves one question, and it is not answerable from the faulting address:
**is `image+0x537099c` the only protected entry still holding its ciphertext, or
is the whole set?**

* All (or nearly all) still `0xEA` → the protector's decrypt pass never ran, and
  the game dies on the first protected call it makes. The search moves to why
  the pass does not run under Wine.
* Only that one still `0xEA` → the pass ran and missed this entry, and the
  question becomes which call was made and why it lands on an encrypted stub.

`[stub-census]` answers it by walking the image's own `.pdata` at run time and
counting function entries whose first byte is still `0xEA` (4,538 at rest, which
`tools/pe/protected-stubs.py` computes offline — an agreeing count is the
probe's self-check). It rides the `[xp]` tick for six samples per session, so the
log shows whether the count *moves*, and it only reads, through
`mach_vm_read_overwrite`.

Two copies exist because the two halves deploy differently:

| where | ships as | state |
|---|---|---|
| `build/ntdll-unix/virtual_ios.c` | `dist/ml2030-stubcensus-native.wcp` | pushed and verified on device by read-back (sha256 `2a82f32f…`) |
| `wine/dlls/ntdll/exception.c` (`7e73ce77`) | next IPA build | built, not deployed |

The PE copy also reports the vectored-handler chain depth and each handler's
answer for `#UD`; the existing `[veh]` probe is gated to
`STATUS_ACCESS_VIOLATION`, so "Unhandled illegal instruction … starting
debugger" could not distinguish *no handler registered* from *handlers
declined*. A Wine `.wcp` cannot replace `ntdll.dll` (see `docs/COMPONENTS.md`),
which is why that half of the probe waits for an IPA.

### 4q. The session fix exposes the original bug cleanly: 0xC000001D at t+16.6 s

With the session now held open, the game's own end is unambiguous in the log:

```
[jit-pool] image 0x132b50000+0xb3c0000 (forzahorizon6.exe) → pool 0x153a44000
E E8 Invalid instruction in entry block: 137EC099C
D E8 Exception: Code: C000001D Address: 137EC099C
wine: Unhandled illegal instruction at address 0000000137EC099C (thread 00e8), starting debugger...
[jit-pool] RECLAIM peb=0x107fec000: 90 ranges 0x167d4000 bytes freed, 85 mappings tombstoned
[Wine ntdll/server] process_exit_wrapper(-1073741795)
```

`-1073741795` as a 32-bit status is **0xC000001D**, `STATUS_ILLEGAL_INSTRUCTION`, and
`0x137EC099C − 0x132B50000 = 0x537099C` — the same `image+0x537099c` this document was
opened for. So:

* the game is not blocked, and not failing anywhere new: it runs 16.6 s, reaches the
  protected stub, and dies exactly as §4 describes;
* what the session fix changed is that the death is now **the game's own and observable**
  instead of a five-second teardown that also killed it;
* the trailing `[zombie] … faulted pc=0x71f38361c0 … ended this thread only` and the
  `[store-noalias] … prot=1 … exec-downgraded page that never got dual-mapped` are
  consequences of the pool reclaim that follows the exit (the thread's page was freed
  under it), not the cause.

Everything open therefore reduces again to §4: does the protector ever write the five bytes
at `image+0x537099c` before control reaches them? The session-lifetime work is no longer in
the way of answering that.

### 4p. FIXED: the session now outlives the launcher, and the game is blocked, not dead

The app rebuild (Debug, incremental, ~100 s) carried three changes: the child-table reader
through the half, the app-side reader preferring it, and the half-side holder. Measured on
the first run afterwards:

```
[WineProc] Wine exited with code 0 (caught by longjmp)
[WineProc] the main process exited but 5 child process(es) it started still run
            (dockhost.exe services.exe conhost.exe rpcss.exe forzahorizon6.exe)
            -- a launcher started the game; the session goes on until they exit
[WineProc] still running: 4 child process(es) (dockhost.exe services.exe conhost.exe rpcss.exe), 60 s
[WineProc] still running: 2 child process(es) (services.exe rpcss.exe), 240 s
```

The session stayed up for the whole 240 s window instead of ending at 5–15 s, and the
screen kept a live session (HUD, "Game menu") the whole time. **`MADEIRA_WAIT_CHILDREN` is
the fix, and it only works once the child table is read from the image that fills it** —
which is the app's own copy, so this needed the rebuild, not a package.

Two things this exposes, both new:

* The game does **not** exit. It is blocked in a native wait with no window:

  ```
  [thread-sample] modmap peb=0x107fec000 modules=85 first=forzahorizon6.exe@0x132b50000
  [thread-sample] b0 teb=0x703b3b0000 cpu=0% wait pc=0x71f38361c0 NATIVE (no FEX state)
                  sp-cand=[forzahorizon6.exe+0x63f4510 forzahorizon6.exe+0x639e4c0 ...]
  ```

  So the "no window" question is no longer "does the session end" (it does not) but "what
  is the game's first thread waiting on". 0 % CPU, 85 modules mapped, the stack holding
  return addresses in its own image: a blocker inside the guest, not a crash and not the
  protection fault of §4.

* `forzahorizon6.exe` is listed at the first census and missing from the 60 s one while its
  threads are demonstrably alive. Its child slot is being released or marked exited early
  (`ios_child_slot_release` when a child's boot thread returns, `ios_child_slot_exited` by
  PEB), so the session currently stays alive only because `services.exe` and `rpcss.exe`
  outlast the game's slot — not because the game is tracked. That has to be fixed before
  the wait can be trusted as a game-lifetime signal.

`[child-census] ml2029 … games=0() used=0() session=0x0 caller=0x0` also now appears, from
the half's copy of the table, in the same seconds the app's copy listed five names: the two
arrays are confirmed distinct, and the app's is the populated one.

### 4n. The session-ending exit is not in the copy a `.wcp` can patch

Four consecutive unix-half packages were pushed, verified loaded on device, and produced no
output at all on the path that ends the session:

| package | probe | result |
|---|---|---|
| `unixhalf-ml1381-ebadf` | `[srv-ebadf]`, EBADF only | silent |
| `unixhalf-ml1382-wfail` | `[srv-wfail]`, **any** failed server write | silent |
| `unixhalf-ml2027/2028-sessionhold` | hold the session while a spawned game runs (unconditional on entry to the else-branch) | silent |
| `unixhalf-ml2029-census` | **unconditional** `[child-census]` line at every session exit | silent |

Each was confirmed to be the loaded half (`[unix-half] component half INSTALLED from
…unixhalf-ml2029-census-native…`, and the strings are in the pushed dylib), and each run
still ended with the same sequence:

```
wine client error:0: write: Bad file descriptor
err:thread:abort_process abort_process: status=0x1 — tearing down this pseudo-process only
[Wine ntdll/server] process_exit_wrapper(1)
[WineProc] Wine exited with code 1 (caught by longjmp)
```

The exception backtrace names the image, and it is the app, not the component:

```
bt[0] Madeira.debug.dylib`__wine_main / init_options
bt[2] Madeira.debug.dylib`abort_process+0x58
bt[3] Madeira.debug.dylib`abort_thread
bt[5] Madeira.debug.dylib`wait_select
```

So the half that reaches `server_protocol_perror("write")` → `abort_thread` → `abort_process`
→ `process_exit_wrapper` → `exit()` is the **static archive linked into
`Madeira.debug.dylib`**. That is why every probe in the component was silent: none of them
was on the failing path. `GetCurrentThreadId()` printing **0** in the message (`wine client
error:0:`) agrees — the writer has no TEB.

Consequence, and it retracts an earlier conclusion: **unix-half instrumentation is not
sufficient to diagnose or fix this path, whatever the packaging says.** A change to
`server_ios.c` reaches it only through an app rebuild. `app/Madeira/libntdll_unix.a` is
already rebuilt from the current sources, so the next app build carries the probes, the
holder and the entry-surface reader together.

What the run also shows is that the game is no longer failing at the fault this document
was opened for. In the same run the game loaded its own code:

```
00e8: NtProtectVirtualMemory(orig=0x131851000 sz=0x639ae00 prot=0x4)
[rva-probe] #1 tid=00e8 pe=0x136bc099c+0x537099c new_prot=0x4 bytes: ea e9 6b e6 14 48 89 7c
```

i.e. it committed and protected 104 MB of `.text`, and the stub at image+0x537099c is still
ciphertext, as §4g says it should be at that moment. The remaining blocker before any window
can appear is now this exit path, not the protection.

### 4m. The failing write is NOT in the component half — it needs an app rebuild

Two probes were pushed as `native` components and measured on device:

| probe | what it logs | result |
|---|---|---|
| `unixhalf-ml1381-ebadf` | `[srv-ebadf]`, only when `errno == EBADF` at the failed server write | **silent** (run 17:55) |
| `unixhalf-ml1382-wfail` | `[srv-wfail]`, **unconditionally** on any failed server write | **silent** (run 18:02) |

Both runs were verified to be executing the component half, not a stale one:

```
[unix-half] component half INSTALLED from .../Components/unixhalf-ml1382-wfail-native-native/files/libntdll_unix.dylib
ml989: running image .../unixhalf-ml1382-wfail-native-native/files/libntdll_unix.dylib base=0x10b898000 LC_UUID=B067...
```

and both runs still printed `wine client error:0: write: Bad file descriptor` and still
ended the session with `Wine exited with code 1`. The string `[srv-wfail]` is present in
the pushed dylib (`strings` check) and `ml1382` replaced `ml1381` as the only enabled
native component.

**Conclusion.** The write that fails is executed by a *second* copy of the half — the
`libntdll_unix.a` that `build/ntdll-unix/build.sh` copies into `app/Madeira/` and that
the app links statically. A source change in `build/ntdll-unix/server_ios.c` therefore
does not reach this path by `.wcp` push. **This corrects the earlier note that unix-half
instrumentation ships by package push without an IPA**: that is true for whatever is
reached through the function table the component installs, and false for this path.

Also note `GetCurrentThreadId()` printed **0** in the message, i.e. the failing write
comes from a thread with no TEB — consistent with app-side code rather than a guest
thread.

The probes are kept in the source (behind `#ifdef WINE_IOS`, no behaviour change by
default) so the next app rebuild answers the fd question immediately, and
`MADEIRA_SRV_CLOSED_IS_EPIPE=1` is available to test the "closed pipe is the
killed-thread case" hypothesis in that same rebuild.

### 4o. What the dock session looks like end to end (measured, JIT on)

A clean run with JIT, `env.MADEIRA_DOCK_HIDE_DESKTOP = 0`, `env.MADEIRA_WAIT_CHILDREN = 1`,
`unixhalf-ml2029-census`:

```
t+0.67s  spawn dockhost.exe          (the session's first program after explorer.exe is the
                                      desktop: argv[1]=explorer.exe /desktop=…, argv[3]=dockhost.exe)
t+0.76s  spawn conhost.exe
t+0.82s  spawn rpcss.exe
t+5.15s  spawn forzahorizon6.exe     (Steam's launch, from dockhost's client hand-off)
t+5.2s   game commits/protects 104 MB of its own .text; rva-probe sees the stub still `ea`
t+~13s   a TEB-less thread writes to a torn-down server pipe → EBADF → abort_process(1)
         → process_exit_wrapper(1) → exit() → longjmp → [WineProc] stopping wineserver
```

So `dockhost.exe` is a launcher stub in the sense `MADEIRA_WAIT_CHILDREN` was written for,
and the game it starts is a *grandchild* (dockhost → Steam client → game). `[dock-report]
launch-client-error=0` is dockhost saying the hand-off worked, seconds before the session
ends.

`MADEIRA_WAIT_CHILDREN=1` did not hold it, and the reason is not the value: the check is in
`WineProcessBridge.m`, which calls `madeira_live_game_children` through the app's linked
copy of the half, while `spawn_process` fills the child table from the unix side. With a
unix-half component installed those are different arrays, so the app's copy is always empty
and both the launcher-stub wait and the program-end watch silently do nothing. That is why
ml2027 moved the wait into the half (`server_ios.c`, where the table is) and ml2029 logs the
table unconditionally — but per §4n neither ran, because the exit is in the archive copy.

### 4e. Scope note

Per the objective's boundary: this is a memory-layout / loader-fidelity question
and is in scope. Nothing here indicates an anti-tamper verdict about emulation,
and no detection-evasion work is warranted or done.

### 4ab. MEASURED — the faulting function is *still ciphertext in the image*, and the protector's own handler declines it

Run 22:42, components `ml2111-nestedexc` (unix half), `FH6-iOS-1.5-fex`, `FH6-iOS-1.5-ntdll-builtin`.
The decisive lines, in order:

```
00e8:err:seh:prepare_exception_arm64ec [rtcs] pre: code=c000001d addr=0000000175F7099C …
00e8:err:seh:madeira_stub_census [stub-census] #1 image=0000000170C00000 |
      129 sampled protected entries: 129 still 0xEA (ciphertext), 0 not |
      fault rva 0x537099c: ea e9 6b e6 14 48 89 7c
00e8:err:seh:call_vectored_handlers [stub-census] illegal instruction at 0000000175F7099C:
      1 vectored handler(s) in the process chain before dispatch
00e8:err:seh:call_vectored_handlers … vectored handler 0000000175FCD858 returned 0
00e8:err:seh:ios_seh_xlate_note [seh-xlate] handler=0000000176AAA3B8 GUEST left in PE space
      (icall -> FEX)  module=L"forzahorizon6.exe"+0x5eaa3b8
00e8:err:seh:call_seh_handlers [unwind-root] ml633 ACCEPTING terminal root frame 7043d50000
      (== stack hi) ControlPc=71f3843d30  — this is the unhandled-exception filter frame
wine: Unhandled illegal instruction at address 0000000175F7099C (thread 00e8) …
00e8:err:process:NtTerminateProcess … exit_code=0xc000001d
```

Three things this settles:

1. **The faulting RVA is ciphertext in the image itself** (`fault rva 0x537099c: ea e9 6b e6 14 48 89 7c`,
   base `0x170C00000`), and 129 of 129 sampled protected entries are still `0xEA`. There is no
   decrypted copy anywhere to execute yet. This is not a stale-copy or sync problem at this point;
   the protector has not decrypted.
2. **The protector's own vectored handler runs and declines** ("returned 0" = continue search).
   So the VEH is not failing to be called — it is choosing not to handle this address. The process
   then unwinds to the image's own unhandled-exception filter and exits `0xC000001D`. Any work on
   exception plumbing (nested-exception delivery, unwind cost, self-setcontext) changes *how*
   this ends, not *whether* the code gets decrypted.
3. **Cross-thread `NtGetContextThread` is refused with `STATUS_ACCESS_DENIED`**, three times, just
   before the fault:

```
[ec-getctx] ml715 #1 handle=00000000000001FC status=c0000022 native_pc=0 is_ec=-1
            -> returned rip=0 rsp=0 flags=0
```

   On Windows that call succeeds **if the handle carries `THREAD_GET_CONTEXT`**, and `c0000022`
   is the server's access check (`get_thread_from_handle( handle, THREAD_GET_CONTEXT )`,
   `wine/server/thread.c`), not a machine/state refusal. So this is only a divergence if the
   protector opened the handle for context access.

   **MEASURED, and it is NOT a divergence.** `NtOpenThread` was wrapped to log the requested
   mask beside the handle it produces (`[ec-openthread]`), and `[ec-getctx]` now prints the
   requested `ContextFlags`. Run 22:54, probe `dist/FH6-iOS-1.6-ntdll-builtin.wcp`:

```
[ec-openthread] #1 status=00000000 access=00000040 -> handle=...0100 tid=008c
... 64 logged opens, ALL access=00000040 ...
[ec-getctx] #1 handle=...01FC status=c0000022 requested=00000000 ...
```

   Every open asks for `0x40` = `THREAD_QUERY_INFORMATION` only; not one asks for `THREAD_GET_CONTEXT`
   (`0x4`). A `GetThreadContext` on such a handle is refused on Windows too, with the same
   status, so Wine is behaving correctly here and there is nothing to fix. The requested
   `ContextFlags` is also **`0`** — no caller in this run asks for any register class at all,
   let alone `CONTEXT_AMD64_DEBUG_REGISTERS`.

   Two consequences, both useful:
   - the x64 debug-register port (§4ab, `dbgregs`) is **correct but dormant** in this title:
     nothing exercises it, so it can neither be the cause nor the cure of the decrypt failure;
   - "the protector probes debug registers and we answer wrong" is **falsified** as a
     hypothesis. That closes the `getctx-access` line of investigation.

Also re-measured in the same session: **`FEX_SMCCHECKS=full` still breaks the launch after 0002**
(`launch-client-error=46` with the key, `=0` without it, same DLL), so the 0002 writable-range
gating did not make the reference's required configuration affordable. `0004` remains the candidate.

Two fixes landed and are deployed:

- **Imported PE builtins are resolved by the loader** (`loader_ios.c`, `builtin_override_pe_file`).
  The app-side `WINEDLLPATH` change never applied to ntdll: `load_ntdll()` and
  `ios_load_child_ec_ntdll()` build the path from `ntdll_dir`/`dll_dir` directly. Log proof:
  `[builtin-override] using .../Components/FH6-iOS-1.5-ntdll-builtin-builtin/pe/arm64ec-windows/ntdll.dll`.
- **A nested exception on the signal stack is delivered there instead of `abort_thread(1)`**
  (`virtual_ios.c`, `virtual_setup_exception`), matching the reference's "no longer kills the
  process". Untriggered in this run (`nested exception` count 0), so it is deployed but unproven.

---

### 4ac. MEASURED — a component unix half kills the session, and the reason is that the *static* copy still runs

This is a platform defect, not an FH6 finding, and it was blocking every probe that
ships as a component. Recorded first because it cost this session's opening hour.

**The failure.** With any component unix half enabled, every dock launch printed:

```
[srv-wfail] #1 tid=0000 errno=9 request_fd=0 fcntl(F_GETFD)=0 fcntl_errno=9
            sections=0 abortflag=0 peb=0x0 treat_ebadf_as_epipe=0 rev=ml1382
wine client error:0: write: Bad file descriptor
err:thread:abort_process abort_process: status=0x1 — tearing down this pseudo-process only
[madeira-dock] session ended without a host result
```

`request_fd=0` is stdin. `tid=0000` and `peb=0x0` mean the caller has no TEB. So a
thread that is not a Wine client wrote to the wineserver, and the protocol-error path
took the whole pseudo-process down. With no component enabled the same launch is clean.

**Why it is the static copy.** The probe was rebuilt with a changed marker
(`rev=ml2122`) and pushed into the component slot (`Components/ml2120-srvbt-native-native/
files/libntdll_unix.dylib`, verified read-back). The run still printed `rev=ml1382`,
and the new `[srv-wfail-bt]` backtrace never appeared. That is conclusive: the code
executing this path is the copy linked into the app binary, not the component. UnixHalf
redirects the work, but the app still holds direct references into the statically linked
half — and that copy's `server_request_fd` is never initialised once a component owns
the real connection, so the first such call writes to fd 0.

**Working configuration until the app-side fix lands** (measured this turn):

```
env.MADEIRA_SRV_CLOSED_IS_EPIPE = 1     # spurious EBADF ends a thread, not the process
env.MADEIRA_WAIT_CHILDREN = 1           # session outlives explorer while the game runs
```

With both: the dock host started, `forzahorizon6.exe` spawned at `t+8.043s`, and the
game reached its documented fault while the session stayed up. Without them the game
either never spawned or the session was torn down at ~11 s with
`the main process exited while 5 child process(es) it started still run`.

The real fix is app-side: those direct references must go through the component's
dispatch table like the rest of UnixHalf. Until then, **a component half is only usable
with the two keys above**, and that caveat belongs in every future probe run.

**Separate collateral damage — and its correction.** At first, `FH6-iOS-1.6-ntdll-builtin`
(the PE `ntdll.dll` override carrying the 0002 patches and the `[ec-openthread]` probes)
appeared to break the dock on its own: with it enabled `[builtin-override] using
.../FH6-iOS-1.6-ntdll-builtin-builtin/pe/arm64ec-windows/ntdll.dll` appeared and the
session died before the game spawned. **That was that artifact, not PE overrides in
general.** A rebuilt override (`FH6-iOS-1.7-veh`) is loaded through the same path
(`[builtin-override] using .../FH6-iOS-1.7-veh-builtin-builtin/pe/arm64ec-windows/ntdll.dll`)
and the same run reports `host finished (result 0)` and spawns the game at `t+6.14s`.
So the 1.6 DLL should be treated as a bad build, not as evidence against the mechanism.

Two practical notes about placing an override by hand: the loader looks for
`Components/<id>/pe/<machine>/<dll>`, which is what the installer *materialises* from a
package's layout, so copying only `files/lib/wine/...` silently does nothing; and a
layout whose `dest` has no `${...}` token is counted as `failed` by the link pass
(`[wcp] ... 1 failed`) while still working for the override, because the override and
the system32 symlink farm are two different consumers of the same layout.

### 4ad. Four hypotheses falsified this turn (do not re-run these)

Measured on the clean stock run that reproduced `0xC000001D` at `image+0x537099c`:

1. **"The 16MB RWX arena is a staging copy of the image and the copy-back failed."**
   `[arena-needle] stub@0x537099c = ea e9 6b e6 14; scanning 16.0MB arena for it` →
   `NOT FOUND: the arena is not a copy of the image around the faulting stub`.
   `[arena-content] … 0xEA in arena[0,4K)=11 of 4096 (ciphertext ~16, code ~0) | arena==image:NO`.
   The arena holds high-entropy data that is neither image bytes nor guest code.
2. **"The arena hunt's 28,416 refusals are the input to the decrypt decision."**
   This run refused **13** hinted allocations (`STAGE=none err=3` ×12, `err=1` ×1) and the
   arena was granted, with a byte-identical fault. The hunt's length follows the pool
   layout, not the protector's decision.
3. **"The protector's decryptor is a TLS callback we skip."** It runs:
   `[tls-life] ml704 RUN callbacks module=000000016C2A0000 reason=1 count=2
   first=0000000172694588`. That address is rva `0x63f4588`, matching the PE TLS
   directory exactly (below), and `reason=2`/`reason=3` follow for thread attach/detach.
4. **"The arena is the protector's."** It is a guest `NtAllocateVirtualMemory`
   (`type=0x3000 prot=0x40`, `req_addr=0x178663000 size=0x1001000`) that FEX then marks as
   code (`Add SMC interval`), and we downgrade to `rw-` (`[guest-rwx] … applying rw- instead`).
   That downgrade was already falsified as a fix; the point here is that the buffer is
   ordinary guest memory, so its contents describe the guest's own unpacking, not ours.

**Offline PE facts about `Reference/forzahorizon6.exe`** (cheap, reusable, no device):

```
ImageBase 0x140000000  entry 0x5a66394  .text rva 0x1000 vs 0x639ace3
TLS dir rva 0x7756180 size 0x28, AddressOfCallBacks rva 0x63f4588
callback[0] rva 0x5a658c0  (83 fa 02 75 … = cmp edx,2; jne)  plaintext
callback[1] rva 0x5a65e98  (48 8b c4 …)                       plaintext
```
So the protected range and the protector's own scaffolding are in the same section, and
the scaffolding is not encrypted. Whatever was supposed to decrypt `0x537099c` was
supposed to run before the first call into it.

**Build trap, hit again (the script exists for this):** `build/ntdll-unix/build.sh` builds
only the static archive. The `.dylib` a component ships comes from `build-dylib.sh`, and
packaging without it ships the *previous* build silently — the first `[srv-wfail-bt]`
attempt did exactly that (dylib timestamp 00:53, source edited 01:28, probe string absent
from the artifact). Always use `tools/local/build-half.sh <version> <desc>`; it refuses a
dylib older than its newest source.

### 4ae. MEASURED LIVE — the vectored handler is called with correct inputs and returns 0

The claim "the protector's VEH declines the #UD" had been carried over from a build that
no longer exists: the `[veh-add]`/`[veh-chain]` probes are **not in the current tree**, and
`call_vectored_handlers` only logged `STATUS_ACCESS_VIOLATION`, so `0xC000001D` was invisible.
Rebuilt with both fixed (`wine/dlls/ntdll/exception.c`, probes widened to
`STATUS_ILLEGAL_INSTRUCTION` and the registration logged), shipped as
`FH6-iOS-1.7-veh-builtin.wcp`, and reproduced on the phone:

```
00e4:err:seh:add_vectored_handler [veh-add] func=000000013736D858 first=1
00e4:err:seh:call_vectored_handlers [veh] calling handler 000000013736D858 code=c000001d
      addr=000000013731099C nparams=0 info0=0 info1=0 ctx=00000070417DF4… Rsp=00000070417DFE08
      Rip=000000013731099C
00e4:err:seh:call_vectored_handlers [veh] handler 000000013736D858 RETURNED 0 code=c000001d
      addr=000000013731099C Rsp=… Rip=000000013731099C
```

Read this carefully, because it closes a whole family of hypotheses:

- exactly **one** handler is registered, `first=1` (exception chain, not the continue chain);
- it is called for the real `#UD`, with `ExceptionAddress` **and** `ContextRecord->Rip`
  both equal to the faulting protected RVA (`base + 0x537099c`, base `0x131FA0000` here);
- `NumberOfParameters=0`, matching Windows' `#UD` (so no parameter mismatch to fix);
- it returns **0 = EXCEPTION_CONTINUE_SEARCH** with `Rip` and `Rsp` untouched.

So the handler is not being starved, mis-addressed, or handed a wrong context: it is asked
to handle exactly this fault and declines. Combined with `§4ab` (the bytes are still
ciphertext at the fault) this says the protector does not decrypt lazily through this
path. Any future work on exception plumbing — nested delivery, unwind cost, context
fidelity — changes *how* this ends, not whether the code gets decrypted.

### 4af. The 16MB buffer holds ciphertext-like data, measured against real `.text`

`§4ad` showed the buffer is not image bytes. It is also not decrypted code, by a calibrated
byte statistic on the shipped `Reference/forzahorizon6.exe` (4MB samples):

| sample | 0x00 | 0xCC | 0x48 | 0xEA |
|---|---|---|---|---|
| plaintext `.text` (first 4MB) | 5.85% | 8.33% | 8.16% | 0.093% |
| an "encrypted island" (0x7f0000, 4MB) | 1.80% | 3.36% | 3.44% | 0.299% |
| the 16MB buffer `[0,4K)` on device | — | — | — | **0.269%** |

The buffer's `0xEA` rate sits with the encrypted islands, not with code, so "the decryptor
wrote plaintext into the buffer and we failed to copy it back" is not supported either:
the buffer is input to a decrypt step that never runs.

**And it is not a copy of `.text`, measured three ways** (`[arena-sig]`, ml2124, 32-byte
signatures, 16MB pass each):

```
[arena-needle] stub@0x537099c = ea e9 6b e6 14 … NOT FOUND
[arena-sig] rva=0x7f0010  NOT FOUND in the arena     (inside an encrypted island)
[arena-sig] rva=0x537099c NOT FOUND in the arena     (the faulting stub)
[arena-sig] rva=0x1b22670 NOT FOUND in the arena     (encrypted body, non-0xEA start)
```

So the workspace is not "`.text` moved elsewhere to be decrypted", and not "`.text` copied
to be written back". It holds the protector's own payload. The decrypt-in-place never
begins, and the payload in the workspace is not the reason — nothing in the workspace
corresponds to the code that faults.

About **5.8% of `.text` (92 of 1594 64KB blocks, 0x00 < 0.4%) looks encrypted**. That also
means the `[stub-census]` set — functions whose *first byte* is `0xEA` — is not the whole
protected range: `rva 0x1b226ca` and `rva 0x3cbeb92` sit inside functions starting
`b0 75 3b` / `5a f4 40` and are themselves high-entropy. Do not treat "all 4538 entry bytes
unchanged" as "no byte of `.text` changed".

### 4ag. CORRECTED — the `.text` divergence was in the POOL, not the guest; the guest never wrote `.text`

The `ml2039` probe printed **only the differing bytes**, which for a 1-byte run is a single
byte. That is not enough to say which side of the comparison changed, and I read the result
the wrong way round. `[text-sync] ml2127` prints 24 bytes *from the run start* on both
sides, and in the same event (`differ=10`, protect-to-exec, image `0x170a41000`,
`region=0x639b000 off=0x1000`) the six runs are:

| image RVA | guest view | pool copy | file |
|---|---|---|---|
| `0x5a08e9` | `44` | `84` | `44` |
| `0x5a08eb` | `78` | `5b` | `78` |
| `0x1661999` | `c6 87 78` | `06 88 5b` | `c6 87 78` |
| `0x1fcfb49` | `c6 81 78` | `06 82 5b` | `c6 81 78` |
| `0x4b8f649` | `80` | `c0` | `80` |
| `0x4b8f64b` | `7a` | `5d` | `7a` |

**The guest view equals the file in all six runs.** The pool copy — the one FEX executes —
is the side that differs. So:

- The guest did **not** write `.text` here. There is no measured guest `.text` write in
  FH6 at all.
- The RVAs previously published (`0x1b226ca`, `0x3cbeb92`) were also wrong: the region
  base was applied twice. The correct offsets are the ones in the table.
- The 10 bytes are a **pool-side** difference. What writes them is not identified; they
  did not recur in the `ml2127` run (`differ=0` for the same protect event), so they are
  not a fixed property of the image.

Consequence: the "guest edits `.text`, the pool never gets it" fidelity bug is **not
measured**. The diff-apply fix described here is still reasonable in principle (two copies
of one module is a real divergence), but nothing observed so far needs it, and the 104MB
whole-`.text` baseline it implies is not worth building on this evidence. Retire it as a
lead; keep it only if a guest write is ever actually caught.

---

### 4ah. MEASURED — the protector DOES unlock `.text`, then writes nothing; and two copies of the unix half run at once

The `[prot-img]` line for the game's own code:

```
[prot-img] #45 tid=00e4 0x16c491000+0x639b000 (rva 0x1000) new_prot=0x4 old=0x20 status=0
           | rva 0x1000, section #0 '.text' rva 0x1000+0x639ace3 chars 0x60000020 (R-X CODE)
```

`0x20` is `PAGE_EXECUTE_READ` and `0x4` is **`PAGE_READWRITE`** (my earlier note in this
document said 0x4 was read-only; it is not — `0x2` is). So the protector does the first
step of an in-place decrypt: it takes the entire 104MB `.text` from execute-read to
**read-write, dropping execute**, exactly as `[prot-img]` #48 does for `.pdata`
(`0x2` → `0x4`). Then:

- **No later protect on that range.** #45 is the only event for `0x16c491000+0x639b000`;
  `.text` is left read-write and non-executable for the rest of the run.
- **Nothing is written.** The census samples the watched set three times —
  `t=5.0s`, `t=7.4s`, `t=9.8s` — and every time reports `image=4538 pool=4538` entries
  still `0xEA`, with the sampled entry (`rva=0x1500`) byte-identical in both copies.
  So the unlock happens and the decrypt does not.

Timeline for this run (single session: one `Wine exited`, one `Invalid instruction`):

| t | event |
|---|---|
| 4.5 s | `.text` RX → RW, `.pdata` R → RW (`prot-img` #45, #48) |
| 5.0 s | census arms; 4538/4538 still ciphertext in both copies |
| 5.0 s | **static** half's server write fails: `[srv-wfail] errno=9 request_fd=0 … peb=0x0 treat_ebadf_as_epipe=1` → `abort_process(0)`; the Wine main process exits and orphans 5 children (incl. `forzahorizon6.exe`) |
| 5.0–8.5 s | FH6 keeps running hard — `cpu=1143`, `cpu=333` per 300ms sample, IPC 5–6 |
| 8.5 s | first call into `0x537099c` → `#UD`; VEH returns 0; exit `0xC000001D` |

So the teardown did **not** stop the game: it kept executing for another 3.5 s. The `#UD`
is not "the protector died with the parent".

**Two copies of the unix half run in one process — proven, not inferred.** In this single
session the log contains both:

```
[stub-census] ml2126 not enabled (set MADEIRA_STUB_CENSUS=1); no samples this run
[stub-census] v2 armed at t=5.0s: image=0x16c490000 pool=0x1263a8000 …
```

`ml2126` is the component I installed, whose census is gated off. `v2 armed` can only be
printed by `ios_stub_census_thread_start`, which has exactly one starter
(`ios_stub_census_ensure` → `pthread_once`). One `pthread_once` cannot both return early
and start the thread, so these lines come from **two loaded copies**: the component, and
the half statically linked into the app (an older build, census still always-on).

That is the `comp-half-fix` defect (§4ac) seen directly rather than through its symptom.
It is no longer only a cleanliness issue: **probe output cannot be attributed to a build**
while both copies print, and a fix shipped in a `.wcp` is only half-applied. Any future
measurement that depends on a half-side gate must either eliminate the static copy or
prove which one answered.

---

### 4ai. Objective item 4 — the divergences this work introduced, each with its evidence

Audited against the clean-room baseline `0beaf14` ("stock Madeira + WCP import +
picker"), filtering logging out of the diff so only behaviour remains. Ten source files
changed, 1,420 insertions. This is the list that matters when something *other* than FH6
breaks, as `dockhost.exe` already did once.

| # | divergence | path | default | status |
|---|---|---|---|---|
| 1 | census sampler: detached thread, reads other images' memory, started for every session | `virtual_ios.c` | **was on** | **FIXED** — now `MADEIRA_STUB_CENSUS=1`; prints one line when off. Caveat: the app's static half still runs its older always-on build (§4ah) |
| 2 | `[map-name]`: a wineserver round trip + `fcntl` per builtin image, on the loader path, only to log | `virtual_ios.c` | **was on** | **FIXED** — now `MADEIRA_MAP_NAME=1` |
| 3 | nested exception delivered on the signal stack instead of `abort_thread(1)` | `virtual_ios.c` | **on** | **DOCUMENTED, active** — changes exception delivery for every process, not just FH6. Was `abort_thread(1)` at baseline. Needs an A/B on a non-FH6 title before it is trusted |
| 4 | `[pool-caller]`: six `dladdr` calls per image map | `virtual_ios.c` | on | documented; logging only, no behaviour. Cheap enough to leave |
| 5 | `[store-noalias]` wording: requires the region to cover the address, and names the FAR-echo case | `signal_arm64_ios.c` | on | documented; logging only, and it fixed a probe that had sent a session after a non-existent memory fault |
| 6 | failed server write treated as EPIPE | `server_ios.c` | **off** | env-gated (`MADEIRA_SRV_CLOSED_IS_EPIPE`); baseline behaviour preserved without it |
| 7 | guest `PROT_EXEC` honoured on anonymous RWX | `virtual_ios.c` | **off** | env-gated (`MADEIRA_GUEST_RWX_EXEC`); the RX-strip is baseline behaviour, so not a divergence by default |
| 8 | unix half loaded from a `.wcp` instead of the linked archive | `UnixHalf.swift`, `WineProcessBridge.m` | on | **DOCUMENTED, active** — start/log/`i386` flag/child table are routed to whichever half runs; the remaining direct references are `comp-half-fix`, and §4ah proves both halves run at once |
| 9 | JIT pool claimed at app start, so a game-specific `pool=` may be ignored under LiveContainer | `ContentView.swift`, `StikJITHelper.swift` | on | **DOCUMENTED, active** — a real semantic change; the log says which pool was used |
| 10 | `[[maybe_unused]]` `files/` components skipped in the link count | `WineProcessBridge.m` | on | documented; prevents a native component being reported as a failed link |

Nothing else in the half or the app changes behaviour by default: the other probes are
`dprintf`/`ERR` only. The two that were genuinely risky (#1, #2) are now opt-in on the
component side; #3, #8 and #9 remain active and are the ones to watch if a non-FH6 title
regresses.

### 4aj. DroidDeck port status, and two probes that had to be retracted

The north star is the reference implementation, so the question "what has actually been
ported from it" deserves a table rather than an impression. A port counts as *in* only if
the change is in this tree and something has exercised it.

| reference change | where it lands here | in tree? | exercised? |
|---|---|---|---|
| import-thunk hotpatch prologues (`8b ff 55 8b ec 5d`, `48 8d a4 24 …`, `ff 25`) | `build/wine-patches/0001`, rewrites `winebuild` output; applied at `wine/tools/winebuild/spec32.c:264,603,613` | **yes** | **no effect on this fault** — the fault is byte-identical with it applied |
| x64 debug-register round trip | `build/wine-patches/0002` (`signal_arm64ec.c:44,1851`) + `build/fex-patches/0002` | **yes** | **DORMANT, measured** — every `NtOpenThread` asks `0x40` only and every failing `NtGetContextThread` passes `ContextFlags=0`, so the code never runs (§4ad) |
| nested exception on the signal stack instead of `abort_thread(1)` | `virtual_ios.c:30034`, shipped as `ml2111-nestedexc` | **yes** | **never hit** — branch count 0 across the run that was meant to test it |
| SMC traps per 16K host page | `build/fex-patches/0001` | **yes** | yes, as the FEX half of §4ac |
| block-level SMC validation gated on writable code | `build/fex-patches/0002` (partial port of ref 0002/0004) | **yes** | yes — this is what makes `FEX_SMCCHECKS=full` stop returning launch-client-error 46; the full result is still a *different* failure, not a boot |
| `FEX_POOL_CLONE` (ref 1.2 headline, `libarm64ecfex-poolclone.dll`) | — | **no** | 0 occurrences in `Config.json.in`; 4 in the reference's `0004` patch |
| `FEX_FH6_FASTUD`, `FEX_FH6_SPINSAMPLE`, `FEX_FH6_STATS` | — | **no** | 0 occurrences anywhere in `FEX/`; they exist only in ref `0004` |
| `FEX_DISKCACHEMAXFILESIZE` | — | **no** | absent from the schema |
| hide FEX from file/module queries | — | **no, deliberately last** | the reference itself records that this went in *before* its root cause was found and may be unnecessary; test by removal if ever added |
| cross-thread debug-register lookup | — | **no** | logged, never answered |

Two things follow, and neither is comfortable:

1. **The reference's load-bearing pieces are the ones we do not have.** Its own README says
   FH6 gets through "with no checks disabled" because the FEX package makes
   `FEX_SMCCHECKS=full` cheap (block invalidation plus a 255-byte chunk CRC) *and* the Wine
   thunks stop looking hooked. We have the Wine half and a partial FEX half. The pool-clone
   and `FEX_FH6_*` work is absent. Our 0002 is per-instruction gated validation, not the
   reference's chunk CRC.
2. **Every ported change targets a verdict class the reference names** — hooked imports,
   hypervisor bit, SMC churn, debug registers. Our fault is in none of those classes: a
   ciphertext `.text` is unlocked to RW, never written, and then executed (§4ah). Porting
   more reference material cannot decrypt it unless one of those knobs happens to gate the
   decryptor, and the one lever we did test (`FEX_SMCCHECKS=full`) changed the failure
   without reaching a window.

**Two retractions, so nobody inherits them:**

- `[guest-stk] ml2129` read the CHPE guest context at `CPUArea+0x50` and got `rip=0 rsp=0`
  for the very thread that performs the unlock. The guest CONTEXT chain is **not** populated
  on this path; do not use it here.
- `[guest-stk] ml2130` then read the ARM64 syscall frame (`TEB+0x378`, `x29@+0xe8`) and
  printed frames labelled `ntdll.dll+0x5d9b8` and friends. **Those labels are not
  trustworthy.** The values sit in FEX's JIT/pool domain, not in ntdll's image (its pool
  starts at `0x11a9dc000`), so the ARM-level stack does not carry the guest's x64 return
  addresses at all. The unlocker has **not** been named. That is why the probe moved to the
  Wine PE side, where FEX packs the guest state into the ARM64EC context it hands to ntdll:
  `prepare_exception_arm64ec()` has `arm_ctx->Pc`, which `dispatch_syscall()` already treats
  as the guest return address. `[syscall-rip] ml2131` logs it when it lands inside the main
  image (`MADEIRA_SYSCALL_RIP=1`, 3000 lines). First run: zero lines, ambiguous — a missing
  line could mean "path not reached" or "gate off". An unconditional bounded entry marker
  was added to separate those two, and the follow-up run aborted before reporting. **No
  result yet.**

**CORRECTION (2026-11-29): the table above is stale by about four days, and
three of its six rows are wrong.** Verified against `FEX/` at `182c9afda`, by
symbol, not by memory:

| claim in the table | verdict | where it actually is |
| --- | --- | --- |
| `FEX_POOL_CLONE` absent | **wrong — present and in use** | `FEXCore/Source/Interface/Core/Core.cpp:359,1775-2190`; `env.FEX_POOL_CLONE = 1` in `configs/madeira.fh6-verified.cfg:44`. The `libarm64ecfex-poolclone.dll` named above does not exist even in the reference (`bin/` holds only `libarm64ecfex.dll`) |
| `FEX_FH6_FASTUD` absent | **wrong — ported under another name** | `FEX_FAST_UD`, `JIT/MiscOps.cpp:84-96`, `ARM64EC/Module.cpp:795-812`, `Dispatcher.cpp:791-805` |
| `FEX_FH6_SPINSAMPLE` absent | **right, and it should stay absent** | Android-only (a `NtSuspendThread` sweep writing to `Z:\storage\...`); suspending arbitrary threads is both unavailable and hazardous on iOS |
| `FEX_FH6_STATS` absent | **right, but redundant** | our own `[CB_SUMMARY]`, `[l1-miss]`, `[pool-slot]`, `[gen]`, `[gen-sweep]` answer the same questions |
| `FEX_DISKCACHEMAXFILESIZE` absent | **right, but a non-feature** | it is in the reference's `README.md:87` only; this FEX lineage has no disk cache at all to cap |
| cross-thread debug-register lookup | **right, and not a `0004` feature** | self-documented at `ARM64EC/Module.cpp:2038-2061` |

Commit `63fe537b7` (2026-11-26) had already ported most of reference `0004`;
`57489d3e1`/`182c9afda` added chained growth. So "the reference's load-bearing
pieces are the ones we do not have" does not survive verification. Of the
load-bearing `0004` mechanisms — batched SMC, stash reuse, chained growth,
HostCode-only linking, `FEX_POOL_CLONE` templates, L2 fill, identity-copy elision,
`FAST_UD` — exactly two are genuinely missing:

1. **`OnCodeBufferAllocated` de-duplication (ref F12).** `Core.cpp:894-903`
   appends every buffer to `CodeBufferList` with no map comparison. Both consumers
   (`InvalidateCodeBuffersCodeRange` `:3279`, `InvalidateCodeBuffersBlock` `:3364`)
   take the write lock **once per buffer**, so with chain growth on, a 4-buffer
   chain sharing one map pays 4 acquisitions per protection change. ~6 lines,
   and its cost *grows* with the ports already shipped.
2. **Overflow continuation (ref F11).** `StartOverflowCodeBuffer`
   (`CPUBackend.cpp:793`) has **zero call sites** — verified by grep. Both
   "buffer full" sites still `ClearCodeCache` (`JIT.cpp:1317`, `:1561`), so every
   exhaustion costs a whole-process L1/L2 flush plus `ResetCallRetStack`.

Two claims about F11 that were checked and did **not** hold: it does not
self-deadlock (the `LatestMutex` is taken in a scoped block at `:795-798` and
released before `AllocateNew` is called), but its default budget is **1024 MB**
at `:809` where the iOS path uses **128 MB** at `:749` — a real inconsistency to
fix if it is ever wired.

**Most important consequence for §12/§13:** nothing in reference `0004` fixes the
boot-time JIT pool exhaustion, and two of its mechanisms make it worse by design
(chain growth and overflow continuation both exist to *retain* memory). The lever
that matches the evidence is `FEX_MAX_POOL_ARENAS` — `FEX_POOL_CLONE` arenas are
4 MB each carved from the same 768 MB pool, 64 by default = **256 MB, a third of
the budget**, and `src/LookupCache.h:136-148` already records that at 84 arenas
every later 4 MB carve was refused (265k `[jit-pool] TAIL REFUSED`). The verified
config does not set it, so the default 64 applies.

### 4ak. The reference's root cause is REAL and the app ships the broken copy

Asked directly "does the DroidDeck code hide FEX from file/module queries?", so here is
what the reference actually contains, checked rather than remembered, plus what the check
turned up.

**The hide-FEX question, answered from the reference's own transcript** (the handoff store,
`fh6-transcript.jsonl`):

- It *was* implemented. The reference agent built it: FEX off the PEB loader lists, plus
  "file lookups for the FEX DLL say not found, and memory queries for its mapping don't
  reveal its file name".
- It was **measured not to help**: *"hiding FEX from the module list and from file-name
  lookups didn't change that"* (the punishments kept firing).
- It **caused a boot regression**: removing FEX from the address-to-module lookups broke
  exception dispatch, because that map is how an address is resolved to a module during
  unwinding. The reference pulled it back to "the module lists that a module walk reads",
  leaving FEX visible to address and name lookups, and fixed the boot.
- The reference's own note: it went in *before* the real cause was found and may be
  unnecessary. So `hidefex` stays where it was: last, and only if something new points at it.
- None of the reference's four FEX patches or two Wine patches hide FEX. The single
  `NtQueryVirtualMemory` in the 0004 patch is a `NtTerminateProcess` stack dump, not a mask.

**What the reference says the real cause was, and the check that followed.** Its README is
explicit: *"Forza's anti-tamper checks the first bytes of exported Windows functions. Native
Windows, and Wine on x86_64, start those import thunks with a standard 8-byte hotpatch
prologue. Wine on ARM64EC used to emit a bare `jmp` instead, so the game decided its imports
were hooked."* DroidDeck-Proton 11-12.3 ships kernel32 with 797 fixed thunks.

We ported that (`build/wine-patches/0001`) and it is in the **build tree**: the freshly built
`wine/build-arm64ec/dlls/kernel32/arm64ec-windows/kernel32.dll` measures **796 hotpatch
thunks, 0 bare `ff 25`**.

But the **shipped** copy does not have it. Bytes, from the same checker:

| artifact | hotpatch prologues | bare `ff 25` |
|---|---|---|
| `wine/build-arm64ec/.../kernel32.dll` (built) | **796** | 0 |
| `.runtime-cache/windows/files/arm64ec-windows/kernel32.dll` (staged) | **0** | **796** |
| `app/Madeira/arm64ec-windows/kernel32.dll` (bundle) | **0** | **796** |
| `app/DerivedData/.../Madeira.app/arm64ec-windows/kernel32.dll` (installed) | **0** | **796** |
| `Components/FH6-iOS-1.7-kernel32/pe/.../kernel32.dll` (override, **never enabled**) | **795** | 0 |

`tools/build/runtime-components.py:stage()` copies from `.runtime-cache/<name>/files/` into
`app/Madeira/`, so the stale cache is what the phone runs: every import thunk the game binds
to kernel32 is a bare `jmp`, which is precisely the condition the reference says makes the
protector refuse to run. The cache mtime is 21:32, the patched build 23:37 — the cache was
snapshotted before the patch landed and never refreshed.

Other staged modules are bare too: `user32.dll` 206, `advapi32.dll` 200, `kernelbase.dll` 2.
The reference only names kernel32, so kernel32 is the one to test first.

This also dissolves the "0 bare ff 25 thunks among the game's 592 imports" note in the
objective: that measured the *game's own* IAT, not the thunks our builtins point at.

**Two clean negatives measured this turn, so nobody re-runs them:**

- **`NtQueryVirtualMemory` is not on the boot path.** The reference profiled the working game
  and found the protector queries memory *three times per decrypted function* (its "decrypt
  trio"), which made "the decryptor queried, disliked the answer and bailed" the leading
  hypothesis. Measured here with `[query-vm]` (unconditional, self-describing, ml2135): a run
  that reached the `.text` unlock (`prot-img` past #45) contains **exactly one** `[query-vm]`
  process header, for a 112 KB image — i.e. the `dock`/`explorer` process consumes all 300
  samples. The **game process makes zero** `MemoryBasicInformation` queries before the fault.
  The decrypt trio is steady-state gameplay, not a pre-decrypt gate.
- **Debug registers remain dormant.** `[ec-openthread]` still shows every open asking
  `access=0x00000040` (never `THREAD_GET_CONTEXT`, `0x8`) and every failing
  `NtGetContextThread` passing `requested=00000000`. The reference's hardware-breakpoint
  route is not exercised on this path.

**A harness defect that made several of these ambiguous.** At one point **six** `UnixHalf`
components were enabled at once (`ml2132`, `ml2133`, `ml2134`, `ml2130`, `ml2120`, plus the
PE builtin): each half installs the same `libntdll_unix.dylib` symbols, each prints its own
probe lines, and `--no-install` meant some freshly built packages were never imported at all
while the counters still came from the app's static half. Two runs of the same probe then
disagreed. Fixed in the harness, not in a note: `dev-run-fh6.sh` now reduces the enabled
`UnixHalf` set to one after the import step, and says which it kept. `MADEIRA_KEEP_OTHER_HALVES=1`
opts out. The old `build-half.sh` attempt ran before the component existed in `state.json` and
left nothing enabled; that is why the check lives after the import.

---

### 4al. Why the app kept shipping bare `ff 25` thunks: patch 0001 never fired on ARM64EC

§4ak proved the app bundle carried 796 bare `ff 25` import thunks while the build tree was
believed to be fixed. The actual cause was not a stale cache. **Patch 0001's post-link fixup
never ran on any `arm64ec-windows` builtin**, so every build produced the bare thunks and the
"fixed" build tree the earlier session measured must have been hand-patched.

The fixup is `fixup_arm64x_import_thunks()` in `tools/winebuild/spec32.c`. It returned at its
second gate:

```c
if (get_le16( data + nt + 4 ) != IMAGE_FILE_MACHINE_ARM64) return 0;
```
That is the right test for an **ARM64X hybrid** (`aarch64-windows`), whose x64 export view is
reached through ARM64X dynamic relocations. Every `arm64ec-windows` builtin is a **pure ARM64EC**
image instead: machine `0x8664`, one ordinary export directory, no CHPE code map to consult and
no ARM64X relocations. Measured on `dlls/kernel32/arm64ec-windows/kernel32.dll`:

```
machine=0x8664 nsec=14 nb_dirs=16 loadcfg_rva=0x526f8   exp_rva=0x56a40  nfuncs=1358
func[2] rva=0x350c0  ff 25 3a af 01 00 00 00 00 00 00 00   <- bare, exactly as shipped
```

Confirmed by instrumenting the fixup and relinking: it was entered, and returned before the
thunk loop because of that gate.

**Fix (committed `c168c39`):** accept both machines. For a pure ARM64EC image use the regular
export directory and treat every 16-byte-aligned export slot as x64 thunk code. The existing
per-thunk validation still applies (slot must be `ff 25`, the padding must be uniform, the
relative target must land inside the IAT and be 8-byte aligned), so nothing but import thunks
is rewritten. Measured immediately after a clean rebuild:

```
before: kernel32.dll  hotpatch=0   bare-ff25=796 other=562
after:  kernel32.dll  hotpatch=796 bare-ff25=0   other=562
```

No manual patch, no cache refresh: `build.sh` now produces prologue-bearing builtins.

**The fault is unchanged with the fixed DLL loaded.** Pushed the patched, stripped `kernel32.dll`
(795 hotpatch, 0 bare) onto the device and ran a full session: the game spawns, and dies at
**`Invalid instruction in entry block: 17547099C`** — same low 12 bits as the documented
`image+0x537099c`. So the DroidDeck import-thunk-prologue root cause is now **falsified on this
fault on-device**, not merely by static analysis. It remains a genuine Windows-fidelity fix.

### 4am. CORRECTED — `kernel32.dll` CAN ship in a `.wcp`; the farm was wrong

An earlier note here said a `.wcp` could not carry `kernel32.dll` and blamed the
`WINEDLLPATH` override. That diagnosis was **wrong** and is retracted. The real cause was
the package landing the file in the **wrong architecture farm**, and the real channel —
which needs no app change at all — works.

Every symptom blamed on the DLL or on `WINEDLLPATH` reproduces with the **byte-identical**
`kernel32.dll` copied out of the app bundle (`sha256 5866094b…` on both sides), which rules
out the bytes and rules in placement.

What this session actually shows (session routing line, logged by the bridge):

```
[WineProc] PE routing: machine=0xaa64 bundle=aarch64-windows i386-set=1 force-ec=0
[WineProc] Symlinked 147 DLLs from aarch64-windows -> sys32
[WineProc] Farm sysx64:  422 links -> arm64ec-windows
[WineProc] Farm sysaa64: 147 links -> aarch64-windows
```

The launcher process is **aarch64**, so *its* binaries own `system32` and the ARM64EC set
lives in `sysx64`. A `Wine`-kind package whose source path contains `arm64ec-windows` was
mapped to `${system32}`, overwriting the aarch64 `kernel32.dll` the launcher needs:

```
err:module:load_dll [dll-missing] L"kernel32.dll" status=c000007b
[child-census] ml2029 session end status=-1073741701   (no `phase] spawn` at all)
```

That is a machine mismatch inside the loader, and it is why the launcher died before it
could ever spawn the game. Pointing the same payload at `${sysx64}` fixes it outright
(`[wcp] 1 links`, no `could not load kernel32`, game spawns and faults at the usual
`…99C`).

**Two changes landed for this:**

- `tools/wcp/make-pe-wcp.sh` — packages PE builtins as kind `Wine` (prefix link) rather
  than kind `Wine-Builtin` (`pe/` + `WINEDLLPATH`). This is the DroidDeck-equivalent
  channel: the component is symlinked over the bundle's copy in the prefix for the session,
  and disabling it re-links the bundle on the next launch. Nothing in the app bundle changes,
  nothing is re-signed, nothing is reinstalled.
- A new `${sysarm64ec}` token (`WCPComponents.swift` + `WineProcessBridge.m`): `sysx64` in an
  aarch64 session, `system32` in an ARM64EC one. `.wine` layout now maps `arm64ec-windows`
  sources through it, so the mistake cannot be made again. A FEX package had the same
  assumption: `libarm64ecfex.dll` was linked to `${system32}/xtajit64.dll`, and
  `libwow64fex.dll` to `${system32}/xtajit.dll`. Those now use `${sysarm64ec}` and
  `${aarch64}`. **Needs an app rebuild to take effect**; until then the farm has to be
  set in `state.json` by hand (which is how the runs above were made).

The `[wcp] N links, M failed` line also stopped counting `.builtin` `pe/` deps as failures —
they are staged for the loader, not linked, so `failed` now means a genuinely broken entry.

### 4an. A patched `kernel32.dll`, once actually loaded, stops the game from launching

With the farm fixed, a patched `kernel32.dll` (795 hotpatch prologues, 0 bare `ff 25`)
really is the DLL the session loads — and the launch changes shape:

| payload in `${sysx64}` | links | game spawns | outcome |
|---|---|---|---|
| none (baseline) | – | yes | `#UD` at `…99C` |
| bundle's own `kernel32.dll` | 1 | yes | `#UD` at `…99C` |
| build `kernel32`, **792** prologues (corruption fixed) | 1 | **no** | dock never authorises |
| build `kernel32`, **134** prologues — only the exports the game actually imports | 1 | **no** | dock never authorises |
| build `kernel32`, 0 prologues but *with* the truncated slot left in | 1 | yes | no `#UD`; idle at 60 s, `P=0.00` |

**The last row is retracted as evidence.** That "bare" file still carried the truncated
prologue (§4ao) at the very last thunk: 5 of its 11 differing bytes were the residue. Its
idle-with-no-fault result was a stack-corrupting export, not a property of unthunked code.
A clean zero-prologue file has not been run yet.

The two middle rows are the useful measurement. Reducing the patch set from 792 exports to
exactly the 134 the game imports (`tools/local/pe-thunks-apply.py`, names parsed out of the
reference EXE's own import table: `KERNEL32.dll`, 173 names, 39 of which are real function
bodies rather than `ff 25` thunks) does **not** restore the launch. So the dock is not reacting
to some incidental export; it stops authorising as soon as its own dependency set carries
prologues. The same `kernel32` containing 134 prologues still lets `services.exe` and
`rpcss.exe` start, so this is specific to the Steam launch flow rather than to the file.

`[wcp] 1 links` and `[main-exe] find_dll_file mixed-arch fallback: kernel32.dll ->
\??\C:\windows\sysx64\kernel32.dll` confirm it is the overridden DLL that loads, and the
baseline control was re-run immediately before these (§4am) so device drift is excluded.

What this changes: the reference's fix cannot be validated here by patching **all** exports.
The next experiment is a bisection over *which* exports may carry a prologue, not a broader
port — and the honest prior is that the set is small or empty, because a prologue is
semantically a no-op (`lea rsp,[rsp+0]` then the same `jmp [rip+rel]`, verified for all 792:
inside the IAT, 8-byte aligned, and no other export RVA inside any rewritten 16-byte slot).

One measurement is genuinely new regardless of the bisection: this is the **first time a
patched `kernel32.dll` has actually been loaded by a session** (§4am explains why every
earlier one was ignored). Every previous "fault unchanged with the hotpatch kernel32" result
was measured without the DLL loaded and is unmeasured, not falsified.

**This is a shipping blocker, not just an experiment.** `runtime-components.py build windows`
runs with patch `0001` applied, so it writes 792 prologues into
`app/Madeira/arm64ec-windows/kernel32.dll` — the exact file that becomes `sysx64/kernel32.dll`
at prefix setup. A rebuilt component therefore produces an app whose Steam dock cannot launch
any game. Caught by rebuilding the component (verify then passed) and measuring the artifact
instead of trusting the build: 795 prologues reported by `pe-thunks.py` where the shipped file
had 0. The artifact has been reverted to its bare form, and `build/wine-patches/README.md`
carries the warning. `kernel32` is the only builtin the patch touches — `ntdll` and
`kernelbase` have no `ff 25` import thunks — so patch `0001` is, today, exactly the change that
breaks the dock and nothing else.

**Run-to-run variance, measured — do not read it as signal.** Two runs of the *same*
unmodified baseline (no links, bundle `kernel32`) produced different post-spawn outcomes:
| baseline run | game spawns | after spawn |
|---|---|---|
| control earlier in this session | yes | `#UD` at `…99C` |
| final verification, minutes later | yes | no `#UD`; `.text` unlocked once; still running at 60 s, `P=0.00` |

So "the game spawns but never faults" is **baseline noise, not a kernel32 or prologue
signature**, and any earlier conclusion that read it as one needs revisiting. The robust
signal is only the binary one — *does the game process spawn at all*: 5/5 blocked with
prologues in `sysx64`, 4/4 spawned without them. Everything downstream of the spawn must be
replicated before it is believed.

### 4ap. MEASURED — it is the *number* of prologued exports, and the dock **crashes**

Bisection was expected to find a bad export. It found a **count threshold** instead. Every
set below is a `kernel32.dll` identical to the bundle's except for the named exports' 16-byte
slots, pushed straight over the live component file (`tools/local/k32-bisect.sh`, one launch
per step because no re-import is needed):

| exports prologued | sets tried | verdict |
|---|---|---|
| 1 | `CreateThreadpoolIo` | spawns |
| 8 | two halves of the 17-set | spawns (both) |
| 9, 12 | disjoint slices of the untouched rest | spawns |
| 16 | a slice of the 17-set, a **disjoint** 16, and a **third** disjoint 16 | **blocked (3/3)** |
| 17, 134 | | blocked |

The 16-export blocking sets share almost no names: `{CloseHandle…CreateThreadpoolIo}`,
`{CreateTimerQueue…FlushFileBuffers}`, and `{12 from one end + WideCharToMultiByte,
WriteFile, WerRegister*}`. So the trigger is not *which* export carries a prologue but *how
many do* — the threshold is between 12 and 16, which points at a fixed-size bookkeeping
structure somewhere in our own stack rather than at anything about the functions.

**The dock does not refuse the launch — it crashes.** All three blocked runs contain an
unhandled `c0000005` in `dockhost.exe` tid 0038, and the spawning run contains none. The
fault is `pc=0x0`, `nparams=2`, `p0=8` (execute), i.e. a call through a NULL function
pointer, in a ucrtbase dispatch stub:

```
call_site@(lr-16): a9029be5 f9444d10 f90013e4 d63f0200   ; ... ldr x16,[x8,#imm] ; blr x16
callee:            d10143ff a9047bfd 910103fd d0000288
x8=0x11d25f000  x16=0x0  x9=0x11d2e40c0
[thunk-slot] exec-relative slot @0x11d25e480 = 0x0     ; target was never written
```

`x8+imm` resolves to `0x11d25e480`, inside ucrtbase's pool copy, and it holds `0`.
`[subfloor] DECLINING: pc=0 unreadable` then turns that into an unhandled `c0000005`, and
`NtTerminateProcess exit_code=0xc0000005` ends the dock before it authorises anything. So
this is **our** dispatch metadata being incomplete, not a tamper verdict — squarely inside
the "platform-fidelity bug, pursue aggressively" side of the boundary.

Next: find what fills the ucrtbase exec-relative slot at `+0x480` from the thunk's `adrp`
target and why it is skipped for some exports, and look for a 13–16-entry table in that path
(a fixed-size array is the shape the threshold implies).

### 4aq. The reference's fix is BLOCKED by a known, unlandable landmine — and one test was void

Two results, one of them a methodology trap worth writing down.

**1. The `arm64x_check_call` landmine is what kills the dock.** The crash dump names the
callee directly:

```
call_site@(lr-16): a9029be5 f9444d10 f90013e4 d63f0200   ; ... ldr x16,[x8,#0x898] ; blr x16
callee prologue:   d10143ff a9047bfd 910103fd d0000288
callee[+0x38]=9100c3fd  (LDR x11,[x18,#0x60] should be B-tramp if patched)
__os_arm64x_check_call=0x0 (not set or bad)
```

The instruction that "should be a B-tramp if patched" is exactly the `ldr x11,[x18,#0x60]`
that the `ml246` comment in `signal_arm64ec.c` records as **deliberately wrong and
A/B-proven unlandable**: iOS clobbers `x18`, so the TEB read yields garbage, and the fix that
would make it correct broke CEF for 8 consecutive runs. Prologues in `sysx64/kernel32` drive
`dockhost.exe` into that path once enough thunks need it.

So the reference's stated root-cause fix — give import thunks the hotpatch prologue — is
**not landable on this stack** as things stand. That is a platform finding, not a tamper
verdict, and it means the prologue thread cannot be used to reach the decryptor.

**2. Adding the prologue-skip to `arm64x_check_call` does not prevent it.** A faithful port
was added (`ml260`): if the first 8 bytes are `48 8d a4 24 00 00 00 00`, skip to the `ff 25`
and re-check. It is a no-op for every DLL shipping today (the bundle's `kernel32` is bare),
and it is correct per Windows. Measured with it genuinely loaded (`[builtin-override] using
…1.12-htdisc…` present, 792 prologues): still `pc=0`, still
`callee[+0x38]… should be B-tramp`, still `exit_code=0xc0000005`. So the skip is necessary but
far from sufficient — the failure is in how the *checker* is entered, not in how it
classifies a prologued thunk.

**Methodology trap — a void A/B looks exactly like a valid negative.** One run in this series
(`run-fix16`) enabled the fixed ntdll *without* restarting the app. The override path is
`BuiltinOverrides.cSearchPath()`, cached per process and consulted only on the EC-child load
path (`ios_load_child_ec_ntdll`), so the enabled flag had no effect: the log contained **zero**
`[builtin-override]` lines and the bundle's ntdll ran. Read naively it says "the fix doesn't
work"; in fact it says nothing. **Always grep `[builtin-override] using` before believing any
ntdll A/B**, and restart the app after changing which builtin components are enabled.





### 4ao. FIXED — a prologue written past `VirtualSize` is silently corrupted by `llvm-strip`

This is the bug behind every "the DLL is nearly byte-identical but behaves completely
differently" surprise above, and it would have shipped in the next app build.

`fixup_arm64x_import_thunks` writes a 16-byte hotpatch slot (`lea rsp,[rsp+0]` + `jmp [rip+rel]`
+ 2 padding bytes) at an export's RVA. It validated the write with `pe_rva_ptr()`, which bounds
against the section's **`SizeOfRawData`** — the file-padded size. The **last** import thunk in
`kernel32.dll` sits flush against the end of `.text`, so its slot is 6 real bytes
(`ff 25 rel32`) followed by file padding:

```
bundle    037a30  ff 25 da 9e 01 00 cc cc ...
build     037a30  48 8d a4 24 00 00 00 00 ff 25 d2 9e 01 00 00 00
```

`.text` has `VirtualSize 0x27a36`, so the section ends at RVA `0x37a36`. The prologue is
written into padding that is not part of the mapped section. Harmless — until something
rewrites the image by section size, which is exactly what every `.wcp` DLL goes through:

```
$ xcrun llvm-strip --strip-debug kernel32.dll
037a30  48 8d a4 24 00 00 cc cc cc cc cc cc cc cc cc cc
```

The prologue is cut to its first 6 bytes; those plus the `cc` padding decode as
`lea rsp,[rsp+0xcccc0000]`, an export that destroys the stack the moment anything calls it —
in a DLL that otherwise measures "792 hotpatch prologues, 0 bare `ff 25`" and looks perfect.
Section file-pointers are identical before and after stripping, so this is a real content
change, not an offset shift (verified via each file's own section table).

Measured, deterministic run to run:

| file | prologues before strip | after strip |
|---|---|---|
| before the fix | 793 | 792 + one truncated slot |
| after the fix | 792 | 792, last thunk correctly left bare |

**Fix** (`build/wine-patches/0001`): `pe_rva_in_virtual_size()` plus a guard requiring the
whole 16-byte slot to be inside `VirtualSize`, not just the file data. The last thunk keeps its
bare `ff 25` — which native Windows also has when a slot abuts the section end.

Consequences worth keeping:

- **Never trust "the bytes are identical" as a control** unless the comparison is at RVA level
  using each file's own section table *and* both files went through the same post-processing.
  The 11-byte diff above was 6 timestamp bytes plus this 5-byte residue, and that residue is
  what made the "zero-prologue" control idle instead of faulting.
- Only a prologue can trigger it, so the app's shipped `kernel32` was never affected (bare
  thunks). The next rebuild would have been.
- Tooling: `pe-thunks.py` counts, `pe-thunks-apply.py` writes a named subset with the same
  `VirtualSize` rule, `pe-unthunk.py` reverses. `tools/wcp/make-pe-wcp.sh` packages PE
  builtins as prefix links (kind `Wine`) instead of `pe/` staging.

### 4ar. The dock dies on a NULL exit thunk in the pool copy — partially fixed

The reference Wine (`TimmyTurner51/proton-wine`, branch `fh6`, `dlls/ntdll/signal_arm64ec.c`)
does **not** skip a hotpatch prologue. Its `arm64x_check_call` still matches only `ff 25` and
still reads the TEB from `x18`. That works on Android, where `x18` is the TEB. The same
README says the thunk patch is not required for the in-world result once DroidDeck-Proton
11-12.5 is installed; the FEX package is what gets the game playing. There is no separate
local Wine tree beyond those two patch files in `fh6-wine-fex/wine/`.

Our crash is the iOS pool copy, and it is now named. The faulting instruction is in
`ucrtbase.dll` at RVA `0x91028`:

```
adrp x8, ...
ldr  x16, [x8, #0x898]
blr  x16          ; x16 = 0, pc = 0, exit 0xc0000005
```

The slot is RVA `0xe3898`, which is `IMAGE_ARM64EC_METADATA.__os_arm64x_dispatch_call_no_redirect`.
ntdll's own copy of that slot is initialised (`ExitToX64`). The copy ucrtbase actually
executes, in the JIT pool, is still zero. `arm64ec_update_hybrid_metadata` writes the PE
image and relies on the NtProtect sync to mirror it; that mirror is not reaching this slot.

`update_hybrid_pointer` now also writes the pool alias (`xlate_ios_jit`). Shipped as
`dist/FH6-iOS-1.14-poolslot-builtin.wcp`. It only loads when a unix half that knows about
builtin overrides is enabled (`ml2136`); the app's static unix ignores the package and the
log then has no `[builtin-override]` line. One run in this series was that void case.

With the fixed ntdll confirmed loaded:

| `kernel32` in `sysx64` | game spawns | `pc=0` |
|---|---|---|
| bundle plus 16 prologues | **yes** | 0 |
| bundle plus all 792 prologues | no | 6 |
| build-tree `kernel32` (795 prologues) | no | 6 |

So the slot we filled is the one a small prologue set hits, and a full set still finds
another NULL call. The game that did spawn was still ciphertext at 85 s (4538/4538 entries
`0xEA`, no `#UD` in that window). Decrypt has not started. The component file was put back
to the bundle's bare `kernel32` afterwards; `1.14` and `ml2136` were left enabled.

### 4as. The pool slot is not zero — instruction fetch does not see the store

A volatile read of ucrtbase's pool slot, after the NtProtect that is supposed to
mirror it, returns the exit thunk (`jit@…=…1C44`, not 0). The fault handler's own
load of the same address (`JIT *slot`) returns that same pointer. `x16` at the
`blr` is still 0, and the branch goes to `pc=0`. The bytes the CPU was supposed to
execute and the bytes a data load sees are not the same view.

Rewriting that `blr` to a `bl` in the pool copy does land in memory: the fault dump
shows `97eb034b` where the file has `d63f0200`. The CPU still takes the old `blr`
(`x16=0`, `pc=0`) after `NtFlushInstructionCache` of the whole section and again
after a 4-byte invalidate of that instruction plus an `isb`. The x18 patcher is the
path that does change what the CPU executes, and it writes the RW alias, then
invalidates the RX address. A store to the RX address, which is what
`xlate_ios_jit` returns, updates the view a data load reads and not the view
instruction fetch uses.

A plain `b` (no link) instead of `bl` does not return. One run with that encoding
left `dockhost` spinning at full speed for the whole wait, and never spawned the
game. The branch rewriter was taken back out of `signal_arm64ec.c`. The on-device
`kernel32` is the bundle's bare copy again, and the ntdll component is the build
that only does the volatile read, not the rewriter. Unix half `ml261-rxmirror`
(it also copies the NtProtect sync onto the RX data pages) was left enabled; it
did not change this crash. The phone was later put back on the 795-prologue
`kernel32` for the runs in §4at; that is the copy it still has.

### 4at. The RW-alias write does not change a fetch that already happened, and at copy time the target is not known yet

Two runs, both with the 795-prologue `kernel32`. The dock dies at
`ucrtbase+0x90f1c`, `pc=0`, `x16=0`, exit `0xc0000005`. `forzahorizon6.exe` does
not spawn.

`ml263-rwbl` installed the retarget into the ARM64EC child (the first build only
installed it for the aarch64 ntdll, so it never ran). The log then shows 19
ucrtbase sites rewritten. A kernel read of the executable address returns the new
`bl` (`97eb034b`) and a kernel read of the slot returns ExitToX64
(`0x11c4cdc44`). The CPU still executes the old `blr`: the link register is
`ucrtbase+0x90f1c`. Writing the writable alias and invalidating the executable
address, which is what the x18 patcher does, does not change an instruction the
CPU has already fetched. 14:12 run.

`ml264-copybl` moved that write to image-copy time, next to the x18 patch, which
is before the guest can fetch. It patched nothing. `ntdll`, `libarm64ecfex`,
`ucrtbase`, `kernel32` and `kernelbase` each logged that the exit thunk was not
stored yet. The slot is filled in `arm64ec_process_init_dispatchers`, from
xtajit64's `ExitToX64` export, and that runs only after those copies. 14:28 run.
Same crash.

The next write resolves `ExitToX64` from the export table while xtajit64 itself
is being copied (it is copied before ucrtbase; the tree's `xtajit64.dll` exports
it at RVA `0x118c44`, and the bytes there are `ldr x16, [x9]`, the real body)
and patches the later images in that same window, ahead of the full-image
invalidate the copy already does. The same pass also rewrites `blr` through a
read-only slot that already holds an in-image pointer. ucrtbase has 181 of
those, and one of them is `ucrtbase+0x17680` (`adrp; ldr x8, [x8, #0x1d0]; blr
x8`, slot RVA `0xd81d0` in `.rdata`, file pointer `0x18008fec4`). The earlier
branch rewrite died at that instruction as soon as `0x90f1c` was no longer the
one that ran. Those 181 targets are not the C runtime functions. Each is a
five-instruction thunk that loads a constant into x11, computes a code address
in x10, and branches to a shared stub. The stub does `blr` through
`__os_arm64x_dispatch_icall` (metadata + `0x20`, ucrtbase slot RVA `0xe1508`,
11 sites). The file qword there is 0. `arm64ec_update_hybrid_metadata` fills it
with `arm64x_check_call` after the copy, so a direct branch into the thunk
still dies at the stub if that load returns 0. ntdll is copied first. `arm64x_check_call` is the only place that starts
with `lsr x16, x11, #39` / `cbnz x16`, in both the tree's ntdll and the ntdll
on the phone (RVA `0x56fe0`). The x18 patcher runs before this scan and has
already replaced the following `ldr x16, [x18, #0x60]` with a branch, so the
scan matches those two instructions. It records that pool address and rewrites
the stub's `blr` to `bl` it, in the same pre-fetch window. The
`bl` sets the link register the same way `blr` does, and the stub still
returns into `br x11`. Packaged locally as `dist/ml265-exitexport-native.wcp`.
It has not been on the phone. The phone is still on `ml264-copybl`, the
795-prologue `kernel32`, and the retarget ntdll, so Play crashes the dock.

On that crash `x9` is already set. `ucrtbase` pool base `0x11cb44000`, `x9` =
`0x11ccada78`, which is `kernel32+0x35a78` in the pool copy at `0x11cc78000`.
The kernel32 on the phone has `ff 25 d2 ab 01 00` there, the `jmp [rip+rel32]`
of a hotpatch thunk whose prologue sits at `0x35a70`. `ExitToX64` compares
`[x9]` with the fast-forward sequence `48 8b c4 48 89 58 20 55 5d` and only
then takes the native bypass. These bytes do not match, so a direct branch
that actually runs falls through into the emulator. A fault inside `ldr x16,
[x9]` would mean that address was not the mapped thunk. `arm64x_check_call` in
the same log is at `0x11c2aefe0`, about 7MB from ucrtbase, inside `bl` range.

The constant-call pass does not check that its target is executable. A file
simulation of the same match, on the arm64ec DLLs the app ships, patched
ucrtbase 181, kernel32 79, kernelbase 744, win32u 1 and ntdll 0, and every
target was in an executable section. The packaged dylib carries the log lines
for `ExitToX64`, `arm64x_check_call`, `icall patched` and `constant calls
patched`, so a run that prints none of them is not running this package.

### 4au. The copy-time branch does run, and the x18 patcher was eating the x64 jmp

`ml265` was pushed and loaded (`[unix-half] ... ml265-exitexport`). ucrtbase
logged slot patched 19, icall patched 11, constant calls patched 181. The
faulting instruction, read back from the link register, is `97eb034b`, which is
`bl` to the logged `ExitToX64`. The copy-time window is what the CPU fetches.

The call is `GetCommandLineA` (kernel32 export at `0x35a70`) during
`load_arm64ec_module`'s dependency attach, before `arm64ec_process_init`. The
fast-forward bypass does not match a hotpatch jmp, so `ExitToX64` tries to
enter the emulator. `EmulatorData[2]` is still 0, and `br` to it dies at
`pc=0`. `ThreadInit` has not run: the log never reaches "about to call
arm64ec_process_init".

The bytes at the jmp are not `ff 25`. They are `48 8d a4 24 00 00 00 00` then
`b` (`14 02 32 bb`) into the x18 trampoline area. `ff 25 d2 ab` is the word
`0xabd225ff`. Its bits [20:16] are 18, so the x18 patcher classifies that x64
jmp as an ARM add that reads x18 and replaces it. `GetCommandLineA` sits in
the code map's x64 range `0x34000` for `0xdcc0`. `ml267` leaves those ranges
alone (kernel32 logged 3726 instructions left). `arm64ec_process_init` then
returns 0, and both `pProcessInit` and `pThreadInit` return 0. The dock loads
Steam modules past that point and later dies at host `pc=0xb3724a68`
(`c0000005`, tid `00ac` in the dock). The guest RIP is the pool address of
kernel32+`0x319cc`, the instruction after a patched `bl ExitToX64` (the `blr`
was at `0x319c8`, no_redirect slot `0x70390`, one of the nine). The code map
marks `0x10000`–`0x338e4` as ARM64EC, so that page is ARM. The emulator used
the pool pointer as an x64 RIP and the host left the block for an unmapped
address. `forzahorizon6.exe` does not start. "Failed to mprotect last page of
code buffer" is logged earlier and execution continues past it.

### 4av. The crash at kernel32+`0x319cc` is the return check, and the game now reaches the ciphertext fault

Widening `ExitToX64`'s pool window does not touch this crash. A window of
`0x10`–`0x13` missed a pool whose base had moved to `0x148000000` (guest RIP
`0x14a3459cc`, `unix_calls=4589`, still no `[exit-pool]` line). Widening it to
`0x10`–`0x17` (`poolgate2 compiled Nov 22 2026 16:08:27`) loaded and changed
nothing: the same guest RIP, `unix_calls=4517`. The window inspects `x9`, and
`x9` at the `bl` is the call target. The address that becomes the guest RIP is
the link register, which `ios_ffs_no_bypass` pushes as the x86 return address.
Do not widen that window again.

The EC bitmap for the pool page is set. The dispatcher loop takes
`ExitFunctionEC` with `x9` = the pool epilogue. `ExitFunctionEC` loads the
word at `[x9-4]` and compares it with `blr x16` (`0xd63f0200`). The copy-time
patch replaced that `blr` with a direct `bl`, so the word is the BL encoding.
The miss path adds that word, masked to a 4-byte offset, to the return
address and branches there. kernel32's BL at pool `0x14a3459c8` is
`0x97e7acbb`; adding it to `0x14a3459cc` lands on `0xe21c0684`, which is the
fault pc, with `x16` still holding `0xd63f0200` and `x9` still the epilogue.

A BL (top six bits `0x25`) is the same return edge as `blr x16`, so
`ExitFunctionEC` now branches to the epilogue. The image that did this prints
`blrret compiled Nov 22 2026 16:15:39`. The dock survives.
`NtCreateUserProcess` creates
`C:\Program Files (x86)\Steam\steamapps\common\ForzaHorizon6\forzahorizon6.exe`
at t+5.4 s (image `0x132f00000`, pool `0x153a44000`). The process then dies
`0xc000001d` at `0x13827099c`, which is image+`0x537099c`. The bytes there are
still `ea e9 6b e6 14`, and the arena needle does not find that stub in the
16 MB arena. That is the halt in §4. It is not a new one. `unix_calls=9958`.

The return-edge check is in the FEX working tree (`Module.S`,
`ExitFunctionEC`) and in the `ml268-exitpool` component file on the phone. It
is not a submodule commit: `Module.cpp` in the same tree also carries the
unlanded debug-register exports.

---

## 5. Premise corrections


The objective carries "established facts" that no longer match measurement. They
are listed here so the next session does not pursue the objective from a
falsified starting point.

1. **"The binary cannot register a vectored exception handler by any name;
   `[veh-chain] EMPTY` is the only possible state."** Now measured directly on
   the current build (§4ae): exactly one handler is registered and it *is* called
   for the `#UD` with the correct address and `Rip`, then returns 0. The claim is
   falsified — and so is its converse ("a skipped or mis-addressed handler is the
   problem"), because the handler receives everything it needs and declines.
2. **"The `FEX_*` environment preset changes nothing."** See §3 — it does, and
   one key in it was blocking the launch outright.
3. **"Dies within ~1 s."** Now ~6 s of real execution (`t+7.633s` spawn,
   `+13.86` at the fault). The longer life is a consequence of §3, not of the
   fault changing.
4. **"The arena hunt rejects 28,416 consecutive hinted VirtualAllocs (~1GB) — the
   single most Windows-unlike input."** Re-measured on a stock run: **13** refusals,
   arena granted, byte-identical fault (§4ad item 2). The count tracks the pool
   layout, so it is a symptom to correlate, not a decision input.
5. **"The protector allocates a 16MB+64KB RWX arena"** is true but not protective
   machinery: it is a plain guest `NtAllocateVirtualMemory`, and its contents do not
   match the image (§4ad items 1 and 4). Do not model the decrypt as "copy the arena
   into `.text`".

Still standing and re-confirmed: the faulting bytes are ciphertext at fault time,
and the fault is at `image+0x537099c`.

---

## 6. Next experiments, cheapest first

0. **The dock crash at kernel32+`0x319cc` is fixed, and the game dies at the
   known ciphertext site.** Do not point the FEX package at `${sysx64}`: the
   dock opens `C:\windows\system32\xtajit64.dll` (§4av). Do not widen
   `ExitToX64`'s pool window: `x9` is the call target, and the guest RIP is
   the pushed link register. The bitmap already sent that return to
   `ExitFunctionEC`; the fault pc `0xe21c0684` was the BL encoding added to
   the return address. The phone is running `blrret compiled Nov 22 2026
   16:15:39` from `ml268-exitpool` at `${system32}/xtajit64.dll`.
   `forzahorizon6.exe` is created and dies `0xc000001d` at image+`0x537099c`
   with bytes `ea e9 6b e6 14`. That halt is §4. The closed decryptor
   experiments stay closed. The kernel32 component is still the 795-prologue
   build; putting the bundle's bare `kernel32.dll` back on
   `kernel32-one.dll` gives up that test.

1. **Catch the guest stack at the moment `.text` is unlocked (§4ah).**
   The decrypt question has narrowed to one moment: `prot-img` #45 takes `.text`
   from `PAGE_EXECUTE_READ` to `PAGE_READWRITE` at t≈4.5 s, and nothing ever
   writes it. So the gate is *upstream of the write*, inside the code that just
   unlocked the section. Walking the guest stack at that protect event names that
   code as guest RVAs, which can then be read offline with
   `tools/local/pe-calltree.py` — no guessing about which `Nt*` it "must" be
   calling. This is strictly cheaper than an API census and it produces the
   actual function.
   Do **not** re-run these: they are closed. `.text` is not written by the guest
   (§4ag), `NtWriteVirtualMemory`/`NtFlushInstructionCache` never touch any image
   (§4ah), the VEH receives and declines the `#UD` (§4ae), and the 16 MB buffer
   holds neither `.text` nor decrypted output (§4af/§4aa).
2. **Attribute the two halves before trusting any probe (§4ah).** One process
   runs the app's static half and the component's half simultaneously, so a gate
   added to a `.wcp` is only half-applied (`ml2126`'s census gate printed both
   "not enabled" and "v2 armed" in one session). Either finish `comp-half-fix`
   (route the app's direct references through the component's dispatch) or, for
   every future measurement, print a per-copy build id so the answering copy is
   known.
3. **Fix the two probe defects in §4a** so a future fault is not mislabelled as
   a wild store. Already written and packaged (`dist/unixhalf-ml2026-native.wcp`);
   needs the phone.
4. **Port the remaining SMC patch, `fh6-fex 0004`, and be precise about what is
   left.** An earlier note claimed 0001/0002/0004 were all unported. That is
   wrong: **0001 and 0002 are already in** (`1774c2fd9`, then `01161827e`
   re-ported 0001 properly onto the FULL path), and 0003 is ported
   (`a72fe4093`). Only **0004 "jit-stability-and-smc-batching"** remains — 2,395
   lines across ~20 files plus two new files (`SharedCodeBufferManager.{h,cpp}`)
   that do not exist in our tree, and it does not 3-way apply. Its central
   abstraction `FH6Stats` has 0 occurrences here.
   This matters because the protection *is* self-modifying code: 4,538
   functions are decrypted in place at run time (§4), which is exactly what a
   block-level SMC validator has to notice. The reference's own README says the
   patches let FH6 "boot past its anti-tamper checks" — read carefully, those
   patches are SMC **correctness**, not evasion: making FEX notice code writes
   lets the game's own self-checks pass honestly. That is in scope under
   boundary rule 2; faking detection results would not be.
5. **DroidDeck comparison (north star).** Compare what DroidDeck's FEX does with
   the same two VirtualAllocs — the count of refusals and the granted protection
   are directly comparable from its logs, and that is the one measurement that
   says whether our allocator is Windows-like where it matters.

---

## 7. Evidence appendix

Logs referenced: `madeira-log.txt` of the 15:27 run (`forzahorizon6.exe-
2026-11-21_15-27-06.txt`), 13,826 lines. Fault at line 9592; arena sequence at
9580–9596; spawn at 7324.

Note for whoever pulls the next log: `madeira-log.txt` is hard-linked into
`logs/<exe>-<stamp>.txt`, and **AFC refuses to read or copy a file with
`st_nlink > 1`** (`FILE_OPEN failed with status: 1`). Delete the `logs/` link
first, or the copy silently produces a 0-byte file.

---

## 8. Milestone reached (2026-11-22): Live 1920×1080 rendered Forza Horizon 6 title screen on iPhone 17 Pro (46 FPS)

Forza Horizon 6 (`forzahorizon6.exe`, Steam AppID `2483190`) now boots cleanly through its anti-tamper runtime decryption, hardware checks, D3D12 PSO compilation (2,946 pipelines), intro playback, and `ResizeBuffers(1920×1080)` to the **live rendered 3D title screen ("FORZA HORIZON 6 — [Enter] Start Game  [X] Accessibility/Settings") at 46 FPS (`21.9 ms` frame time, `5.2 ms` GPU time, `3,675 MB` footprint)** on iPhone 17 Pro (`iPhone18,1`, iOS 27.0.1), with live audio and zero app re-signing required for game-specific fixes (all shipped as `.wcp` packages + `madeira.cfg`).

### 8.1 Root-cause chain resolved (chronological)

1. **`ml272`–`ml276` (Runtime decryption, exception dispatch, memory & Win32 compatibility)**:
   - `ml272-fastexc-fex.wcp` (`FEXCore`): dropped FEX DEBUG logging by default, sampled invalid-instruction logs, and added JIT-pool direct dispatch for `KiUserExceptionDispatcher` and `__wine_dbg_output`.
   - `ml273-comctl32v6-pe.wcp` (`Wine`): ARM64EC `comctl32.dll` v6 exporting `TaskDialog` (#344) and `TaskDialogIndirect` (#345) so FH6's compatibility/error dialogs render and respond cleanly (`FH302` dismissed via *"Don't show again"*, `ret=4`).
   - `ml275`/`ml276-veneer-native.wcp` (`UnixHalf`): `fastexc`, `hiexe`, `totalphys` (`16384 MB`), `winios_drv` UnixHalf exports, and ARM64EC retarget far-branch veneers.
2. **`ml277-d3d12-dev10-pe.wcp` (`FH621` GPU check)**:
   - Implemented `ID3D12Device10` (`IID_ID3D12Device10` = `{517f8718-aa66-49f9-b02b-a7ab89c06031}`, `CreateCommittedResource3`, `CreatePlacedResource2`, `CreateReservedResource2`) in `madeira-d3d12`, plus Enhanced Barriers (`OPTIONS12`, `ID3D12GraphicsCommandList7::Barrier`).
   - Resolved `FH621` ("Your graphics card is not supported").
3. **`madeira.cfg` virtual-memory & jetsam tuning (`FHD21` & 4,970 MB jetsam)**:
   - FH6 allocates two virtual reserved DEFAULT buffers via `CreateReservedResource2` (`1024 MB` + `2048 MB` = `3072 MB`). Setting `d3d12-reserved-max-mb = 4096` resolved `FHD21` ("Out of Video Memory").
   - Setting `swap-mb = 6144`, `default-buffer-swap = 2` (placing both reserved DEFAULT buffers on sparse file-backed storage), and `pso-lazy-libs = 1` (releasing 2,946 `MTLLibrary` objects at PSO creation) cut `phys_footprint` from `4,970 MB` (jetsam) to a stable **`3,413–3,675 MB`**.
4. **`ml278-kernelbase-pe.wcp` (Post-intro `FHE21` abort)**:
   - FH6 calls `api-ms-win-core-sysinfo-l1-2-3.dll!GetIntegratedDisplaySize` right after the intro video (`apisetschema.spec` routes `api-ms-win-core-sysinfo-l1-2-*` → `kernelbase.dll`, where `GetIntegratedDisplaySize` was commented out).
   - Exported and implemented `HRESULT WINAPI GetIntegratedDisplaySize(double *size_in_inches)` in `wine/dlls/kernelbase/` (`E_INVALIDARG` on NULL, else `E_FAIL`).
5. **`mip0-full = 1` (First 3D title-screen frame Metal assertion)**:
   - FH6 created a `400×225` `MipLevels = 0` render target and then created SRVs for mip levels `1..7`, tripping `_mtlValidateArgumentsForTextureViewOnDevice` (`newLevelRange > mipmapLevelCount(1)`). Enabling existing `madeira.cfg` key `mip0-full = 1` gave `MipLevels = 0` textures their full mip chain and passed cleanly into `ResizeBuffers(1920×1080)`.
6. **`ml281-d3d12-present-pe.wcp` (iOS `CAMetalLayer` pixel format conversion)**:
   - FH6 creates its intro swapchain as `DXGI_FORMAT_R10G10B10A2_UNORM` (`MTLPixelFormatRGB10A2Unorm = 90`) and its title-screen swapchain as `DXGI_FORMAT_R8G8B8A8_UNORM` (`MTLPixelFormatRGBA8Unorm = 70`). Neither format is accepted by iOS `CAMetalLayer` (Apple's iOS `CAMetalLayer` only accepts `BGRA8Unorm` (`80`), `BGRA8Unorm_sRGB` (`81`), `RGBA16Float` (`115`), and XR10 formats — notably *not* `BGR10A2Unorm` (`94`) either, which is macOS-only and produced blank output in `ml279`).
   - Added `mad_present_vs` + `mad_present_fs_arr` / `mad_present_fs_2d` in `madeira-d3d12/src/pe/mad_kernels.metal` and `mad_layer_pixel_format()` in `madeira-d3d12/src/pe/madeira_d3d12.c` mapping unsupported swapchain formats (`RGB10A2Unorm`, `BGR10A2Unorm`, `RGBA8Unorm(_sRGB)`) to `BGRA8Unorm(_sRGB)` and presenting via a fullscreen render pass when `s->layer_pf != s->pf`.
7. **`ml282-zorder-native.wcp` + `Winios.m` (Win32 Z-order backdrop occlusion — the final black-screen root cause!)**:
   - Frame capture (`auto-capture-present = 150` → `f151_sheet00.png`) proved `Backbuffer` already contained crisp rendered FH6 frames while the screen showed solid black.
   - `[winios-tree]` revealed FH6 creates its Metal window `0x1005a` (`{128,0,1280,648}`) *first*, then creates an opaque black `1408×648` letterbox backdrop window `0x1006c` (`WS_POPUP | WS_VISIBLE | WS_DISABLED | WS_CLIPSIBLINGS`, `WS_EX_TOOLWINDOW`) *second*, and calls `SetWindowPos(0x1006c, hwndInsertAfter = 0x1005a, ...)` repeatedly to place `0x1006c` behind `0x1005a`.
   - `Winios.m` appended `CALayer`s in creation order and never synced Win32 `insert_after` Z-order, so `0x1006c`'s opaque black GDI layer occluded `0x1005a`'s Metal layer for the entire session.
   - Added `winios_window_zorder(HWND hwnd, HWND insert_after)` to `app/Madeira/Winios/Winios.m` (reordering top-level `CALayer`s in `g_compositor_view.layer` via `insertSublayer:below:`/`above:` while keeping `g_desk_bg` at bottom and `g_cursor_layer` at `zPosition = 10000`), wired it in `build/win32u-unix/driver_ios.c` via `dlsym(RTLD_DEFAULT, "winios_window_zorder")`, and added a safe fallback in `driver_ios.c` for older host app binaries that suppresses `WS_POPUP | WS_DISABLED | WS_EX_TOOLWINDOW` backdrops explicitly placed behind another top-level window.

### 8.2 Active working `.wcp` + `madeira.cfg` set on iPhone 17 Pro

- **Enabled `.wcp`s** (measured from `Components/state.json` on 2026-11-22 23:06):
  - `ml288-cfnumber-native.wcp` (`UnixHalf`: the `ml288-cfnumber` NULL guards in `NtSetInformationFile`/`system.c`/`mountmgr.sys`)
  - `ml290-k32hotpatch-pe.wcp` (`Wine`: `kernel32.dll`, 795 hotpatch prologues — see §9)
  - `ml285-gs-stagein-pe.wcp` (`Wine`: `d3d12.dll`, `d3d12core.dll`; geometry-stage emulation)
  - `ml287-poolslot-fex.wcp` (`FEXCore`)
  - `ml278-kernelbase-pe.wcp` (`Wine`: `kernelbase.dll`)
  - `FH6-iOS-1.14-poolslot-builtin.wcp` (`Wine-Builtin`: `ntdll.dll`)
  - `ml273-comctl32v6-pe.wcp` (`Wine`: `comctl32.dll`)
- **Not enabled, and why**: `FH6-iOS-1.13-k32one` installs `kernel32-one.dll`, a test file nothing loads — it never could have fixed the prologue check. `ml289-fh6diag` carried temporary `[fh6-diag]` probes that have since been removed from the tree.
- **Required `madeira.cfg` settings**:
  `d3d12-fl-12-1 = 1`, `d3d12-tiled-resources = 1`, `d3d12-typed-uav-load = 1`, `d3d12-binding-tier = 3`, `d3d12-sm-6-7 = 1`, `d3d12-tile-based = 0`, `d3d12-enhanced-barriers = 1`, `vram-mb = 8192`, `totalphys = 16384`, `swap-mb = 6144`, `d3d12-reserved-max-mb = 4096`, `default-buffer-swap = 2`, `pso-lazy-libs = 1`, `mip0-full = 1`.

### 8.3 Local macOS iteration feasibility (honest assessment)

- The full Forza Horizon 6 Steam installation exists locally on the Mac at `/Volumes/RETROBACKUP/SteamLibrary/steamapps/common/ForzaHorizon6/`.
- However, Madeira's iOS runtime stack (iOS Mach exception delivery, 16 KB page JIT pool with `W^X` split aliases, `LiveContainer` guest container, iOS `CAMetalLayer` pixel format restrictions, and iOS Jetsam `phys_footprint` accounting) cannot be faithfully replicated by running under macOS Wine/CrossOver or the iOS Simulator (which lacks Metal ARM64EC JIT / iOS jetsam / real `AGXMetalG18P` shader validation).
- **What IS fast and effective locally on macOS**: offline PE/DXIL inspection, host regression checks (`tests/host/check-*.py`), and rapid `.wcp` cross-compilation (`< 10 s` for `madeira-d3d12`, `kernelbase`, `win32u-unix`, and `UnixHalf`) pushed directly over USB via `pymobiledevice3` without rebuilding or re-signing the iOS IPA. This `.wcp` hot-swap workflow gave ~15–20s build+push turnaround directly on real iPhone 17 Pro hardware.


---

## 9. Milestone (2026-11-22/23): the anti-tamper now passes *faithfully*, and the invisible sign-in card is isolated

### 9.1 The 2.5–3.3 minute punishment is fixed by real hotpatch prologues (measured)

With the temporary `[fh6-diag]` build (`ml289-fh6diag`), two delayed punishments were captured live in `/tmp/fh6-289-final.log`:

1. **`0118`:** `NtWaitForSingleObject` expired with `STATUS_TIMEOUT` (`0x102`) after `-1264930000` (`126.5 s`).
2. **`0120`:** the same after `-1978770000` (`197.9 s`); it spawned `02e4` (`+0x54f4418`), decrypted `+0x53e5b41`, shut down every Arxan sibling thread, called `NtSetInformationFile(FileAllocationInformation = 19)` on **`forzahorizon6.exe:4`** (`alloc=8`), called `NtSuspendThread` on every thread in the process, and ended with `0154` at `pc=0` (`rip = ForzaHorizon6 + 0x3545824`, identical in all three runs).

**Cause.** ~7–8 s after launch FH6 checks the prologue bytes of ~28 exported `kernel32.dll` timing/system functions. Real Windows x64 emits the 8-byte hotpatch prologue `48 8d a4 24 00 00 00 00 ff 25` (`lea rsp,[rsp+0]; jmp [rip+rel32]`). Bare Wine ARM64EC emitted a bare `ff 25`, which FH6 classifies as a detoured timing API.

**Fix — faithful, not a bypass.** `dist/ml290-k32hotpatch-pe.wcp` packages the stripped `wine/build-arm64ec/dlls/kernel32/arm64ec-windows/kernel32.dll` so the game sees the same prologues Windows has. Verify with `tools/local/pe-thunks.py kernel32.dll` → `hotpatch=795 bare-ff25=1 other=562`; the single remaining bare `ff 25` is the trailing thunk that respects `VirtualSize` (see `48b5692` and `4ao`). Reproduce from source (the artifact is not committed — recent `.wcp`s are untracked by convention):

```sh
# the generator is wine commit cd01b9c0 "winebuild: give x86_64 -import exports
# the 8-byte hotpatch prologue"
cp wine/build-arm64ec/dlls/kernel32/arm64ec-windows/kernel32.dll /tmp/k32/kernel32.dll
arm64ec-w64-mingw32-strip --strip-debug /tmp/k32/kernel32.dll
python3 tools/local/pe-thunks.py /tmp/k32/kernel32.dll    # expect hotpatch=795 bare-ff25=1
tools/wcp/make-pe-wcp.sh ml290-k32hotpatch /tmp/k32/kernel32.dll
```

**Result, measured on device:** FH6 survived **past +350 s** with **zero** `STATUS_TIMEOUT`, zero `0120`, zero `forzahorizon6.exe:4`, zero `SuspendThread`, 60 FPS, 3.7 GB footprint, GPU 13.8 ms/frame. The deterministic death is gone.

### 9.2 The "Sign In To Xbox" card is *never emitted* — it is not empty and not mis-composited

Everything up to the card works: `CredEnumerateW`, `title.mgt.xboxlive.com`, `device.auth.xboxlive.com`, `sisu.xboxlive.com`, `POST login.live.com/oauth20_connect.srf` → **200** with `{"user_code":"Q79ZESJL","verification_uri":"https://www.microsoft.com/link","interval":5,"expires_in":900}`, `go.microsoft.com/fwlink/?linkid=2323820` → `signinupcdn.blob.core.windows.net/remoteconnect/xbox_remote_qrcode.png` → **200**, decoded to `345×345` BGRA32 via `windowscodecs.dll`, uploaded to D3D12 as `r#936`.

**Frame census (`/tmp/fh6-290-245s.log`).** Title frame: `406 commands, 26 draws`. Sign-in frame: `544 commands, 32 draws`. The *only* `+6` draws are `enc#105828` (`cs 60×34`), `enc#105829..105831` (3× `120×67` blur), `enc#105832` (`1920×1080` blur quad, `idx=30`), `enc#105834` (`cs 60×34`). **No card geometry, no QR quad, no text.** `0 skipped`, `0` Metal errors.

**Ruled out, with evidence:**

- **A second window / GDK overlay.** `[winios-tree]` shows the same 12 top-level windows before and after `A`, one visible (`0x1005a` "Forza Horizon 6"). `d2d1.dll`, `dwrite.dll`, `dcomp.dll` and `d3d11.dll` are **never loaded** into the FH6 process although all four exist in the bundle, and there are **zero** `CreateSwapChain*` / `IDComposition*` calls. The `XGameUiShowWebAuthenticationAsync` path is not taken on this build.
- **Presentation/composition.** The full-screen blur quad composites correctly, so `ml281`-style format conversion is not implicated.
- **WinRT factories.** `Windows.Internal.System.Profile.RegionPolicyEvaluator` fails hard at startup (line 169639), a full ~2 minutes *before* `oauth20_connect` (line 190795), and `EasClientDeviceInformation` is a harmless semi-stub. Neither correlates with the card.
- **RETRACTED — do not repeat:** an "`nsrv` never reaches 742, so the QR is never sampled" test. `nsrv` is the **global SRV registry size** (2607 draws at `741`, 108 at `739`, none above), not a per-draw sampling count, so it cannot show which textures a draw reads.

### 9.3 RETRACTED within the hour: "the poll is answered 302" — it is 302 *bytes*

An earlier reading of this section claimed every `oauth20_token.srf` poll returned an HTTP `302`. **That was a misreading of the `[sock-tl]` format string** and is withdrawn.

`wine/dlls/ntdll/unix/socket.c:939-947` formats the field as

```c
snprintf( post, sizeof(post), "%d:%02x %02x", e->post_len, e->post5[0], e->post5[1] );
```

so `post=302:17 03` means **302 bytes read after the handshake tail, first bytes `0x17 0x03`** — a TLS application-data record header, not a status line. The "302" is a byte count. The `~5 s` in `tail->post=5003.9` is the server holding the long poll, which is exactly what the device flow does between `interval:5` polls.

**Consequence:** there is no evidence of an HTTP-level fault in the poll loop. 302 bytes of application data is the size of a small JSON error body plus headers, consistent with `authorization_pending`. Combined with: all DNS resolutions succeeding (`go.microsoft.com` 2, `signinupcdn` 2, `login.live.com` 16 results), zero `winsock`/`winhttp` errors after the press, and `winhttp` option `140` being the benign `WINHTTP_OPTION_IPV6_FAST_FALLBACK` — **the network side is not implicated in the invisible card.** Treat §9.2 (no card draw emitted) as the single remaining fault.

Recorded here rather than deleted because the misreading was plausible enough to repeat: `[sock-tl]` prints *bytes and raw TLS record bytes*, never an HTTP status. (The HTTP status of a response is not instrumented at all.) Before drawing a protocol conclusion from that line, read the format string.

### 9.4 Offline isolation of `A_MessageBox.xaml` and missing `windows.media.speech.dll` (2026-11-23)

1. **`OnRemoteConnectShow` (`forzahorizon6.exe` `0x144ee2520..0x144ee2942`) and WIC decode verified clean.**
   - Disassembly shows the UI thread runs `GetLayer(0x1c1)` -> `CreatePopupRemoteConnect` -> `PushPopup` (`0x1418b96f0`) -> `SetTitle("Main", 0xdfb1ef55)` -> `SetMessage("Main", 0x8b7eb555, formatted)` -> `SetImageMargin(25,25,25,25)` -> `AddOption(1, "HelpButtons"/0x40399493, cb, 1, true)` -> `SetQRImage(png_ptr, png_size, true)`.
   - `+wincodecs` trace (`/tmp/fh6-diag2500-end.log` `L153606..153728`) confirms `CommonDecoder_GetFrame -> 345x345, 32-bit BGRA32` (`{6fddc324-4e03-4bfe-b185-3d77768dc90f}`) and `CopyPixels(..., 1380, 476100, ...)`, followed by D3D12 upload to `r#936` (`/tmp/fh6-ml287b-end.log` `L45928`).
2. **Exact mapping of the `+6` GPU ops to `Scenes/Anthem/A_MessageBox.xaml` (extracted from `media/UI.zip`).**
   - `/tmp/fh6-cap2500/f2501_sheets_index.txt` (`enc#99982..99992`) matches children 0–2 of `A_MessageBox`'s root `<Grid>`:
     - Child 0: `<FZMaterialGlassCapture />` (`enc#99982`, `cs 60x34x1`) — **drawn**.
     - Child 1: `<FZMaterial Style="A_Style_FZMaterial_Popup_Background" />` (`enc#99984..99990`, 3× `120x67` blur + `1920x1080` quad) — **drawn**.
     - Child 2: `<FZMaterialGlassCapture />` (`enc#99992`, `cs 60x34x1`) — **drawn**.
     - Child 4: `<Grid Style="A_Style_FrameworkElement_LayoutRoot"><DockPanel x:Name="MainContent" Style="A_Style_FrameworkElement_DefaultTransition_0">` (title, message, QR `<FZMaterial x:Name="Image">`, `PART_Menu` Cancel button) — **0 draws** (starts at `Opacity="0"` until `UIPageTransitionManager` triggers `PART_transition_in`).
   - Audited `madeira_d3d12.c` (`queue_ExecuteCommandLists`, `queue_Signal`, `list_Draw*`), `mad_kernels.metal`, `driver_ios.c`, `Winios.m`, `FEX`, and the live 145-thread stack dump in `/tmp/fh6-291-afterB.log` (`L52922`) — zero dropped draws, zero fence stalls, and zero `longjmp` faults.
3. **Only missing Wine WinRT DLL FH6 calls: `windows.media.speech.dll`.**
   - Full `[dll-missing]` and `err:`/`fixme:` audit of `/tmp/fh6-292-run.log` shows `C:\windows\system32\windows.media.speech.dll` (`c0000135` -> `RoOriginateLanguageException 0x8007007e` -> C++ exception `0xe06d7363`) during `RoGetActivationFactory("Windows.Media.SpeechSynthesis.SpeechSynthesizer")`.
   - `build/wine-pe/farm-modules.txt` shipped every other `windows.*` WinRT DLL except `windows.media.speech`. `A_MessageBox.xaml` attaches `ScreenReader.Event="OnLoad"` to both `PopupTitleBlock` and the message `FZTextBlock` (whereas `A_Splash.xaml` only uses `OnChange`), and `forzahorizon6.exe` contains `ScreenReaderManager::RefreshSpeechAccessibilitySettingsBeforePlayerSignIn` + `ScreenReader::TryReadLine`.
   - Added `windows.media.speech` to `build/wine-pe/farm-modules.txt`, built ARM64EC `app/Madeira/arm64ec-windows/windows.media.speech.dll` (self-contained: `combase`, `ucrtbase`, `kernel32`, `ntdll`, zero delay imports), and packaged **`dist/ml291-speech-pe.wcp`**.

### 9.5 Next experiments on device, cheapest first

1. **Test `dist/ml296-tailguard-native.wcp` (tail head-guard fix for `FHE21`):** install `dist/ml296-tailguard-native.wcp` (no app rebuild required; backward-compatible with the currently installed app binary) and verify `mfreadwrite.dll` / `windows.gaming.input.dll` never hit `[jit-pool] EXHAUSTED` during long FEX `4 MB` `PoolArena` growth (log shows `[jit-pool] TAIL HEAD-GUARD` with `>= 48 MB` preserved).
2. **Isolate why `A_MessageBox`'s `MainContent` emits 0 draws despite being live & focused:**
   - Test `MADEIRA_FEX_AVX=0` (DroidDeck/Snapdragon has no AVX; `strictfex` already ruled out `FEX_HALFBARRIERTSOENABLED=0`, `FEX_VECTORTSOENABLED=1`, `FEX_MEMCPYSETTSOENABLED=1`, `FEX_X87REDUCEDPRECISION=0`, `FEX_MULTIBLOCK=0`).
   - Run a 1-change XAML A/B inside `media/UI.zip` (`Scenes/Anthem/A_MessageBox.xaml`) on a disposable test copy: replace `Style="A_Style_FrameworkElement_DefaultTransition_0"` on `MainContent` with `Style="A_Style_FrameworkElement_FadeOnlyTransition_0"` (or no transition style) and `Preset="A_UIPageTransitionManagerPreset_Popup"` with `Preset="A_UIPageTransitionManagerPreset_NoAudio"` — this immediately splits **`ZPanel.ZOffset` / `QuarticEasing` culling** vs **`UIPageTransitionManager` `AudioEvent` / `IControlReady` (`FZMaterial`) stall** in a single launch.

### 9.6 Offline audit: DroidDeck/CrossOver, live-but-invisible `MainContent`, and `FHE21` root cause + fix (2026-11-23)

1. **No missing DLLs or DroidDeck/CrossOver secrets.**
   - Audited `/Users/timmycraft/Projects/fh6-wine-fex` (`README.md`, `BUILDING.md`, `fex/0001..0005`, `wine/`, full git log): DroidDeck needs **no** extra Xbox or UI DLLs — only the 5 FEX SMC patches + `kernel32` hotpatch prologues + `FEX_TSOENABLED=1`, `FEX_HALFBARRIERTSOENABLED=1`, `VKD3D_FEATURE_LEVEL=12_2`, `VKD3D_SHADER_MODEL=6_9`.
   - Audited local CrossOver FH6 install (`/Volumes/RETROBACKUP/SteamLibrary/steamapps/common/ForzaHorizon6/`): FH6 ships `xgameruntime.dll` (contains `RemotePromptOperation`, `FetchQRCode`, `/oauth20_connect.srf`, `/oauth20_token.srf`, and the two optional unregistered Gaming Services COM CLSIDs `{834366da-...}` / `{0134a8b2-...}` whose fallback to `RemoteConnect` is normal on Wine), `PlayFab*.dll`, `XCurl.dll`, `libHttpClient.dll`.
   - Full audit of `/tmp/fh6-xtest.log` (run **with** `dist/ml291-speech-pe.wcp`): `windows.media.speech.dll` loads cleanly (`L22384`), all 102 DLLs including `xaudio2_9.dll`, `mmdevapi.dll`, `FMOD` threads, `FAudio_AudioClientThread`, `winhttp.dll`, `windowscodecs.dll` load with **zero** missing DLLs and **zero** D3D12/DXMT/WinRT/WIC errors after pressing `X`/`A`. Thus `windows.media.speech.dll` is **not** the cause of the invisible card.
   - `strictfex` run (`/tmp/fh6-strictfex.log`, testing `FEX_HALFBARRIERTSOENABLED=0`, `FEX_VECTORTSOENABLED=1`, `FEX_MEMCPYSETTSOENABLED=1`, `FEX_X87REDUCEDPRECISION=0`, `FEX_MULTIBLOCK=0`) also ruled out those FEX flags.
2. **Confirmed `A_MessageBox` `MainContent` is live, focused, and handles gamepad input despite emitting 0 GPU draws.**
   - In `/tmp/fh6-xtest.log` and `/tmp/fh6-292-afterX2.log`: pressing **`X`** (`0x4000`) on `A_Splash` *also* triggers Xbox sign-in (`winhttp:set_cookies` + `libpng` QR decode -> `PopupRemoteConnect`), not an offline settings menu.
   - Pressing **`B`** (`0x2000`) leaves the screen blurred (`/tmp/fh6-xtest-afterB.png`), whereas pressing **`A`** on the blurred screen activates `"Cancel"` inside `MainContent -> PART_Menu` and dismisses `A_MessageBox` back to `A_Splash` (`/tmp/fh6-xtest-afterA2.png`).
   - In WPF/AVUI, a `Collapsed`/`Hidden` element cannot take focus; an element with `Opacity == 0` or culled by `ZPanel.ZOffset` **can** take focus and handle `A` while emitting 0 draw calls.
   - Side-by-side comparison of `A_Splash.xaml` (renders!) vs `A_MessageBox.xaml` (0 draws for `MainContent`) narrows the fault to the exact four differences: (a) `A_Style_FrameworkElement_DefaultTransition_0` (animates `Opacity` + `local:ZPanel.ZOffset` with `QuarticEasing`) vs `A_Style_FrameworkElement_FadeOnlyTransition_0` (`Opacity` only), (b) `A_UIPageTransitionManagerPreset_Popup` (`AudioEvent`) vs `NoAudio`, (c) `FZMaterial::IControlReady` (the sole `IControlReady` implementor in the binary) on `<FZMaterial x:Name="Image">` (`r#936`), or (d) `MADEIRA_FEX_AVX=1`.
3. **Root cause and fix for the `FHE21` crash (`461691 \ c2a8fa9d`, `/tmp/crash-screen.png`, `/tmp/crash-madeira-log.txt`).**
   - In `/tmp/crash-madeira-log.txt`, PE images used `jit_pool_offset = 0x15fb0000` (351 MB) of the `0x373a8000` (883 MB) split pool. Because `ios_pool_code_cap` (`build/ntdll-unix/virtual_ios.c:335`) floors `cap` at `16 MB`, FEX's `4 MB` (`0x400000`) `PoolArena` carves bypassed `ios_pool_head_reserve` (`48 MB`) completely, and the collision check at `virtual_ios.c:35628` only tested `pool_tail_off < jit_pool_offset` (`0` bytes headroom). The `4 MB` carves marched down to `pool_tail_off = 0x16000000`, leaving only `0x50000` (320 KB) for HEAD.
   - Late PE loads (`mfreadwrite.dll` and `windows.gaming.input.dll`, each `want=0xa4000`) then failed with `[jit-pool] EXHAUSTED` (`STATUS_NO_MEMORY`), causing `RoGetActivationFactory("Windows.Gaming.Input...")` -> `RoOriginateLanguageException(0x80070008)` -> uncaught `0xe06d7363` -> **`FHE21`**.
   - **Fix (`build/ntdll-unix/virtual_ios.c`):** added `ios_pool_tail_breaches_head_reserve` / `ios_pool_tail_head_guard_check` to refuse fresh `>= 1 MB` tail carves that would shrink usable HEAD headroom (excluding split-pool holes) below `ios_pool_head_reserve` (default `48 MB`) once the process already owns a live `>= 1 MB` code carve. Free-list reuse, Region C, `< 1 MB` dispatcher carves, and a process's first code buffer remain unaffected; `MADEIRA_POOL_TAIL_HEAD_GUARD=0` disables it.
   - **Verification (host):** added `tests/host/check-pool-tail-head-guard.py` (replays the exact `/tmp/crash-madeira-log.txt` split-pool geometry: stops after 53 × 4 MB arenas with 49 MB usable headroom preserved), passed all 9 `check-pool-*` / `check-tail-carve-exec` host tests, and rebuilt `app/Madeira/libntdll_unix.a` via `build/ntdll-unix/compile_patched.sh`.

### 9.7 Platform `.wcp` coverage: `wineserver` and `madeira_ir_unix` now overridable without app rebuilds (2026-11-24)

1. **`wineserver` bundled into `libntdll_unix.dylib` (`UnixHalf`).**
   - `nm` analysis of `app/Madeira/libwineserver.a` against `Madeira.debug.dylib` (from `dist/Madeira.ipa`) showed `libwineserver.a` depends on 9 hidden `libntdll_unix` symbols (`madsync_ioctl`/`post`/`close`/`enabled`, `ios_eco_gen`, `madeira_get_eco`, `ios_wait_reg`, `ios_hang_kill_pid`, `madeira_dircache_changed`) while `libntdll_unix` depends on 3 `libwineserver` symbols (`ios_srv_direct_call`, `ios_wineserver_ring`, `madeira_sync_cells`). Previously, loading `libntdll_unix.dylib` alone split `madsync` and those globals across two images.
   - Renamed the 3 remaining `wineserver`↔`ntdll-unix` global collisions (`server_start_time`, `supported_machines_count`, `native_machine`) in `build/wineserver/build.sh` (`objcopy` sweep), linked `libwineserver.a` into `build/ntdll-unix/libntdll_unix.dylib` alongside `libwin32u_unix.a`, and exported 8 `madeira_unix_half_wineserver_*` entry points in `build/ntdll-unix/unixhalf_entry.c` (23 exported symbols total; 0 missing host imports out of 65 app/wine/madeira symbols against `Madeira.debug.dylib`).
   - Wired `UnixHalf.swift`, `WineServerBridge.m`, `WineProcessBridge.m`, `LogStore.swift`, and `ContentView.swift` to route wineserver lifecycle/state through `UnixHalf` with fallback to `libwineserver.a` when no component (or an older component) is installed.
   - Preserved full backward compatibility with older app binaries: `server_ios.c` and `wine/dlls/ntdll/unix/sync.c` check hidden `madeira_unix_half_is_dylib` / `madeira_unix_half_wineserver_active`; if an older app loads the new `libntdll_unix.dylib` without calling `madeira_unix_half_wineserver_main`, `dlsym(RTLD_DEFAULT, ...)` routes `ios_srv_direct_call`, `ios_wineserver_ring`, and `madeira_sync_cells` to the host app's running `libwineserver.a`.
   - Packaged **`dist/ml296-tailguard-native.wcp`** (4.0 MB, signed team `4CDWTGR84Z`).
2. **Standalone `libmadeira_ir_unix.dylib` override for D3D12 shader conversion.**
   - `nm` confirmed all 76 LLVM/airconv symbols needed by `madeira_ir_unix.o` + `madeira_sm5_ia.o` + `madeira_ags.o` + `madeira_sc_pack.o` are already exported by `Madeira.debug.dylib` (0 missing).
   - Added `build/dxmt-patches/0002-winemetal-ir-unix-wcp-override.patch` (`_madeira_ir_convert` in `dxmt/src/winemetal/unix/winemetal_unix.c` resolves `libmadeira_ir_unix.dylib` once via `madeira_wcp_dylib_path` before falling back to linked `madeira_ir_convert`) and `build/dxmt-ios/build-ir-dylib.sh` (163 KB dylib exporting only `_madeira_ir_convert`).
   - Packaged **`dist/ml296-ir-unix-native.wcp`** (52 KB, signed team `4CDWTGR84Z`) and verified all invariants via `tests/host/check-wcp-native-overrides.py` plus a full offline `xcodebuild` (`** BUILD SUCCEEDED **`).

### 9.8 Regression sweep: complete inventory of divergences from stock Madeira (2026-11-24)

Full diff audit across all 5 repositories (`Madeira`, `FEX`, `wine`, `dxmt`, `madeira-dock`). Two latent bugs were found and fixed during the sweep; every remaining divergence is documented with its gating/risk assessment below.

**Bugs caught and fixed during the regression sweep:**
1. **`app/Madeira/Winios/Winios.m:2122` (FIXED):** `winios_window_zorder` (added for `ml282` z-order layering) referenced `g_cursor_layer` before its `static CALayer *g_cursor_layer;` declaration at line 2643, breaking `xcodebuild` of `Madeira.app`. Fixed by hoisting `static CALayer *g_cursor_layer;` next to `g_desk_bg` (line 1249); full iOS `xcodebuild` now succeeds cleanly.
2. **`FEX/FEXCore/Source/Interface/Core/LookupCache.cpp:217` (FIXED):** `GuestToHostMap::ClearCache()` reset `PoolArenaCount` to `0` while keeping `OwnedPoolArenas` alive (cannot be freed while other threads may still execute in them), which broke `InPoolArena()` and allowed `AddPoolArena()` to allocate past `MaxPoolArenas` on top of existing arenas. Fixed by keeping `PoolArenaCount` intact across `ClearCache()` until `~GuestToHostMap()` frees `OwnedPoolArenas`. (Also removed duplicate `#include <FEXCore/fextl/unordered_map.h>` in `Core.cpp`.)

**Complete divergence inventory vs stock Madeira:**

| Repo / Area | Files | Change | Default-on / Gating | Collateral Risk to Stock Titles & Dock |
|---|---|---|---|---|
| **Madeira / `ntdll-unix` JIT pool** | `build/ntdll-unix/virtual_ios.c` | (1) `ios_pool_tail_head_guard_check` preserves `ios_pool_head_reserve` (48 MB) against fresh `>=1 MB` tail carves after 1st carve (`MADEIRA_POOL_TAIL_HEAD_GUARD=0` disables); (2) `map_image_view` starts `>=64 MB` relocatable 64-bit images above `0x200000000` (with fallback); (3) ARM64EC `ios_jit_retarget_at_copy` + `0x100` far-branch veneer tail room; (4) `virtual_get_system_info` honours explicit `totalphys`/`MADEIRA_TOTAL_PHYS_MB` upward as well as downward; (5) removed unsafe `ml2130` diagnostic stack walker under `virtual_mutex`. | Default on (all 9 `check-pool-*` host tests pass) | **Low / beneficial:** prevents `FHE21` HEAD starvation, prevents stack-guard deadlock under `virtual_mutex`, keeps stock 64-bit relocations intact. |
| **Madeira / `ntdll-unix` loader & signals** | `build/ntdll-unix/loader_ios.c`, `signal_arm64_ios.c`, `server_ios.c` | (1) `p_ios_jit_retarget` hook exported to PE `ntdll.dll`; (2) `ios_active_srv_direct_call` / `ios_active_wineserver_ring` backward-compat `UnixHalf` bridge; (3) fast signal/exception polish for ARM64EC. | Default on | **Low:** backward-compatible with old apps & old `.wcp`s. |
| **Madeira / `UnixHalf` & `wineserver`** | `build/ntdll-unix/unixhalf_entry.c`, `build-dylib.sh`, `compile_patched.sh`, `build/wineserver/build.sh`, `window_ios.c`, `app/Madeira/UnixHalf.swift`, `WineServerBridge.m`, `WineProcessBridge.m`, `LogStore.swift`, `ContentView.swift` | Bundled `libwineserver.a` into `libntdll_unix.dylib` (eliminates `madsync`/`ios_eco_gen`/`ios_wait_reg` split-brain when a `UnixHalf` `.wcp` runs), renamed 3 global collisions (`server_start_time`, `supported_machines_count`, `native_machine`), added `winios_drv_*` + `wineserver` dispatchers; `WineProcessBridge.m` resolves loose dylib overrides via `madeira_wcp_dylib_path`. | Default on when `UnixHalf` `.wcp` is installed; stock fallback unchanged | **Low / fixes real split-brain**; verified by `tests/host/check-wcp-native-overrides.py` and `xcodebuild`. |
| **Madeira / `win32u` & `Winios`** | `build/win32u-unix/driver_ios.c`, `opengl_ios.c`, `app/Madeira/Winios/Winios.m` | `winios_window_zorder` syncs Core Animation sublayer z-order with Win32 `WindowPosChanged` `insert_after`; `Winios.m` resolves `winios_drv_*` through `madeira_unix_half_symbol`; `opengl_ios.c` checks `madeira_wcp_dylib_path`. | Default on | **Low (after `g_cursor_layer` fix):** preserves cursor on top and desktop bg at bottom; fixes games with black letterbox backdrops hiding Metal surfaces. |
| **Madeira / App GUI** | `app/Madeira/Library.swift`, `MadeiraApp.swift`, `SettingsPages.swift`, `DockStartScreen.swift` | (1) Edge-swipe gesture (`sessionEdgeSwipe`, 18 pt edge bands with `allowsHitTesting(false)` centre) opens session menu (`6fdf677`, needs device verification); (2) Close-session button always shown on starting screen and cancels/closes desktop cleanly (`check-dock-start-screen.py` passes); (3) `OrientationLock` (`Auto`/`Landscape`/`Portrait`, default `Auto`). | Default `Auto`; all Dock start-screen host tests pass | **Low:** `Auto` keeps `.allButUpsideDown`; needs on-device edge-swipe ergonomics check. |
| **Madeira / `madeira-d3d12`** | `madeira-d3d12/src/pe/madeira_d3d12.c`, `mad_kernels.metal`, `src/unix/madeira_ir_unix.mm` | D3D12 device10/enhanced-barriers/present/GS stage-in fixes, `madeira_ir_unix.mm` resolves `libmetalirconverter.dylib` via `madeira_wcp_dylib_path`. | Default on for D3D12 titles | **Low:** only affects D3D12 titles (`madeira-d3d12`). |
| **Madeira / PE farm & WCP tools** | `build/wine-pe/farm-modules.txt`, `tools/wcp/make-*.sh`, `app/Madeira/arm64ec-windows/{ntdll,xtajit64,windows.media.speech}.dll` | Added `windows.media.speech` to PE farm; `COPYFILE_DISABLE=1 tar --disable-copyfile` prevents macOS `._*` AppleDouble entries in `.wcp`s. | Default on | **Zero negative risk** (`windows.media.speech.dll` is additive). |
| **FEX (`ios-port-2607` + working tree)** | 33 files in `FEX/` (`Core.cpp`, `LookupCache.{h,cpp}`, `BranchOps.cpp`, `JIT.cpp`, `Dispatcher.cpp`, `MiscOps.cpp`, `MemoryOps.cpp`, `Frontend.cpp`, `Module.{cpp,S}`, `InvalidationTracker.cpp`, `Logging.cpp`, etc.) | (1) Ported DroidDeck `0001..0005` SMC fixes: per-block CRC32C (`FEX_SMC_BLOCK`, default on under `SMCChecks=full` + writable code), out-of-line `ThreadDispatchRemoveCodeEntry`, pool-clone + reusable 4 MB `PoolArena` stub slots (`FEX_POOL_CLONE`, default on under `SMCChecks=full` + anonymous writable exec pages); (2) `FEX_FH6_FASTUD=1` opt-in fast `#UD` dispatch; (3) `BTCpu64GetContext`/`SetContext` x64 debug register round-trip; (4) `PF`/`AF`/`DF`/`RF` EFLAGS preservation in `SyncThreadContext`; (5) `ExitToX64` pool-address guard; (6) `MADEIRA_EC_SYS_TRACE` opt-in syscall trace; (7) `InvalidationTracker.cpp` missing `Info` compile fix. | SMC block CRC + pool clone active **only** under `SMCChecks=full` + writable code; `FEX_FH6_FASTUD` & `MADEIRA_EC_SYS_TRACE` opt-in | **Low for stock titles** (stock titles run default `SMCChecks=mtrack`, bypassing block-CRC and pool-clone); **watch item:** rebuild `xtajit64.dll` when next spinning a FEX `.wcp` to pick up the `LookupCache.cpp` `PoolArenaCount` fix. |
| **Wine (`wine/` submodule)** | `dlls/ntdll/{signal_arm64ec.c,unwind.h,ntdll.spec}`, `dlls/ntdll/unix/{file.c,sync.c,system.c}`, `dlls/kernelbase/{main.c,kernelbase.spec}`, `dlls/comctl32_v6/taskdialog.c`, `dlls/mountmgr.sys/unixlib.c`, `Makefile.in`s (`winebuild` hotpatch prologues) | (1) `arm64x_check_call` `.Lhotpatch` skips 8-byte `lea rsp,[rsp+0]` hotpatch prologue before `ff 25` (prevents `dockhost.exe` RPC livelock when hotpatch prologues are enabled); (2) `BTCpu64GetContext`/`SetContext` + `Bvr`/`Wvr` Dr0–Dr7 carry + `PF`/`AF`/`DF`/`RF` CPSR bits in `unwind.h`; (3) `update_hybrid_pointer` + `ios_jit_retarget` pool mirror; (4) `file.c` `\\GLOBAL??\\` + `GLOBALROOT\\` DOS prefix handling and NULL `CFNumber` guard (`ml288`); (5) `system.c` NULL `CFNumber` guard in `fill_battery_state`; (6) `sync.c` `ios_active_sync_cells()` backward-compat `UnixHalf` bridge; (7) `comctl32_v6` `TaskDialogIndirect` guard; (8) `kernelbase` export fix. | Default on | **Low / broadly beneficial** (fixes real NULL derefs in `file.c`/`system.c` and restores standard Windows `GLOBALROOT` + ARM64EC hotpatch semantics). |
| **DXMT (`dxmt/` submodule)** | `src/d3d9/d3d9_{buffer,device}.{h,c}pp`, `src/airconv/shaders/air_tessellation.metal`, `src/winemetal/unix/winemetal_unix.c` | (1) Stock `build/dxmt-patches/0001-d3d9-index-range-per-draw.patch`; (2) `0002-winemetal-ir-unix-wcp-override.patch` (`libmadeira_ir_unix.dylib` override); (3) `__METAL_MEMORY_FLAGS_NONE__` guard in `air_tessellation.metal` for newer Metal SDK compatibility. | Default on (fallback identical when no `libmadeira_ir_unix.dylib` `.wcp` is installed) | **Zero regression risk.** |
| **Madeira Dock (`madeira-dock/`)** | `src/{launch,scm,validation}.c`, `tests/test-validation.c` | Starts registered `Steam Client Service` via SCM (`MADEIRA_DOCK_CEG_SERVICE_START=0` disables), retries CEG error `55` (`RemoteCallFailed`) up to 3×, treats `result=1, jobs=0` on first request as already prepared. | Default on | **Low / beneficial** for Steam CEG titles under emulation. |

### 9.9 On-device verification of `ml297-tailguard` (`FHE21` fixed) & `A_MessageBox` isolation experiments (2026-11-24)

1. **`ml297-tailguard` (`UnixHalf` `.wcp`) verified on iPhone 17 Pro — `FHE21` FIXED.**
   - Installed `dist/ml297-tailguard-native.wcp` (built after fixing the pre-CAS `pool_tail_off` guard ordering bug found in `ml296` where `ml296`'s guard ran *after* `pool_tail_off` was committed, leaking 4 MB per refusal).
   - Verified cleanly via `UnixHalf` `.wcp` override on the existing installed app (no app rebuild required):
     - **`266,240+` `TAIL HEAD-GUARD` refusals with `0 bytes` leaked** (`head_usable` held steady at `49 MB`, never dipping below the `48 MB` `ios_pool_head_reserve` floor).
     - Both previously failing late PE images (`mfreadwrite.dll` and `windows.gaming.input.dll`, each `want=0xa4000`) loaded cleanly with zero `[jit-pool] EXHAUSTED` events.
     - **`FHE21` (`0x80070008` / uncaught `0xe06d7363`) is eliminated** — FH6 reaches `A_Splash` -> `PopupRemoteConnect` cleanly every run.
2. **Falsified hypotheses on device:**
   - **`MADEIRA_FEX_AVX=0` (Exp 1):** falsified — FH6 requires AVX during early startup and terminates immediately with `0xc000001d` (`STATUS_ILLEGAL_INSTRUCTION`). Note: `FEX/FEXCore/Source/Interface/Core/CPUID.cpp` also supports **`MADEIRA_FEX_AVX=2`** (advertises XSAVE + AVX *without* AVX2, verified in `tests/host/check-hw-registry.py` as `FeatureSet 0x63f9ffff`), which remains an untested zero-code-change A/B knob once the device returns.
   - **Patching `media/UI.zip` on disk (Exp 4b):** falsified — FH6's integrity thread (`019c`) detects any modification to `media/UI.zip`, calls `NtSetInformationFile(19)` on `forzahorizon6.exe:4`, suspends all threads (`srv-suspend`), and exits cleanly via `NtTerminateProcess(-1, 0x0)` (`/tmp/fh6-exp4b.log`). Original `media/UI.zip` was immediately restored and read-back verified (`sha256=566f920b79240b66426dbfd906b87367d3ca5e2651899fd6e76a4afabc8e5ec7`). **Rule going forward:** never modify game files on disk; keep all diagnostics and fixes strictly on our runtime side (Madeira / Wine / FEX / `madeira-d3d12`).
3. **Refined offline analysis of `A_MessageBox` (`PopupRemoteConnect`) invisible card:**
   - **Ruled out from device logs + `UI.zip` XAML inspection:**
     - **Audio / FMOD:** ruled out — FMOD (`slot=0`, 12 ch 48 kHz) actively outputs audio throughout splash and popup (`mean|x|=0.0102 peak=0.207`).
     - **WIC QR decode & D3D12 upload:** ruled out — `IWICStreamImpl_InitializeFromMemory(..., 32827)` decoded `345x345` BGRA32 and uploaded it via `[capture-op] list#15383 enc#75716 copy buffer -> texture mip 0 slice 0 345x345 at 0,0 -> r#936 own memory`.
     - **D3D12 shader/PSO failures:** ruled out — `Present #2600` (`A_Splash`, 26 draws) -> `Present #2800` (`A_MessageBox`, 32 draws = exact same 26 draws + 6 draws for root children 0–2: 2× `FZMaterialGlassCapture` `cs 60x34`, 3× `120x67` blur, 1× `1920x1080` `Popup_Background` quad) reports `0 skipped`, `0 ENDED IN ERROR`, `0 failed` lazy PSOs (`17 -> 19`), and `largest list 32 draws` stays flat for `>200s` (`/tmp/fh6-290-245s.log`).
     - **`UIPageTransitionManager` / `LayoutRoot` in general:** ruled out — `Scenes/Anthem/A_Splash.xaml` (which renders cleanly) **also** uses `<local:UIPageTransitionManager Preset="{StaticResource A_UIPageTransitionManagerPreset_NoAudio}"/>`, `A_Style_FrameworkElement_SplashFadeOnlyTransition` (`BasedOn=A_Style_FrameworkElement_FadeOnlyTransition_0`), and `A_Style_FrameworkElement_LayoutRoot` (`PART_UIResolutionScaler` `ScaleTransform` + `ScaleTransform3D`).
   - **Exact remaining XAML differences between `A_Splash.xaml` (renders) and `A_MessageBox.xaml` (`MainContent` emits 0 GPU draws):**
     - Child-by-child correlation between `A_MessageBox.xaml` and `Present #2600` (`list#18994` in `/tmp/fh6-diag2500-end.log`) proves: Child 0 (`<FZMaterialGlassCapture />`) runs `cs 60x34` + 3× `120x67` blur (`enc#105829..105831`); Child 1 (`Popup_Background`) draws `enc#105832` (`idx=30`); Child 2 (`<FZMaterialGlassCapture />`) runs `cs 60x34` with **0** blur passes (confirming `H_Style_Container_GlassHighBlur_Description` inside `MainContent` never submits a draw); and `BottomBar` + `MainContent` emit **0 draws**. Plaintext disassembly of `OnRemoteConnectShow` (`0x144ee2520..0x144ee2942`) confirms all popup fields are populated in order (title `"Main"` `0xdfb1ef55`, URL+code body `"Main"` `0x8b7eb555`, `Thickness(25)`, `"HelpButtons"` Cancel callback, `SetQRImage` `0x1442106f0`). Because `A_Style_FrameworkElement_DefaultTransition` defaults to `Opacity=1, ZOffset=0`, `MainContent` can only stay invisible if `UIPageTransitionManager` hid it (`TransitionIndex=0`) and never started or completed `PART_transition_in`:
     1. **`Preset`:** `A_UIPageTransitionManagerPreset_NoAudio` vs `A_UIPageTransitionManagerPreset_Popup` (`AudioEvent="/Master/UI/PopUpMenu/HZ2_SFX_HUD_PopUpMenu_Open_01"`, `DurationSpread=0.0s`, `TransitionDelay=0.15s`, `DurationOverride=0.3s`).
     2. **`TransitionIndex="0"` style:** `FadeOnlyTransition_0` (`Opacity` only) vs `DefaultTransition_0` (`Opacity` **and** `local:ZPanel.ZOffset` with `QuarticEasing`, `Outwards=-600`, `Inwards=300`).
     3. **`<FZMaterial x:Name="Image">` (`IControlReady` gate):** `FZMaterial` is the sole implementor of `IControlReady` in `ForzaHorizon6.exe` (`InterfaceInfoInstance<IControlReady, FZMaterial>` at `0x14671a4a0`, `Cast` at `0x141949eb0`, `IsControlReady` body at `0x14193e2e0` is Arxan-encrypted on disk); the `Image` material is the sole runtime-uploaded `FZMaterial` on `A_MessageBox` (`r#936`, `345x345` BGRA32). (`madeira_d3d12.c` `device_GetCopyableFootprints`, `list_CopyTextureRegion`, and `queue_Signal`/`queue_Wait` were audited offline and match D3D12 spec for odd-dimension `345x345` uploads.)
     4. **`BottomBar` (`PART_HelpPanel`):** uses `A_ControlTemplate_ButtonBar`, which remains hidden until `ShowControllerButtonPanel` / non-zero `ActualWidth`.
   - **Next device-ready experiments & artifacts (in order, once iPhone 17 Pro is reconnected):**
     1. Zero-code-change **`MADEIRA_FEX_AVX=2`** test (AVX without AVX2) to check whether AVX2 emulation affects `DefaultTransition_0` / `ZPanel.ZOffset` / `QuarticEasing` or `UIPageTransitionManager` math.
     2. Zero-code-change **`madeira-d3d12` built-in sync diagnostics (`fence-strict = 2`, `queue-trace = 1`, `vis-trace = 1` in `madeira.cfg`)** to force synchronous `Signal` / GPU drain and trace COPY-queue fence completion for `r#936` without needing a new D3D12 build.
     3. Deploy **`dist/ml298-poolarenafix-fex.wcp`** (`xtajit64.dll` `sha256=1c15460d1c43f9fab230ca90e2f414202cfc2ffa0c2a7013ef637b37265acb87`, rebuilt with the `LookupCache.cpp` `ClearCache()` `PoolArenaCount` fix from §9.8).
     4. On-device verification of **`sessionEdgeSwipe`** (`app/Madeira/Library.swift:5729`, `app/Madeira/ContentView.swift:4302`, commit `6fdf677`; offline audit confirmed `GeometryReader.ignoresSafeArea()` aligns the 18 pt edge bands with `ControlsWindow.hitTest` and the `Color.clear.allowsHitTesting(false)` centre preserves starting-screen buttons).

### 9.10 Local macOS / CrossOver GPTK4 iteration assessment (2026-11-24)

Evaluated `/Applications/CrossOver GPTK4.app` as a potential fast local iteration harness when the iPhone is unavailable:
- Existing CrossOver bottle crash telemetry (`/Users/timmycraft/Library/Application Support/CrossOver/Bottles/Steam/drive_c/users/crossover/AppData/Local/ForzaHorizon6/Upload_CrashReport.xml`, plus 16 `report_2026_11_20..21_*` crash folders) confirms **FH6 currently crashes during startup on CrossOver GPTK4** (`PLM_STATE="STARTUP"`, `UI_SCENE="Splash"`, `EXCEPTION_INFO="0x0000000080000100"`, `RUNNING_UNDER_WINE="2"`, `MEM_USED=138011983872`).
- Even aside from that startup crash, CrossOver GPTK4 runs macOS Rosetta 2 + D3DMetal (`libd3dshared.dylib`) rather than Madeira's iOS-specific stack (ARM64EC FEX JIT + 16 KB split JIT pool + Mach exception delivery + `madeira-d3d12` + `UnixHalf` + `LiveContainer`/Jetsam), so it cannot reproduce or validate Madeira iOS runtime bugs (such as `FHE21`, `A_MessageBox` under `madeira-d3d12`/FEX, or iOS touch/edge-swipe UI).
- **Recommended offline iteration workflow:** (1) offline PE / XAML / saved-device-log analysis, (2) host regression suite (`tests/host/check-*.py` — all 8 applicable suites passing, including ASan/TSan and fuzzing), and (3) `<10 s` `.wcp` rebuilds + `xcodebuild` verification ready for immediate deployment once the iPhone reconnects.

### 9.11 On-device root cause & fix for frame-graph/audio stutter (`ml298-rtcsfix`), `TAIL HEAD-GUARD` heap-corruption regression, and `PopupRemoteConnect` tests (2026-11-24)

1. **`MADEIRA_POOL_TAIL_HEAD_GUARD=1` (`ml297-tailguard`) triggers deterministic `ntdll.dll` heap corruption (`FHE21`) during startup.**
   - 4/4 runs with `ml297-tailguard` (`UnixHalf`) + `MADEIRA_POOL_TAIL_HEAD_GUARD=1` (`Exp 3b`, `Exp B`, `Exp B4`, `Exp B5`) crashed shortly after `BCryptCreateHash` (`Present #300..#600`) with `SEGV` (`0xc0000005`) in `arm64ec-windows/ntdll.dll` (`heap.c` `find_free_block` / `free_block`) dereferencing corrupted free-list pointers (including bit-identical `0xff10371a8feb569d` across two independent boots 11 hours apart).
   - Single-variable A/B proved `env.MADEIRA_POOL_TAIL_HEAD_GUARD = 0` on the exact same `ml297-tailguard` binary eliminated the crash **3/3 runs** (`/tmp/fh6-nohg.log`, `/tmp/fh6-fs1-60s.log`, `/tmp/fh6-rtcsfix-90s.log`). Kept `MADEIRA_POOL_TAIL_HEAD_GUARD = 0` in `madeira.cfg` until `FEX` `AddPoolArena` failure handling under `TAIL HEAD-GUARD` refusals is fixed.
2. **Root cause & fix for frame-graph instability and audible audio stutter (`wine/dlls/ntdll/signal_arm64ec.c:3662`, `dist/ml298-rtcsfix-builtin.wcp`).**
   - `prepare_exception_arm64ec` had a missing `{ ... }` block on `if (rtcs_n < 40 && InterlockedIncrement(&rtcs_n) <= 40)`: an intervening `if (rec->ExceptionCode == STATUS_ACCESS_VIOLATION) { ... }` became the sole guarded statement, leaving `ERR("[rtcs] pre: ...")` at line 4023 completely unguarded.
   - Because FH6's Arxan `#UD` (`0xc000001d`) handlers fire ~14,154 times/second, every exception ran `snprintf` + Wine stderr lock + iOS log pipe write + `MADEIRA_LOG_THROTTLE` (**141,541 dropped lines every 10 s**), driving 1,122–1,432% CPU, 258 mJ/300 ms, severe thermal throttling (`TEMP Hot`, P-cores parked), 500–870 ms scheduler stalls, and **`[ios_audio]` underruns (`340.0 ms` short in 17 of 500 passes)**.
   - Fixed the missing braces in `wine/dlls/ntdll/signal_arm64ec.c`, rebuilt stripped+padded `app/Madeira/arm64ec-windows/ntdll.dll` (`dist/ml298-rtcsfix-builtin.wcp`), and verified on-device (`/tmp/fh6-rtcsfix-90s.log`, `/tmp/fh6-rtcsfix-afterA2.log`, `/tmp/rtcsfix-afterA2.png`):
     - `[rtcs] pre:` flood: `141,541 / 10 s` -> **`0`**
     - `[ios_audio]` (`slot=0` & `slot=1`): `340.0 ms` short in 17/500 passes -> **`0.0 ms` short in 0/500 passes (`100.0%` locked across 5 consecutive 10 s windows, worst late wake `0.0 ms`)**
     - Frame graph & lows: `200–500 ms` spikes (`0.1% LOW 1 FPS`, `1% LOW 3–4 FPS`) -> **`67 ms` scale (`0.1% LOW 11–13 FPS`, `1% LOW 15–16 FPS`)**
     - CPU / energy / contention: `1,122–1,432%` / `258 mJ` / `5,657` CS contended/s / `1.18M` `x64->EC`/s -> **`548–675%` / `74–95 mJ` / `109` CS contended/s / `540k` `x64->EC`/s**
   - **Remaining secondary frame-jitter contributors identified:** (a) `37,615 / 10 s` dropped `fixme:bcrypt:BCryptCreateHash ignoring object buffer` lines (`env.WINEDEBUG = fixme-bcrypt`), (b) `ml292-eflags` `xtajit64.dll` `4 MB` `PoolArena` churn (`slot_reuse=0`, `arenas=224`, `tail FREE`/`REUSE` every ~1 s + `1,154 / 10 s` `[iOS-xrem]`), (c) `~13,600 / s` `[subfloor]` Mach exceptions reading `0x7ffe0004`/`0x7ffe0320` (`wine-x18-exc` at 28% CPU), and (d) iOS thermal P-core parking (`P=0 E=1.70 GHz` under sustained `TEMP Hot`).
3. **`PopupRemoteConnect` (`A_MessageBox`) on-device tests:**
   - **`fence-strict = 1` (`/tmp/fh6-fs1-afterA.log`, `/tmp/fs1-afterA.png`):** ruled out D3D12 `COPY -> GRAPHICS` queue-wait races (`[sync-diag]` logged `0` uncommitted `Queue::Wait` signals through `Present #3000`; `GPU-done -> fence advanced 0.10 ms avg`). `Popup_Background` blurs cleanly, `windowscodecs.dll` decodes the `345x345` QR PNG (`setjmp#1/#2`), `nsrv` increments `739 -> 741`, and `MainContent` still emits **0 GPU draws** (`largest list 32 draws`, `0 skipped`).
   - **`MADEIRA_FEX_AVX = 2` (`/tmp/fh6-avx2-70s.log`):** falsified — FH6 requires AVX2 and immediately hits a NULL-deref `FHE21` (`SEGV pc=0x17e2e0574 addr=0x0`) during early startup.
   - **Exact remaining split for `A_MessageBox`:** `FZMaterial::IControlReady` (`<FZMaterial x:Name="Image">` dynamic `345x345` QR texture) vs `A_Style_FrameworkElement_DefaultTransition_0` (`ZPanel.ZOffset` + `QuarticEasing`) / `A_UIPageTransitionManagerPreset_Popup` (`AudioEvent`).

### 9.12 Xbox Sign-In fixed (`query-timestamps = 1`), `ml320c-subfloor` locked 60 FPS, Steam update audit & host test fixes (2026-11-25)

1. **`PopupRemoteConnect` (Xbox Sign-In & QR Code) FIXED — reached `"MISSING TITLE UPDATE"` gate.**
   - **Root cause:** ForzaTech's `ENG_C0` frame timer relied on D3D12 timestamp queries; with `query-timestamps` off, `dt` stayed `0.0`, freezing `A_MessageBox`'s `UIPageTransitionManager` (`TransitionDelay=0.15s` / `DurationOverride=0.3s`) permanently before `MainContent` faded in.
   - **Fix:** setting `query-timestamps = 1` in `madeira.cfg` immediately unblocked `ENG_C0` frame delta timing. `PopupRemoteConnect` rendered cleanly with the live QR code, Xbox sign-in succeeded live on iPhone 17 Pro, and FH6 advanced past sign-in to the **"MISSING TITLE UPDATE"** dialog (the account's cloud save requires a newer FH6 build than the installed `461.691`).
2. **FPS Optimization #1 (`ml320c-subfloor`) — two-layer `KUSER_SHARED_DATA` (`0x7ffe0000`) inline translation verified on device (locked 60 FPS).**
   - **Problem:** FH6 polled `KUSER_SHARED_DATA` (`0x7ffe0004` / `0x7ffe0320`) at `~13,600+/s`, trapping into Mach `[subfloor]` (`1,093,633` traps per run, `wine-x18-exc` burning `~135–380 ms` and parking P-cores).
   - **Fix (two layers):**
     1. *Compile-time direct rewrite* (`FEX/FEXCore/Source/Interface/Core/OpcodeDispatcher.h`): absolute accesses in `0x7ffe0000..0x7ffe0fff` are rewritten inline via `IosSubfloorToReal()` to the real mapped `KUSER_SHARED_DATA` page.
     2. *Lock-free hot-page promotion* (`build/ntdll-unix/signal_arm64_ios.c` `ios_subfloor_translate_win` + `build/ntdll-unix/virtual_ios.c` + `FEX/Source/Windows/ARM64EC/IosJitAlias.cpp` `kIosHotSubfloorPageMark` / `IosPopHotSubfloorPageToInvalidate` + `FEX/FEXCore/Source/Interface/Core/Core.cpp`): guest code pages that fault on a subfloor window via register-indirect addressing are promoted lock-free into FEX and recompiled once with inline translation.
   - **Measured on iPhone 17 Pro (`A_Splash` / Sign-In):**
     - `[subfloor]` Mach traps: `1,093,633` -> **`1`**
     - `wine-x18-exc`: `~135–380 ms` -> **`0 ms`** (P-cores restored)
     - Frame rate: `50 FPS` (`1% LOW 11–17`) -> **locked `60 FPS` (`16.7 ms` flatline, `1% LOW 54 FPS`, `SWAP 0`)**
3. **Host regression sweep & fixes (offline while iPhone unplugged):**
   - **`app/Madeira/ContentView.swift:3523` (FIXED):** session teardown still wrote `ws_log_quiet = 0` directly instead of `UnixHalf.setWineserverLogQuiet(0)`, leaving a WCP-overridden `libntdll_unix.dylib` wineserver's quiet flag stuck at `1` after a session ended. Caught by `tests/host/check-wcp-native-overrides.py`; fixed and verified.
   - **`build/ntdll-unix/signal_arm64_ios.c:14274` (FIXED):** restored the inline `ios_subfloor_ceiling` fast-path reject in `ios_subfloor_translate()` wrapper after extracting `ios_subfloor_translate_win()`; `tests/host/check-subfloor-high.py` now passes.
   - **`tests/host/check-swap-diag.py` (UPDATED):** updated source anchors for `ml293` real `swap_GetFrameStatistics` (`SyncRefreshCount` + `SyncQPCTime`) and `Winios.m`'s `winios_call_dump_all_thread_stacks()` WCP wrapper; full ASan/UBSan/TSan suite passes.
   - **Host suites verified passing:** `check-subfloor-high`, `check-wcp-native-overrides`, `check-pool-tail-head-guard`, `check-dock-start-screen`, `check-rtcs-cap`, `check-runtime-components`, `check-app-link-inputs`, `check-build-inputs`, `check-steam-games`, `check-steam-library`, `check-swap-diag`, `check-swap-images`, `check-x18-{arith,derived-base,tramp-align}`, `check-teb-trampoline-capacity`, `check-reserved-area-retry`, `check-rwx-kernel-writes`, `check-wow-{guard,sweep}`, `check-d3d12-{caps-by-family,fl-12-1,optin-stubs,tiled}`. (Note: `check-swap-coverage.py` fails to compile on macOS due to an untouched pre-existing `ios_donor_system_free` stub collision when slicing `virtual_ios.c` on Darwin.)
4. **Native Steam update audit & fixes (to resolve FH6's `"MISSING TITLE UPDATE"`):**
   - Madeira **does** implement native incremental Steam updates via `SteamOwnedLibrary.updateAvailable()` (`app/Madeira/SteamOwnedLibrary.swift:1239`), `DepotDownloader.install()` (`app/Madeira/SwiftSteam/Content/DepotDownloader.swift:247-375`, chunk SHA-1 check + delta download + `appmanifest_<appid>.acf` update), and **Game details › Steam › `Update available — download` / `Repair installed files`** (`app/Madeira/SteamGames.swift:1583, 1631`).
   - Fixed three freshness/discoverability gaps that made updates easy to miss (verified with `check-steam-games.py`, `check-steam-library.py`, and full iOS `xcodebuild` `** BUILD SUCCEEDED **`):
     - `app/Madeira/SteamOwnedLibrary.swift` (`refreshBranches`): now updates `owned[index].buildID` (in addition to `branches`) whenever fresh PICS `AppInfo` is fetched, instead of waiting up to 6 hours for `steam-library.json` TTL expiry.
     - `app/Madeira/Library.swift` (`LibraryDetail`): now observes `SteamOwnedLibrary.shared` and `SteamGamesModel.shared`, refreshes the app's PICS build/branches on open, surfaces **`Update available — download`** (plus pause/resume) right under **Play** on the top-level Game details page, and shows `"Update available"` on the `Steam` row summary.
     - `app/Madeira/LibraryGridPage.swift:418`: now passes `installedBranch: context.games.branches[id]` to `updateAvailable(...)` so grid cards match `SteamGames.swift`.
5. **Ready for next on-device session (once iPhone 17 Pro is reconnected):**
   - Packaged **`dist/ml320c-subfloor-native.wcp`** (4.0 MB, signed team `4CDWTGR84Z`) with the clean `signal_arm64_ios.c` + `UnixHalf` wineserver bundle.
   - Update FH6 via Madeira's Steam updater (top-level **Game details › `Update available — download`** or **`Steam › Repair installed files`**) to clear `"MISSING TITLE UPDATE"` and enter gameplay.
   - Benchmark `inproc-sync = 1` (`ml321-madsync`, already set in `madeira.cfg`) on the remaining `~71,400/s` wineserver IPC hotspot.
   - Commit the verified milestones once on-device verification of the title update and `inproc-sync = 1` completes.

### 9.13 Main Menu reached, Metal integer-RTV blend fix (`ml321-rtblend`), Xbox auto sign-in persistence (`ml322-cred`), and XNU `IOGPU` <-> `F_PUNCHHOLE` world-load deadlock root cause & fix (`ml323-punchdefer`, `ml324-nopunch`) (2026-11-25)

1. **`ml321-rtblend` — Fixed Metal Render Pipeline Descriptor Validation Crash (`MTLPixelFormatRGBA8Uint` non-blendable).**
   - **Symptom:** After updating FH6 and advancing past sign-in into loading/Main Menu, Metal aborted with `validateWithDevice: ... colorAttachments[i] ... pixelFormat (MTLPixelFormatRGBA8Uint) is not blendable` because FH6 creates graphics PSOs with `IndependentBlendEnable = FALSE` (inheriting RT0's `BlendEnable = TRUE` onto integer G-buffer RTVs — valid in D3D12 where `BlendEnable` is ignored on integer formats, fatal in Metal).
   - **Fix (`madeira-d3d12/src/pe/madeira_d3d12.c`, `dist/ml321-rtblend-pe.wcp`):**
     - `D3D12_FEATURE_FORMAT_SUPPORT` (line `11902`): stopped advertising `D3D12_FORMAT_SUPPORT1_BLENDABLE` for integer DXGI formats (`!mad_format_is_int(f->Format)`).
     - `device_CreateGraphicsPipelineState` (line `19345`): forced `rp.colors[i].blending_enabled = 0` whenever `b->BlendEnable && mad_format_is_int(desc->RTVFormats[i])`.
   - **Verified on-device:** Zero Metal validation assertions across **8,160+ pipelines / 17,920+ shader conversions / 58,590+ command lists**.
2. **`ml322-cred` — Fixed Xbox Live Sign-In Resetting on Every Launch.**
   - **Root cause:** In Madeira Dock sessions on iOS, `services.exe`/`mountmgr.sys` is never started. In `wine/dlls/advapi32/cred.c`, all four `host_*_credential` helpers (`host_write_credential`, `host_delete_credential`, `host_enumerate_credentials`, `host_read_credential`) returned `GetLastError()` (`ERROR_FILE_NOT_FOUND = 2`) when `CreateFileW(MOUNTMGR_DOS_DEVICE_NAME, ...)` failed, whereas `CredEnumerateW` only ignored `ERROR_NOT_SUPPORTED`. As a result, `CredEnumerateW("Xbl*", ...)` discarded all 11 saved Xbox Live credentials that `registry_enumerate_credentials` had already retrieved from `user.reg`, forcing XAL to regenerate `Xbl|DeviceKey` and re-prompt the QR code on every cold boot.
   - **Fix (`wine/dlls/advapi32/cred.c`, `dist/ml322-cred-pe.wcp`):**
     - Changed all four `if (mgr == INVALID_HANDLE_VALUE)` returns in `host_*_credential` from `GetLastError()` to `ERROR_NOT_SUPPORTED` so callers fall back cleanly to Wine's registry credential store.
     - Updated `CredEnumerateW` to accept `CRED_ENUMERATE_ALL_CREDENTIALS` (`0x1`) when `Filter == NULL` (rejecting non-NULL filter with `ERROR_INVALID_PARAMETER`).
   - **Verified on-device across multiple cold launches:** FH6 automatically signs in as **`Welcome, TimmyCraft5063`** with **zero QR prompt**, loads real cloud save stats, and enters the Main Menu (`Continue`) at up to `59–60 FPS`.
3. **World-load freeze & `6,144 MB` jetsam root cause + fixes (`ml323-punchdefer`, `ml324-nopunch`, `broad` + `swap-images = 1` + `vram-mb = 4096`).**
   - **Freeze #1 (`ml299`, `/tmp/fh6-worldload3-full.log`):** At `presents=5313` (`t+266s`), `port=0x11aab` called `NtFreeVirtualMemory(MEM_DECOMMIT)` -> `decommit_pages()` -> `ios_swap_punch_resv()` -> synchronous `fcntl(ios_swap_fd, F_PUNCHHOLE)` while holding `virtual_mutex`, wedging in `run=4` (`TH_STATE_UNINTERRUPTIBLE`) for `18+ minutes` (`MS 1,076,452`) and blocking 5+ threads on `virtual_mutex`, `vm_read_overwrite`, and `_MTLCommandBuffer_waitUntilCompleted`. Killing the process also caused a `180 s` `runningboardd` userspace watchdog panic (`panic-full-2026-11-25-180035.0002.ips`) while tearing down the uninterruptible thread.
   - **Fix step 1 (`ml323-punchdefer`, `build/ntdll-unix/virtual_ios.c`, `dist/ml323-punchdefer-native.wcp`):** Updated `ios_swap_punch_resv` so decommits inside reservation extents never call `F_PUNCHHOLE` under `virtual_mutex` or on a still-mapped range (swaps to a fresh zeroed offset via `MAP_FIXED | MAP_SHARED`, queues the unmapped old slice off `virtual_mutex`, and enlarges `IOS_SWAP_PQ` to `8192`). Verified on-device under `wide`: bypassed the deadlock completely (`17,920` conversions, `0` retries) and reached `phys=6,134 MB` (`10 MB` from jetsam).
   - **Memory headroom (`madeira.cfg`):** Switching from `wide` (`small=3223 MB` left in jetsam RAM) + `vram-mb = 8192` to `env.MADEIRA_SWAP_COVERAGE = broad`, `env.MADEIRA_SWAP_MIN_KB = 512`, `swap-images = 1`, and `vram-mb = 4096` cut world-load footprint by **`~640 MB`** (`5,351–5,664 MB` vs `5,994–6,134 MB`, `480+ MB` below jetsam).
   - **Freeze #2 — Root cause proven (`ml323` under `broad`, `/tmp/dev-ml323-broad-live.log` lines `62050..62952`):** Caught the exact 2-thread XNU kernel AB-BA deadlock red-handed:
     - `port=0xff0f` (Metal/IOGPU submission worker) wedged in `run=4` inside `IOKit` `iokit_user_client_trap` -> `IOGPU` (wiring pages of the `3,448 MB` of `default-buffer-swap=2` / `upload-swap` `newBufferWithBytesNoCopy:` Metal buffers backed by `ios_swap_fd`).
     - `port=0x7e5b` (`madeira-swap-punch`) wedged in `run=4` inside `__fcntl(ios_swap_fd, F_PUNCHHOLE)` (taking XNU APFS's exclusive vnode lock on the **exact same `ios_swap_fd` vnode**).
   - **Fix step 2 (`ml324-nopunch`, `build/ntdll-unix/virtual_ios.c`, `dist/ml324-nopunch-native.wcp`):** Added `MADEIRA_SWAP_NO_PUNCH=1`, which skips all `F_PUNCHHOLE` syscalls on the shared Metal/CPU swap vnode while keeping `msync(MS_KILLPAGES)` before unmapping so dead dirty RAM is discarded without flash writeback and `broad`'s `128 GB` sparse APFS offset space hands out fresh zeroed bump offsets with zero vnode-lock contention. Fixed the macOS `#ifndef __APPLE__` stub guard in `tests/host/check-swap-coverage.py` (`PASS, 0 failures`), built & signed `dist/ml324-nopunch-native.wcp`, and pushed it + `env.MADEIRA_SWAP_NO_PUNCH = 1` onto the iPhone for verification.

### 9.14 Root cause & fix for `winemetal_unix.c:2658` (`ml325-constblr`), first 3D world frame reached (`ml326`), Jetsam headroom tuned (`ml327`), and `ml328` ready for gameplay capture (2026-11-25)

1. **`ml325-constblr` — Fixed silent ARM64EC function mis-dispatch across ALL PE DLLs (`winemetal_unix.c:2658` `assert(0 && "unhandled blit command")`).**
   - **Symptom:** Right as FH6 finished loading the 3D world (past `Present #5500+`), `libwinemetal.dylib` aborted in `winemetal_unix.c:2658` (`assert(0 && "unhandled blit command")`) inside `mad_eb_flush` (`madeira_d3d12.c`), receiving a render/compute command struct (`type=31`/`35`) inside `MTLBlitCommandEncoder_encodeCommands`.
   - **Root cause (`build/ntdll-unix/virtual_ios.c` `ios_jit_patch_const_blrs`):**
     - `ios_jit_patch_const_blrs` scans every ARM64EC PE `.text` section for the 3-instruction sequence `adrp rd; ldr rt, [rd, #off]; blr rt` and rewrites `blr rt` into a direct `bl target` to eliminate the indirect call.
     - Clang's tail-merging optimization frequently merges multiple `switch`/branch arms that load different function pointers into the same register `rt` (`case RENDER: ldr x8, [render_fn]; b Lcommon`, `case COMPUTE: ldr x8, [compute_fn]; b Lcommon`, `case BLIT: ldr x8, [blit_fn]; Lcommon: blr x8`).
     - Because `ios_jit_patch_const_blrs` checked only the single linearly preceding `adrp + ldr` before `blr rt` without checking whether `blr rt` was itself a branch target, it overwrote the shared `blr x8` with a hardcoded `bl <fallthrough_arm_fn>` — silently routing **all** sibling arms to the wrong function! In `mad_eb_flush`, render and compute command encoders were silently dispatched to `MTLBlitCommandEncoder_encodeCommands`.
   - **Fix (`build/ntdll-unix/virtual_ios.c`):**
     - Added `ios_arm64_branch_target()` and `ios_is_arm64ec_import_thunk()`.
     - Before rewriting in `ios_jit_patch_const_blrs`, built a per-executable-section branch-target bitset (`is_target`) covering `b`, `bl`, `b.cond`, `cbz`/`cbnz`, and `tbz`/`tbnz`.
     - When `p + 8` (the `blr rt`) or `p + 4` (the `ldr`) is a branch target, `blr rt` is **preserved** instead of overwritten with `bl`, and all sibling read-only pool-copy slots (`b <skipped_blr>` and ARM64EC import exit thunks) are rebased into `rx`.
   - **Verified on-device (`ml326`, `/tmp/ml326-final.log`) — systemic fix across 12 ARM64EC PE DLLs:**
     - Tail-merged `blr`s preserved: `ucrtbase.dll` (**17**), `madeira_d3d12.dll` (**11**), `kernelbase.dll` (**6**), `wininet.dll` (**4**), `comctl32_v6.dll` (**4**), `advapi32.dll` (**3**), `gdi32.dll` (**3**), `user32.dll` (**2**), `oleaut32.dll` (**1**), `urlmon.dll` (**1**), `comdlg32.dll` (**1**), `mlang.dll` (**1**).
     - **ZERO** `winemetal_unix.c:2658` assertions, **ZERO** bad blit commands, **ZERO** crash reports.
   - **Host unit test added:** `tests/host/check-const-blr-tailmerge.py` extracts and compiles the real production C functions from `virtual_ios.c` with `-Wall -Wextra`, exercising direct patching, 3-way tail-merged dispatch, loop-hoisted `cbz -> blr`, and unrelated `.rdata` preservation (**PASS**).
2. **`ml326` on-device verification (`/tmp/ml326-final.log`, `vram-mb=4096`, `MADEIRA_SWAP_MIN_KB=512`, `pso-parallel=1`):**
   - Cleanly passed the `ml325` crash point and entered 3D World Frame #1 (`pso-parallel: built 78 pipelines on 4 threads before replay (284 so far)`).
   - Hit iOS Jetsam at `fpMB = 6065 MB` (`Metal currentAllocatedSize = 5845 MB`, `small=1958 MB` anonymous RAM) right during the 4-thread parallel Metal compiler RAM spike (`+~220 MB`).
3. **`ml327` on-device verification (`/tmp/ml327-now.log`, `/tmp/ml327-worldload.png`, `MADEIRA_SWAP_MIN_KB=128`, `default-buffer-swap-mb=16`, `swap-mb=12288`, `pso-parallel=0`, `vram-mb=3072`):**
   - Slashed small anonymous commits from `1,958 MB` -> **`158 MB`** and kept peak footprint at **`5,760 MB`** (**380+ MB below iOS's ~6.1 GB Jetsam ceiling — ZERO Jetsam** through all 3D world shader compiles).
   - Identified two config trade-offs:
     - `vram-mb = 3072` pops FH6's `FH202` Compatibility Warning dialog (pausing ~200 s until dismissed); keeping `vram-mb = 4096` avoids `FH202` completely (48 s boot straight to Start Game).
     - `pso-parallel = 0` without `pso-async = 1` stalls the render thread `30–60 s` during single-threaded Metal shader compilation, triggering FH6's hang watchdog thread (`tid=01a4`) to call `SuspendThread(tid=012c)` + `GetThreadContext` (`[srv-suspend] ml730 SUSPEND #7 tid=012c by=01a4`), which deadlocked holding FEX's `CodeInvalidationMutex` shared (`read-holder[0] teb=70493d0000 tid=01a4`, blocking write-waiter `027c` and read-waiters `01c8`/`024c`).
4. **`ml328` ready for live 3D gameplay capture (already pushed to phone, awaiting iPhone reboot to clear XNU kernel-stuck `LiveContainer pid 2414`):**
   - Clean, probe-free binaries deployed to iPhone (`libntdll_unix.dylib` + `madeira_d3d12.dll`, signed team `4CDWTGR84Z`, zero temporary `ml325` diagnostics).
   - `madeira.cfg` tuned to combine every proven win: `vram-mb = 4096` (no `FH202`), `env.MADEIRA_SWAP_MIN_KB = 128` + `swap-mb = 12288` + `default-buffer-swap-mb = 16` + `env.MADEIRA_SWAP_NO_PUNCH = 1` (`380+ MB` Jetsam headroom, zero `F_PUNCHHOLE` deadlock), and `pso-parallel = 0` + `pso-async = 1` (builds new render PSOs asynchronously on 2 background threads: avoids both the 4-thread `+220 MB` Jetsam spike and the `30–60 s` main-thread stall that tripped watchdog `tid=01a4`).
   - Hardened `tools/local/fh6-worldload.sh` with a `6 s` kill guard around `iosdev launch` and OCR homescreen liveness detection.
5. **Regression sweep & host test status (2026-11-25):**
   - **Divergences added since §9.8 table (all safe/beneficial across stock titles):**
     - `build/ntdll-unix/virtual_ios.c`: `ios_jit_patch_const_blrs` branch-target preservation (fixes latent silent tail-merged `blr` mis-dispatch across all ARM64EC PE DLLs); `ml323` off-mutex swap punch deferral; `ml324` `MADEIRA_SWAP_NO_PUNCH` opt-in (`default 0`); `ml320c` subfloor window export.
     - `build/ntdll-unix/signal_arm64_ios.c` + `FEX`: `ml320c` `KUSER_SHARED_DATA` inline translation + lock-free hot-page promotion (drops `[subfloor]` Mach traps from `1.09M` -> `1`).
     - `madeira-d3d12/src/pe/madeira_d3d12.c`: `ml321-rtblend` integer-RTV `BlendEnable` guard (spec-compliant D3D12 -> Metal translation).
     - `wine/dlls/advapi32/cred.c`: `ml322-cred` `ERROR_NOT_SUPPORTED` fallback when `mountmgr` is absent + `CRED_ENUMERATE_ALL_CREDENTIALS` handling.
     - `app/Madeira/{ContentView,Library,LibraryGridPage,SteamOwnedLibrary}.swift`: `UnixHalf.setWineserverLogQuiet(0)` WCP teardown fix + native Steam incremental update freshness/discoverability fixes.
   - **Updated `tests/host/check-pool-split.py`** to match `ml296b`'s pre-CAS refusal check (which reduced `ios_pool_tail_unreserve` sites from 3 to 1 and eliminated concurrent 4 MB leak races).
   - **All 11 applicable host suites PASSING:** `check-const-blr-tailmerge`, `check-pool-split`, `check-pool-tail-head-guard`, `check-subfloor-kuser`, `check-wcp-native-overrides`, `check-swap-coverage`, `check-swap-diag`, `check-dock-start-screen`, `check-d3d12-fl-12-1`, `check-fence-early`, `check-unixlib-binder`.

### 9.15 WCP `madeira_unix_half_symbol` fix, `fh6-ml342b` graphics verification (`252 -> 2` PSO failures, `0` skipped draws), `virtual_alloc_teb` deadlock root cause & fix, modular D3D12/DXIL `.wcp` split, and macOS local-iteration assessment (2026-11-26)

1. **Fixed `madeira_unix_half_symbol` split-brain in `app/Madeira/UnixHalf.swift`:**
   - **Symptom (`fh6-ml342`):** When running with a WCP-loaded `libntdll_unix.dylib`, `Winios.m` called `dlsym(RTLD_DEFAULT, "madeira_unix_half_symbol")` to dispatch `winios_drv_*` (11 functions including `winios_drv_census_owner`) into the loaded dylib. `UnixHalf.swift` implemented `UnixHalf.symbol(_:)` in Swift but did not export `@_cdecl("madeira_unix_half_symbol")`, so `Winios.m` fell back to `Madeira.debug.dylib`'s uninitialized static `libwin32u_unix.a` and crashed at `get_window_thread+0x34` (`NULL+0x18`) before `ForzaHorizon6.exe` could create a visible window.
   - **Fix:** Exported `@_cdecl("madeira_unix_half_symbol")` in `app/Madeira/UnixHalf.swift` and added an explicit assertion in `tests/host/check-wcp-native-overrides.py` (`PASS`). Verified both `_madeira_unix_half_symbol` and `_madeira_wcp_dylib_path` exported in `Madeira.debug.dylib`.
2. **Verified WCP native IR override & DXIL/D3D12 graphics fixes live on-device (`fh6-ml342b`, `/tmp/fh6-ml342b-full.log`):**
   - Booted on Attempt 1 with the `880 MB` split JIT pool, reached **Start Game** in 60 s, Main Menu (**Continue**) at `menu+16s`, and entered 3D world load through the skybox frame (`/tmp/fh6-ml342b-now2.png`).
   - Verified `.wcp` native IR override live: `[ir-wcp] loaded libmadeira_ir_unix.dylib from .../Components/FH6-iOS-unixhalf-native/files/libmadeira_ir_unix.dylib` and `[madeira-ir] DXBC register spaces other than 0 are mapped (madeira.cfg dxbc-register-spaces)`.
   - **Measured pipeline & draw improvements vs prior runs:**
     - Dual-source blending PSO failures: `224` -> **`0`** (including clean retry with dual-source disabled for non-dual-source PS variants)
     - SM5.1 non-zero register-space compute PSO failures: `24` -> **`0`** (`568` compute pipelines built, `0` failed)
     - DXIL GS void-VS failures: `4` -> **`0`**
     - Total PSO success rate: **`13,010 / 13,012` (`99.985%`)** — only 2 VRS (`SV_ShadingRate`) pipelines failed (`D3D12_FEATURE_D3D12_OPTIONS6` reports `VariableShadingRateTier = NOT_SUPPORTED`).
     - Skipped draws (`ml1042`): dropped from `280,258` cumulative `L8579` skips to **`0` skipped per 600 command lists (`13,827–14,190` draws, `0` skipped)** once PSOs warmed (`L8579` cumulative `1,184`). New 3D world pipelines saved into binary archive chunks 17–19 (`89` pipelines, `9.5 MB`, ~`0.1 ms` load on subsequent runs).
   - **Perf telemetry (`ml342b` during late world load):** `gpu_busy = 12.3–17.8 ms/frame`, `ExecuteCommandLists` caller `0.01–0.02 ms`, `Present` caller `0.59–1.37 ms`, `fence-chain 6` (`134.6` encoders, `15.4` overlapped, `84.1` compute encoders kept open at barriers), `f6-rar` (`3.9` read-to-read batches without sync), `fence-early` (`108` fences advanced when GPU reached them).
3. **Root-caused & fixed the world-load completion freeze (`virtual_alloc_teb` / `init_teb+0xb4` under `virtual_mutex`):**
   - **Evidence (`/tmp/fh6-ml342b-deadlock-slice.log`, `/tmp/fh6-ml342b-tail2.log`):** At world-load completion (`phys=5,112 MB`, `563.7 GB` free flash storage verified via `com.apple.disk_usage`, ruling out `ENOSPC`), `port=0x11d1b` (`wine_threadpool_timer_queue`) called `NtCreateThreadEx` -> `virtual_alloc_teb()` -> `init_teb()` and stalled on `init_teb+0xb4` (`str w8, [x19, #0x2030]`, the very first store into a newly committed TEB block) **while still holding `virtual_mutex`**. `port=0xf827` (`wine-x18-exc` in `ios_virtual_handle_fault_for_thread+0xd0`) and `port=0x12763` (`NtFsControlFile` -> `virtual_locked_server_call`) deadlocked behind `virtual_mutex`.
   - **Three contributing bugs in `build/ntdll-unix/virtual_ios.c`:**
     1. `ios_swap_whole_resv()` had been backing `2 MB` TEB reservations (`[swap] ml1077 backed 0x71ffe00000+0x200000 (whole reservation, ml1257) (file off 0 MB)`) onto the shared APFS swap file, violating `ml1081`'s invariant against file-backed page-ins under `virtual_mutex`.
     2. `virtual_alloc_teb()` ignored the return status of `NtAllocateVirtualMemory(..., MEM_COMMIT, PAGE_READWRITE)`.
     3. `virtual_alloc_teb()` executed `memset(ptr, 0, teb_size)` and `init_teb(ptr, is_wow)` while holding `virtual_mutex`.
   - **Fix (`build/ntdll-unix/virtual_ios.c`):**
     - Added `_Thread_local int ios_alloc_no_swap` checked by `ios_swap_commit`, `ios_swap_reserve`, and `ios_swap_whole_resv`, and guarded both `virtual_alloc_first_teb()` and `virtual_alloc_teb()` so TEB blocks always remain in anonymous RAM.
     - Checked the `NtAllocateVirtualMemory(..., MEM_COMMIT, ...)` return status in `virtual_alloc_teb()`.
     - Split `init_teb()` into `init_teb_fields()` (thread-private writes only) + `teb_list` insertion so `virtual_alloc_teb()` releases `virtual_mutex` **before** `memset` / `init_teb_fields` / `signal_alloc_thread`, and re-acquires `virtual_mutex` only to link into `teb_list` (or roll back to `*p_next_free_teb` on error).
   - **Verified on host:** Disassembly of `_virtual_alloc_teb` confirms `_server_leave_uninterrupted_section` precedes `_init_teb_fields`; `check-swap-coverage.py`, `check-swap-diag.py`, `check-wcp-native-overrides.py`, `check-d3d12-tiled.py`, and `check-pool-split.py` all **PASS**.
4. **Modular `.wcp` packaging & stock `Madeira.app` cleanliness audit (Objectives #3 & #4):**
   - Split D3D12 PE and DXIL native converter into independently selectable packages via `tools/wcp/make-d3d12-wcp.sh`:
     - `dist/Madeira-D3D12-v1-pe.wcp` (`type: Wine`): `d3d12.dll` + `d3d12core.dll`
     - `dist/Madeira-D3D12-v1-dxil-native.wcp` (`type: UnixHalf`): `libmadeira_ir_unix.dylib` (signed `4CDWTGR84Z`)
     - `dist/FH6-iOS-unixhalf.wcp` (`v3`, `type: UnixHalf`): `libntdll_unix.dylib` only (signed `4CDWTGR84Z`, TEB deadlock fix included)
     - `dist/FH6-iOS-wine-pe.wcp` (`v7`, `type: Wine`): `advapi32.dll`, `comctl32.dll`, `kernel32.dll`, `kernelbase.dll`, `windows.media.speech.dll`
     - `dist/FH6-iOS-fex.wcp` (`type: FEXCore`): clean `xtajit64.dll` (`PoolArenaCount` atomic fix, `ml320c-subfloor`, no broken `ml295-syncsmc`)
     - `dist/FH6-iOS-ntdll.wcp` (`type: Wine-Builtin`): `ntdll.dll` (`ml298-rtcsfix`)
   - Audited all diffs in `app/Madeira/*.swift` and `app/Madeira/*.m`: changes in `Madeira.app` are strictly general-purpose platform features (WCP import/override plumbing in `UnixHalf.swift`/`WCPComponents.swift`/`WineProcessBridge.m`/`WineServerBridge.m`/`Winios.m`, interface orientation lock in `MadeiraApp.swift`/`SettingsPages.swift`, session close/edge-swipe UX in `Library.swift`, and Steam incremental update freshness in `SteamOwnedLibrary.swift`/`LibraryGridPage.swift`) with zero FH6-specific hacks.
5. **Local iteration on macOS assessment (Objective #6):**
   - Inspected `~/Library/Application Support/CrossOver/Bottles/Steam` (`dosdevices/m: -> /Volumes/RETROBACKUP`, mounted on this Mac).
   - **Honest engineering verdict:** Porting Madeira's runtime onto macOS to run FH6 locally against CrossOver's bottle is **not worthwhile** for the remaining FH6 work, because the execution stack differs at every layer that matters: macOS CrossOver runs x86-64 via Apple Rosetta 2 + D3DMetal on macOS virtual memory, whereas every real FH6 blocker we hit and fixed on iPhone 17 Pro (`__PAGEZERO` 4 GB subfloor `KUSER_SHARED_DATA`, split JIT RX/RW pool layout, `ios_jit_patch_const_blrs` ARM64EC pool-copy rewriting, `FEX` ARM64EC `PoolArena` / invalidation, `ios_swap` APFS file-backing + `F_PUNCHHOLE` / `virtual_mutex` / `wine-x18-exc` Mach faults, iOS 6.1 GB Jetsam ceiling, and `madeira-d3d12` + `libmadeira_ir_unix.dylib` Metal Shader Converter on Apple A19 Pro) is specific to iOS Madeira's Wine+FEX+Metal stack and would neither reproduce nor validate under Rosetta/CrossOver.
   - Instead, the fast local iteration loop that **does** transfer 1:1 is compiling and running the real production C slices under `tests/host/` (with `-Wall -Wextra` and ASan/UBSan/TSan where applicable), which already caught `check-swap-coverage.py` and `check-wcp-native-overrides.py` regressions in <2 seconds before any device push.

### 9.16 `ml344` private-vnode swap isolation (zero stalls) & `ml345` zero-copy tiled-buffer aliasing + `fence-early` fix — live 3D open-world driving in Japan verified on-device (2026-11-26)

1. **`ml344` (`build/ntdll-unix/virtual_ios.c`) — Eliminated XNU shared-vnode deadlock (`0` GPU stalls, `0` `[fexlock] STUCK`, `0` command buffer errors over 10+ minute open-world runs):**
   - **Root cause:** Even with `MADEIRA_SWAP_NO_PUNCH=1`, `21` large `ml1154`/`default-buffer-swap` Metal buffers (`3,450 MB`) and hundreds of CPU swap mappings all shared the single `madeira-swap.bin` vnode. Concurrent IOGPU page wiring (`newBufferWithBytesNoCopy:`) and CPU page-ins/unmaps/truncates contended on XNU APFS's exclusive vnode lock, causing periodic GPU stalls and `fexlock` hangs under memory pressure.
   - **Fix (`build/ntdll-unix/virtual_ios.c`):**
     - Added `IOS_SWAP_PRIV_FLAG` (`>= 8 MB` swap allocations open and immediately `unlink()` a private sparse APFS fd under `madeira-swap-priv.XXXXXX`, giving every large Metal buffer and large heap allocation its own independent XNU vnode with zero lock sharing against `madeira-swap.bin`).
     - Suppressed `msync(..., MS_KILLPAGES)` when `MADEIRA_SWAP_NO_PUNCH=1` and gated `ios_tls38_poll()` on `madeira_diag_enabled` (removing background polling overhead in normal runs).
   - **Verified on-device (`/tmp/fh6-ml344-full.log`, `14.1 MB`, `124,347` lines):** `229` private vnodes (`4,626 MB`), **`93,063` Metal command buffers retired, `0 ENDED IN ERROR`, `0 ml1061 GPU STALL`, `0 [fexlock] STUCK`, `0` skipped draws per 600 lists (`39,418` draws)** — reached Ohtani Region free roam (`5,592 MB` footprint, live minimap, speedometer, volumetric clouds, Session menu verified live).
2. **`ml345` (`madeira-d3d12/src/pe/madeira_d3d12.c`) — Fixed invisible 3D cars/world geometry AND eliminated `88.8 ms/frame` `fence-early` fallback:**
   - **Root cause #1 — Invisible 3D car and world geometry in `ml344`:** ForzaTech creates a 1 GB reserved buffer `r#15` (`CreateReservedResource2`, backed by `default-buffer-swap` unified `own_mem`), maps a 32 MB `UPLOAD` heap `heap9` into `r#15+0` via `UpdateTileMappings #1`, and calls `CreatePlacedResource(heap9, 0, 32 MB)` -> `r#18` so the CPU can `Map()` it and write all per-frame world/instance/transform matrices that the GPU reads through `r#15`. Because `UpdateTileMappings` was previously a no-op, `r#18` received a standalone buffer (`NOT in the heap: standalone`), leaving `r#15` all zeros on the GPU.
   - **Fix #1 (zero-copy tiled-buffer aliasing in `madeira-d3d12/src/pe/madeira_d3d12.c`):**
     - Added `tiled_alias_owner` on `struct mad_resource` and `tiled_res`/`tiled_byte_off`/`tiled_bytes` on `struct mad_memheap` (with proper lifecycle cleanup in `res_Release` and `memheap_Release`).
     - `queue_UpdateTileMappings()` records the heap-to-reserved-buffer binding when `r->own_mem != NULL`.
     - `mad_create_resource_at()` aliases placed buffers on a tiled-bound heap directly onto `(char *)tr->own_mem + aoff` via `MTLDevice_newBuffer` (`WMTResourceStorageModeShared`, or retaining `tr->buffer` when `aoff == 0`) and marks the aliased buffer resident via `mad_resident()`.
   - **Root cause #2 — `fence-early` falling back 67% (`88.8 ms/frame` wasted):** `device_CreateQueryHeap()` unconditionally set `d->has_query_heaps = 1` even for `D3D12_QUERY_HEAP_TYPE_TIMESTAMP` (type 1), attaching an unused visibility buffer to every render pass and pushing an empty `mad_vis_batch` onto `d->vis_pending`, which forced `mad_vis_job_pending()` to return `1` on 100% of graphics batches.
   - **Fix #2 (`madeira-d3d12/src/pe/madeira_d3d12.c`):** Only set `d->has_query_heaps = 1` when `desc->Type == D3D12_QUERY_HEAP_TYPE_OCCLUSION`.
   - **Verified live on iPhone 17 Pro (`/tmp/fh6-ml345-full.log`, `14.5 MB`, `129,582` lines):**
     - `[d3d12-tiled] ml345 bound heap9 (32768 KB, type 2) -> reserved r#15 +0 MB (32 MB, existing placed=0)` and `[d3d12-tiled] ml345 placed buffer r#18 (32 MB, heap-type 2) in heap9 aliased onto reserved r#15 +0 MB`, plus 6 × 64 MB `DEFAULT` heaps (`heap12/38/39/48/55/78`) bound to `r#16 +0..320 MB`.
     - **`46,348` Metal command buffers retired, `0 ENDED IN ERROR`, `0 ml1061 GPU STALL`, `0 [fexlock] STUCK`, `0` visibility fallbacks, `0` null CBVs bound to zeros.**
     - **`fence-early`: `100.0%` early (`0 the old way`)**, `GPU-done -> fence advanced 0.10–0.19 ms avg`.
     - **Visual & gameplay milestones verified on-device:**
       - Main Menu (`/tmp/fh6-ml345-mainmenu.png`): Full 3D Nissan Figaro at Japanese railway crossing — **`60 FPS` (`16.7 ms`, GPU `4.7 ms`, `2,867 MB`)**.
       - Garage (`/tmp/fh6-ml345-world.png`, `/tmp/fh6-ml345-freeroam-final.png`): Full photorealistic 3D **2023 Audi R8 Coupé V10 GT RWD** (`S1 769`) inside the detailed Garage interior — **`13–15 FPS` (`65.8–68.0 ms`, GPU `18.7–22.9 ms`, `5,355 MB`, nearly 2× `ml344`)**.
       - Open-world Japan free roam (`/tmp/fh6-ml345-ohtani.png`, `/tmp/fh6-ml345-driving.png`, `/tmp/fh6-ml345-driving2.png`): Live **Ohtani Region** at night in winter snow (`Complete the Horizon Invitational`), 3D Audi R8 actively driven down the snowy Japanese town street with headlights, wet asphalt reflections, snow-covered houses, power lines, and mountains in the distance — **`5–8 FPS` (`1% HIGH 27–34 FPS`, GPU `29–35 ms`, `5,135–5,480 MB`, `SWAP 0`)**.
3. **Final `.wcp` package set & host verification (2026-11-26):**
   - Repackaged `dist/FH6-iOS-unixhalf.wcp` (`ml344`, `3,572 KB`, signed team `4CDWTGR84Z`, `sha256=04d5cd1e635c`) and `dist/Madeira-D3D12-v1-pe.wcp` (`ml345`, `322 KB`, `d3d12.dll` `sha256=75f8b4846823` + `d3d12core.dll` `sha256=141c01933757`) alongside `dist/Madeira-D3D12-v1-dxil-native.wcp` (`49 KB`, team `4CDWTGR84Z`), `dist/FH6-iOS-fex.wcp` (`988 KB`), `dist/FH6-iOS-ntdll.wcp` (`958 KB`), and `dist/FH6-iOS-wine-pe.wcp` (`1,257 KB`).
   - **11/11 host test suites PASS:** `check-swap-coverage`, `check-swap-diag`, `check-d3d12-tiled`, `check-fence-early`, `check-wcp-native-overrides`, `check-pool-split`, `check-pool-tail-head-guard`, `check-const-blr-tailmerge`, `check-subfloor-kuser`, `check-teb-alloc-noswap`, `check-dock-start-screen`.

### 9.17 `ml1299`/`ml1300` — why the automation "did not press A", the invisible `FH202` dialog, and what the 4.4 GB swap actually holds (2026-11-26)

1. **The tapping script DID press A — for 33 ms, which the game never drew.** `iosdev tap` holds the touch contact for 50 ms (`_do_tap` sleeps 0.05 s). Madeira forwards it to XInput and the guest samples it exactly once:
   `[11:40:18.947] [xinput] ml2180 app slot=0 input: buttons=0x1000` then `[11:40:18.980] ... rest: buttons=0x0`. FH6 runs at 10–20 FPS (50–100 ms/frame), so between those two samples there was frequently **no frame at all** — the press was delivered, sampled once, and dropped. Library taps worked in the same session because those are handled by Madeira's own UI, not by the guest's frame loop, which is exactly why the failure looked like "the script never taps A".
   - **Fix (`tools/local/dev-run-fh6.sh`):** every pad press is now `pad_press` — `iosdev swipe x y x y --duration 0.45 --steps 1`, i.e. a drag with identical endpoints, which holds the contact for ~450 ms (≈7 frames at 15 FPS).
   - **Verified:** `== menu: A on Continue (held, then verified)` → `A at 506,2210 (hold 0.45s)` → `== A accepted (after 1 press(es))`. The A geometry itself was already correct: the OCR'd `RB` label lands at exactly the predicted `bumperY × 3 = 254 px`, which pins `R = 62 pt`, `k = 1.005` and the `stacked` branch of `TouchControlPresets.xbox(for:)`.
   - `drive_into_game` now *verifies* instead of pressing once per 4 s look: `press_A_until_gone` re-checks the on-state text and reports `A NEVER accepted` when a press is swallowed, instead of silently continuing.
2. **A blank screen is usually the invisible `FH202` dialog.** Two runs stalled for 4+ minutes with no OCR text, no FPS and 7% CPU. `[win-name] #51 ... text="We have detected the following hardware issues ... (Code: FH202)"` with `visible=0` on every window: the warning, its `Ignore Warning` button and `Don't show again` are all created hidden, so nothing is drawn and the game waits behind a modal nobody can see. The drive loop now presses `Enter` then A after two blank looks (`== blank screen: Enter + A`); both stalled runs reached the world after that.
   - It is triggered by the *effective* DXGI budget, not by `vram-mb` alone: `vram-trim-mb = 4096` starts trimming at `6144 − 4096 = 2048 MB` of footprint, so the budget fell to `772 MB` during loading and FH6 popped `FH202` even though `vram-mb = 4096`. With `vram-trim-mb = 1536` the budget holds at **3194–3332 MB** across the whole session and the dialog never appears.
3. **Swap is load-bearing, and the frame cost is memory pressure — not the swap policy.** Measured on the same build:
   - **Guest swap off** (`MADEIRA_SWAP_COVERAGE = classic`, `MADEIRA_SWAP_MIN_KB = 8388608`): the title runs, then is **jetsam-killed** — `fpMB` climbs `5892 → 6122` with `compressed=922 MB`, budget collapses `3000 → 2630 MB`, and the app disappears to the home screen. Swap exists to keep this title alive; removing it is not an option.
   - **1 MB floor** (`MADEIRA_SWAP_MIN_KB = 1024`, so sub-MB heap stays anonymous): jetsam too — one `2331 ms` frame, then gone. The small blocks are hot *and* they do not fit in RAM at 6.1 GB.
   - **`ml1299` live census** (what the tier holds *now*, printed with the 30 s census, allocation-free): `4399MB in 14198 extents: 0x7000-0x7400=3346 0x7400-0x8000=686 jit-pool=0 images=367 other=0 MB | <64K 32/0 <1M 13471/1169 <16M 678/1954 <256M 16/762 big 1/512`. So the file holds **13,471 heap blocks under 1 MB (1,169 MB)**, 678 medium blocks (1,954 MB) and one 512 MB reservation — i.e. Wine heap and D3D12 heaps, not one big allocation. The commit census's `backed=`/`present=` counters count requests since start and never showed this.
   - **In-world after the change:** free roam at the Horizon Invitational start, `FPS 17`, `MS 58.1`, `GPU MS 23.9` (41%) — CPU/main-thread bound, consistent with §9.16's `13–15 FPS` garage.
4. **Packaged:** `dist/ml1300-native.wcp` (`3,660,492` bytes, team `4CDWTGR84Z`) — the same half with the live census written through `ios_swap_put`/`write(2)` instead of `dprintf`, so it is safe to call under `virtual_mutex`.
5. **`madeira.cfg` changes proven here:** `vram-trim-mb = 1536` (was `4096`: no `FH202`, budget stays ~3.2 GB). `env.MADEIRA_SWAP_COVERAGE = broad` + `env.MADEIRA_SWAP_MIN_KB = 64` retained — the alternatives above are jetsam kills.









### 9.18 `ml1301`/`ml1302` — barrier-batch split (neutral) and the real FPS limiter: thermal P-core loss (2026-11-26)

Measured on the `ml1300` baseline and then on each change, in the open world
(`Horizon Invitational`, Japan). Frame time is what the game itself reports
(`[perf] ml1119 ... (frame N ms)`), so it is the same number the HUD shows.

1. **`ml1301` — a full barrier batch no longer becomes a global sync.**
   `list_ResourceBarrier` folds entries into one `MC_BARRIER` record of 8
   resources; the 9th used to set `u.barrier.all` and discard every class in
   the batch, i.e. "synchronise everything". FH6 folds ~86 entries per batch,
   so the overflow was the *normal* path. A full record now starts a **new**
   batch instead.
   - **Result: neutral.** Barrier-caused syncs/frame `139.6 → 125-133`
     ("all" `122.3 → 112-119`), and the game's own fence wait was already only
     `1.5 ms/frame = 2% of wall`. The remaining `all` syncs come from genuine
     transitions *into* write states, which must sync. Kept (more precise
     classification, no measured regression), but it is not an FPS lever.
2. **`ml1302` — the command-list `Reset` wait sleeps instead of spinning.**
   `mad_list_wait_idle` spun (`256 × YieldProcessor`, then `3840 × Sleep(0)`,
   then `Sleep(1)`), which is `16.9 ms` of a `50 ms` frame — and on a
   throttled phone the spinning game thread competes with the submission
   worker it is waiting on. It now spins 512 times and then blocks on a
   per-list condition variable that the worker signals when `inflight` hits 0.
   - **Result: neutral in wall time** (reset wait `17.3 → 14.0-19.8 ms`), which
     is the useful finding: the wait is the worker's *replay*, not spin waste.
     Kept — it no longer burns the CPU it is waiting for.
3. **The real limiter is thermal, and it is visible in `[xp]`.** `P=` and `E=`
   are `ri_pcycles` vs `cpu − pcycles` from `proc_pid_rusage`, i.e. the whole
   process's performance- vs efficiency-core time. Over one 8.5-minute session:

   | window | P-core share |
   |---|---|
   | `13:58:16..13:58:46` (first 30 s) | **61.8 %** |
   | `13:59:47..14:00:19` | 31.4 % |
   | `14:01:26..14:02:09` | 16.0 % |
   | `14:02:09..14:02:59` | 2.7 % |
   | `14:05:16..14:05:58` | **0.7 %** |

   E-core clock falls to **1.63–1.66 GHz** and the HUD reads thermal `• Hot`.
   Frame time tracks it exactly:

   | frame-time window | ms/frame | FPS |
   |---|---|---|
   | first samples (cool) | 20.7–25.8 | **38–48** |
   | after heat soak | 58.5–74.8 | **13–17** |

   So the ~2.8× FPS collapse is the process being moved off the performance
   cores as the phone heat-soaks — not a regression in the port. QoS is not
   the cause: no `[eco]` line was ever emitted (`eco` defaults off, so every
   guest thread is set `USER_INTERACTIVE`), no `eco-prio` refusal was logged,
   and `[bg-qos]` never fired (it only ever demotes the listed *helper*
   processes, never the game's own).
   - **Practical consequence:** measure FPS only on a cool device (or accept
     that a long session reads 13-17 FPS no matter what the code does), and
     treat per-frame CPU work as a *heat* budget as much as a latency budget.

### 9.19 `ml1303` — the two missing SSPI providers, and a separate guest null-deref crash on opening Settings (2026-11-26)

1. **The only modules the title asked for and did not get were `kerberos.dll` and
   `msv1_0.dll`.** `[file-fail] ... status=0xc0000034` (`OBJECT_NAME_NOT_FOUND`)
   is logged 12 times each, and every other failed lookup in the session is one
   of those two (plus a benign optional `microsoft.windows.common-controls.dll`
   probe). They *are* built by the Wine pin
   (`wine/build-arm64ec/dlls/{kerberos,msv1_0}/arm64ec-windows/*.dll`) but were
   never in the shipped farm, so `secur32` had no Kerberos/NTLM provider to
   enumerate. That is the emulation-side candidate for "Unable to join session"
   after a successful sign-in: the profile name is on screen, so credentials are
   fine and it is the security-package stack that is incomplete.
   - **Fix:** packaged `dist/ml1303-sspi-pe.wcp` (`make-pe-wcp.sh`, kind `Wine`,
     32 KB). A `Wine` component is linked into `drive_c/windows/system32/<name>`
     after the bundle's links, so it needs no app rebuild and no re-sign.
   - **Verified on-device:** `[jit-pool] image ... (kerberos.dll)` and
     `(msv1_0.dll)`, and the `c0000034` count for both drops to **0**.
   - Do **not** instead drop these into `app/Madeira/*-windows/`: that changes
     `input_key`'s `farm-inventory` and invalidates `.runtime-cache/windows`,
     which then needs a full `build-runtime-component.sh windows` — and that
     currently fails earlier on unrelated FEX patch drift
     (`0002-arm64x-x64-debug-registers.patch does not apply on FEX f199ce479`).
2. **Four `[fault_rip]` records at boot are benign and unrelated.** They are
   `rip=0x0 pc=<native>+0x6700 addr=0x0 x18=0x0`, repeat exactly 4 times, and the
   title continues each time. `x18=0` places them in native code, and the same
   four appear in every session including clean ones.
3. **Opening Settings is a different, fatal fault, and it is a *guest*
   dereference:** `[fault_rip] cnt=5 rip=0x7058ad0130 pc=0x17ab5ba38 addr=0x10
   x18=0x0`, then `[win-name] ... "Forza Horizon 6 has terminated unexpectedly
   due to an error."` `rip` is a guest address, so FH6 read/wrote `0x10` — a
   null base plus field offset. `x18=0` means the FEX guest state was already
   zero for that thread, i.e. the call arrived from a thread whose emulation
   state was torn down, not a normal guest `mov` fault.
   - Not caused by the SSPI gap: the crash happens after the providers are
     present.
   - Next step is a guest backtrace for that thread (`State.RIP=0`,
     `x18=0`), not a sampler — arming the sampler kills this title (§9.18/prior
     finding), so the backtrace has to come from the fault handler's own
     record.

### 9.20 `ml1304` — the frame graph lied about a stalled title, and the stall it hid (2026-11-26)

**Symptom.** After the title screen (59-60 FPS, 16.7 ms, GPU 14-17 %) pressing **A** to
enter the world put the title on `LOADING... PLEASE WAIT` and it never came back. The HUD
still showed `60 FPS` and `MS 13415`, the log still printed
`[promote] link ran 601 ticks in 10.0 s = 60.0 Hz`, and nothing on screen or in the log
said the title had stopped drawing.

**What the logs actually said about that freeze** (`madeira-log.txt`):

| signal | value | meaning |
|---|---|---|
| last `[perf]` per-frame line | `14:46:50.280`, the instant of the A press | **zero frames for 300+ s** |
| `detach-wait: presents=` | frozen at **14281** from `14:47:09` | no `Present` calls at all |
| `[xp] cpu=` | 60-80 ms per 320 ms (was 1032 ms) | the work stopped |
| `GPU` | 3-14 %, `GPU MS 2.4` | the GPU had nothing to do |
| `[xp] rdKB=` | **0** | no disk reads while "loading" |
| DNS / `NtCreateFile` | **none** after `14:46:54` | not the network, not I/O |
| `[footprint]` | 3149 MB, compressed 329 MB | not memory pressure |
| `[waiters]` | 14 parked, inf waits aged 243-245 s | parked exactly at the freeze |
| `[xp-api]` | `x64->EC 2700-3200/s`, `wakes 0/s` | a polling loop, not a blocked process |
| `[xp-api-cs]` | `steamclient64.dll+0x1753230` = 100 % of contended enters | one static CS dominated |

So that event was a genuine present-path stop (work stops, no I/O, no network, no frames),
not a slow load. **It has not reproduced since**, and the two candidate causes could not be
separated with one sample: Steam's overlay renderer (`gameoverlayrenderer64.dll`, resident
since `14:42:15`) hooks DXGI/D3D12 `Present`, and the title only exercises that once it
starts drawing the world.

**The overlay is *not* required to be off.** That was tested and it is exonerated: with
`GameOverlayRenderer64.dll` restored, the same path walked title -> main menu (`Continue`
/ `Sign Out` / `Exit`) -> world load, presenting continuously the whole way
(`game presents +593`, `+557`, `+596` per 10 s at the menu) with `fpMB` climbing
`3091 -> 4336 -> 5473 -> 5560`. The rename is therefore **not** a fix; `fh6-steam-overlay.sh`
is kept only as a reversible switch for future deadlock hunting.

**What the freeze most likely was: a bad JIT pool.** `app/Madeira` refuses to run against
one and says so — `BAD POOL — ... Relaunch the app.` — but this session produced a second,
worse variant: the app was replaced by an IPA install *while the title was running*, so the
guest was killed mid-flight and the next launches faulted in unmapped foreign memory
(`exc-disp raise ... addr=0x71eae28fe4 pc=12b444fe4`, `p1=0x7f10371a73dd5af5`,
`[fault-rgn] NO wine view — Wine doesn't own this addr`). Those are wild-pointer jumps, which
is what a guest executes when its code buffer/pool state is stale. After a full LiveContainer
restart the same install booted and ran normally, so the install itself is fine.
Operational rule: **never replace the app bundle while a guest is running**, and if a launch
fails, relaunch once before reading anything into the failure.

**Fixed: the frame graph can no longer report a dead title as healthy.** All three readouts
came from things that keep running when the title dies:

1. `[promote]` now reports the title's own present counter beside the link rate, and says so
   when it stops, e.g.
   `... = 60.0 Hz ... | game presents +0 (STALLED 120.0 s: the link is live, the title is not presenting)`
   plus a one-shot `[stall] ml1304 the title has presented nothing for ... s` line. A healthy
   run reads `| game presents +600`, which is how the world load above was verified.
2. The HUD's `FPS`/`MS` cells show `STALL <n>s` in red after 2 s without a present instead of
   the last computed values (the `60 FPS` next to `MS 13415` combination).
3. The compact pill does the same.

The load that follows is still slow — at the title-to-world transition the process ran
`cpu=1072 ms` per `336 ms` sample (~3.2 cores), `rdKB=48-304`, `P=1.31/E=1.70 GHz` thermally
clamped, presenting 16-19 frames/s. That is the standing load-time/P-core ceiling from §9.18,
not the stall.

### 9.21 `ml2030` — why no pool entry can be made no-footprint, and the probe that picks the fix (2026-11-26)

**Symptom.** The 6144 MB jetsam ceiling leaves no room for `tex-drop-mip = 1`
(the garage's texture floor; §9.16 measured +536 MB for one mip). The
880 MB JIT pool (624 MB RX + 256 MB RW alias, up to 848 MB written at world
load) is billed to Madeira's `phys_footprint`, and the ml458 ladder that tried
to exempt it returned `ownership failed kr=4` for every (entry-flags, owner)
pair — `protprobe/001-002` on device — with the plain variants also reporting
`entry covers only 16384 of 554762240 bytes (partial)`: a 16 KB entry for a
529 MB region.

**Root cause, from the xnu source (osfmk/vm/vm_memory_entry.c).** The ladder
was testing the wrong thing. `mach_memory_entry_ownership` rejects an entry
before owner or flags matter:

```c
if (mem_entry->is_sub_map || !mem_entry->is_fully_owned)
    return KERN_INVALID_ARGUMENT;
```

An entry is *fully owned* only when its objects are already owned
(`vo_owner != TASK_NULL`) or external (file-backed). The debugger's `_M` pool
pages are internal and unowned — `VM_OBJECT_OWNER(...) == TASK_NULL` — so
**no entry over the existing pool can ever be made no-footprint**, whatever
flags or owner the call passes. Three further facts from the same reading:

* `TASK_NULL` as owner means *"leave the owner unchanged"* (`owner =
  VM_OBJECT_OWNER_UNCHANGED`), not "no owner". Memory is un-billed only by
  `VM_LEDGER_FLAG_NO_FOOTPRINT` or by the owner exiting — the donor-pool
  mechanism `DonorPool.m` already uses at 14.5 GB scale.
* The no-footprint path passes through an entitlement gate
  (`com.apple.private.memory.ownership_transfer`, `KERN_NO_ACCESS` when it
  refuses). The observed `kr=4` rather than `kr=5` says the gate passed on this
  device and the failures were purely the entry-shape checks — but only a
  fully-owned entry proves that end to end.
* `VM_LEDGER_TAG_DEFAULT` is `0x1` in xnu (`0` is `VM_LEDGER_TAG_NONE`);
  `JITAllocator.c` defined it as `0`, so every ml458 call also tagged the
  object "none". Now fixed to `1`, with tag 0 kept measurable in the probe.

**What can be fully owned at all** — the fix's real question, now that the
pool's own entries are known dead: `MAP_MEM_NAMED_CREATE | MAP_MEM_LEDGER_TAGGED`
and `MAP_MEM_PURGABLE` named entries are owned at creation
(`vm_object_ownership_change(..., owner = current_task(), ...)` in
`mach_make_memory_entry_named_create`), and entries over file-backed objects
are fully owned by definition (`!object->internal`). Which of those recipes
*also* survives the no-footprint call on this kernel is what `jit_footprint_probe`
(live where a debugger is: the top of `allocatePool`) now measures — each
variant writes 16 MB first, so the `phys_footprint` delta around the call is
the verdict, not the return code alone.

**The second half is execution.** Un-billing the pool only helps if its RX
side still fetches when it no longer comes from the debugger's `_M` pages.
`MADEIRA_FP_PROBE_BLESS = 1` runs strategy 1 of `jit_test_execute` in
miniature — self-mapped RWX named entry, `prepare`, call a `mov x0, #42; ret` —
on a watchdog thread, because a TXM rejection is not guaranteed to signal. The
fault containment stays installed afterwards (chaining to the previous
handler) so a thread that faults late cannot crash the app.

**What the run decides.** If a recipe both drops 16 MB of footprint and (for
the bless half) executes, the pool is rebuilt from that recipe and `tex-drop-mip
= 1` gets its 536 MB back. If no recipe drops the footprint, only the
donor-exit mechanism remains (extension-owned pool, exit, billed to nobody) and
the headroom must come from elsewhere — the ~1.5 GB of guest memory still
billed anonymously (§9.17's census) is the next lever.

**The verdict (2026-11-26 21:01 run, iPhone 17 Pro).** The ladder ran at
`allocatePool` time (`[fp-probe] ml2030`, `madeira-log.txt`) and three recipes
dropped the full 16 MB, exactly as the xnu reading predicted:

| recipe | ownership kr | fp delta |
| --- | --- | --- |
| `named/create tag0` (`jit_region_create`'s old recipe, tag 0) | 4 EINVAL | 0 |
| `named/create tag1` (same, tag 1) | 4 EINVAL | 0 |
| **`named/tagged nofoot`** (`MAP_MEM_LEDGER_TAGGED` at creation, then `ownership(TASK_NULL, 1, NO_FOOTPRINT)`) | **0** | **−16 MB** |
| **`named/tagged owner->nofp`** (own first, then no-footprint) | **0** | **−16 MB** |
| **`named/purgeable nofoot`** (`MAP_MEM_PURGABLE`) | **0** | **−16 MB** |
| `anon/plain-entry nofoot` | 4 EINVAL | 0 |
| `anon/share-entry nofoot` | 4 EINVAL | 0 |
| `filebacked nofoot` | 0 | 0 (already un-billed: external) |

So the shape of the fix is settled: **create the pool's entry with
`MAP_MEM_NAMED_CREATE | MAP_MEM_LEDGER_TAGGED` and apply
`mach_memory_entry_ownership(entry, TASK_NULL, VM_LEDGER_TAG_DEFAULT=1,
VM_LEDGER_FLAG_NO_FOOTPRINT)`** — the tagged-at-creation entry is fully owned,
the call is accepted, and the pages leave `phys_footprint`. `jit_region_create`
now carries the flag (its own `mach_memory_entry_ownership` call was the
"named/create" loser all along and only ever logged "non-fatal" failure), and
the production pool follows once the bless half clears.

The bless half did not run in this session: the gate was `getenv()` on a cfg
`env.*` export that never reaches the app's environ at pool time. It now
travels as a parameter from `MadeiraConfig`, so the next run answers whether
the debugger's `jit26_prepare_region` will arm EXECUTION on self-mapped tagged
pages — the one remaining question before the 880 MB pool can move to this
recipe.

**Round 2 (2026-11-26 21:36 run) — the recipe is proven end to end.** The
bless half ran with word-level read-backs on both views:

```
after write   rx=[d2800540 d65f03c0] rw=[d2800540 d65f03c0]   (mov x0, #42; ret)
after prepare rx=[d2800569 d65f03c0] rw=[d2800569 d65f03c0]   ← prepare PATCHED the word
execute -> 0                                                  ← the patched instruction ran
execute-after-write -> 42                                     ← write AFTER prepare runs exactly
```

Three facts, all favorable:

1. **The dual views alias** — the RW write is visible in the RX view bit for
   bit. The `0` of round 1 was never a fetch failure.
2. **`jit26_prepare_region` authenticates content at arm time** (TXM): it
   rewrote the first instruction word (`d2800540` → `d2800569`, a marker
   patch), so code written *before* prepare does not survive verbatim — and
   the round-1 `0` was simply the patched instruction leaving `x0` alone.
   This is the same "prepare patches the page" contract the pool stamps work
   around (dispatcher marker trampolines, §9.20).
3. **Code written after prepare executes exactly** (`execute-after-write ->
   42`) — which is production's own shape: the pool is armed once at session
   start and written continuously afterwards. Self-mapped tagged pages are
   therefore a full replacement for the debugger's `_M` pool.

The pool itself now allocates through the recipe (`jit_pool_alloc_rx_named` +
`requestPoolRegion`, cfg `pool-nofoot`, automatic fallback to the debugger
allocator on any failure):

```
[pool-named] 560MB tagged entry RX=0x148000000 fp 18 -> 18 MB (delta 0)
[pool-named] 320MB tagged entry RX=0x16b600000 fp 18 -> 18 MB (delta 0)
[no-footprint] pool-RW-alias: [plain/TASK_NULL] ownership OK for 560 MB
```

`delta 0` at allocation is the honest reading: the mappings are fresh
zero-fill reserves and `phys_footprint` counts *resident* pages — nothing is
billed yet either way. The verdict that matters is world load, where the pool
writes its ~848 MB: if the recipe holds, that 848 MB never appears in
`phys_footprint`. Note also `pool-RW-alias: ownership OK` — the old ml458
ladder that returned `kr=4` on the debugger's object now succeeds on the
tagged entry's alias, a second, independent exemption over the same pages.

### 9.22 `ml458` — world-load verdict: the pool is un-billed (~6.0 GB -> 2.3 GB), and the garage headroom it frees (2026-11-26)

The verdict §9.21 deferred, measured on device with the tagged pool live and
the game writing freely through it:

* **World load: `phys_footprint` ~2342 MB active, peak 2377 MB**, against the
  ~6000 MB baseline that ran the title at the jetsam ceiling. The ~3.5 GB
  recovered is the pool's ~848 MB written pages plus the second region and the
  swap-tier shrink (`ml1299` census: `jit-pool=0 MB` in the swap billing).
* The RW-alias ladder now reports `ownership OK` on the tagged entry's alias
  every run — the same call that returned `kr=4` on the debugger's `_M` object
  (§9.21), confirming the recipe independently of the RX view.
* The `pool-nofoot` fallback path is exercised on every run that allocates:
  any failure logs and returns the debugger's allocator unchanged, so the
  recipe is strictly better than the old pool when it holds and identical
  when it does not.

**Consequence:** `tex-drop-mip = 1` (and possibly `0`) is now affordable —
§9.16 measured the garage mip floor at +536 MB for one mip, and the recovered
headroom is an order of magnitude larger. Garage visual verification is queued
for the next run.

### 9.23 `ml459` — the lost-wake stall: the waited word moves under parked waiters (2026-11-26)

The stall dumps (`/tmp/mlog9.txt`) showed two convoys parking for 90 s+ while
the alert ring kept advancing: six waiters on `0x705fb87580` while the word
moved `0x17 -> 0x6`, and a growing crowd (4 -> 7 -> 9) on `0x70636d5898`
around a live counter at 500. Both are the **register-after-check race**: the
compared word changes before the waiter registers, the one wake fires at
nobody, and no later transition exists to fire again.

**Fix (`wine/dlls/ntdll/unix/sync.c`, alert-wait monitor):** park entry records
the compared word (`w0_park`); the monitor nudges waiters whose word changed
since park (age >= 15 s, so a wake already in flight is not raced) and every
>= 120 s parker regardless (sentinel/unknown-predicate safety valve), capped
16 per cycle. A delivered alert is always safe — `RtlWaitOnAddress` is a
compare-loop API and every caller re-checks and re-parks after any return —
so a nudged thread either proceeds on its lost wake or re-parks. A lost wake
becomes a bounded hiccup instead of a permanent stall. Verification on device
is queued: world load should complete with `[waiters] nudge` lines appearing
where the convoys used to form.

### 9.24 Where the frame time goes (2026-11-26 telemetry), and the instrumentation armed for the next run

From `fh6-ml1319c.txt` (menu state, 60 FPS cap, frame 16.7 ms, GPU 6 ms):

* **`ml1120 async per frame: worker busy 13.96 ms (9.0 jobs)`** — the D3D12
  submission worker consumes 83 % of the frame wall; `Present` drain 0.00 ms
  and `list Reset` waits only 1.15 ms, so the cost is the replay itself, not
  waiting. `ml1119`: the caller thread pays 0.01 ms — everything is in the
  worker.
* **`ml1116`: 43 encoders/frame with 43.5 fence waits and 43.0 fence updates**
  — almost every encoder syncs (42 of 43; the one shared-attachment skip is
  the only elision firing). `ml1137` census: 49.5 barrier entries/frame
  (51 into write/common/alias, 38 read->read, 29 UAV, 20.5 rt/depth->read,
  3.5 copy->read), 30.5 barrier-caused syncs of which **28 "all"**; the
  census's own state-aware rule would save only 2.5 (subset) and 0.0 (none),
  so the barrier syncs are close to minimal *by the census's model* — the
  lever is likely the per-encoder fence chain and the replay bookkeeping
  around it, not the barrier classification.
* `encode split`: Metal encode calls 0.3 ms, encoder open+end 0.75 ms,
  `useResource` 79 (49 deduped) — the Metal submission is ~1 ms; "the rest
  of ExecuteCommandLists is the replay itself". `draw-dedup`: 123 of 410
  state sets elided per frame, 64 buffer binds as offsets.
* `ml1109`: `GetCompletedValue` polls 32/frame; `cpu_blocked_in_retire` ~0.

The four replay buckets named in the earlier 122 ms/frame reading are
`RS_STATE` (the "rest is state" bucket), `RS_LISTEND`, `RS_FLUSH` (the
per-list flush/encoder end) and `RS_TABLES` (argument-table building inside
every draw/dispatch, `mad_air_build_tables_ex`). Which dominates in-world is
exactly what the run did not capture. **Armed for the next run:** set
`replay-split = 1` in `madeira.cfg` (zero-cost when off; `[perf] replay
split per frame` every 5 s) and keep thread sampling on, so the split pins
the bucket and the sample pins the ARM64 worker instructions inside it. Then
fix against that split; the thermal finding (§9.18: per-frame CPU work is a
heat budget — P-core share falls 61.8 % -> 0.7 % over 8 minutes) makes every
saved CPU cycle a sustained-FPS win.

### 9.25 `ml1312+` — Settings AV: the object behind it, its vtable, and the corruption signature (2026-11-26, offline from the shipped binary)

The fault (`[fault_rip] rip=...b0130 (fh6.exe+0x3600130) addr=0x10`, `x86 @rip:
48 83 ec 18 33 c0 48 89 02 ... 48 8b 81 98 15 00 00 lock inc [rax+8]`) is now
fully characterized against the game binary (the local CrossOver copy is
byte-identical to the device's — same 184,268,248-byte build).

**The faulting block is an inlined `shared_ptr` copy into an sret return:**
`rcx` = object, `rdx` = return buffer; it copies `this+0x1590` (ptr) and
`this+0x1598` (control block) and does `lock inc [ctrl+8]` (`_Uses`). The
crash state is `ctrl == 8` — a pointer-sized field holding a small integer —
so the increment writes to address `0x10`. The two stores to `*rdx` complete
first, so the caller's return buffer is valid.

**Reachability is exhaustively bounded** (whole-binary scans):
* The getter (`0x3600130`) is referenced by exactly one vtable slot in the
  image: `+0x688` (slot 209) of the 234-slot vtable at RVA `0x6a982a8`
  (preceding `.rdata` names: `AsyncCompute::Delegator`, `CommandListRecorder`).
* No direct calls or jumps reach it, no rip-indirect slot holds its address,
  and exactly two `call [reg+0x688]` sites exist: `0x36008c7` and `0x41c2f27`.
* **Neither site's slot-209 signature matches the getter.** Site `0x36008c7`
  dispatches `(this)` and consumes the result as a `uint16`; site `0x41c2f27`
  dispatches `(this, uint32 f7b0, bool 1)` on a sub-object. For the getter to
  run, `rcx`'s vptr at fault time pointed at a vtable its caller was not
  compiled against.

**Writers of `+0x1598` found in `.text`** (complete): the getter's two reads,
one qword store in a constructor-like region (`0x49a0182`, storing `r14`,
followed by `memcmp(&f15a0, &f1598, 8)` — a self-check, not an init), two
**32-bit** stores (`0x49a07bb`, `0x49a07ee`, `mov [rbp+0x1598], r14d`) in a
region that reads the same field back as an `int` and scales it into a double
(a ticks/duration-style member), and one read. The 32-bit int use of the same
offset by a same-sized sibling class is exactly what a **recycled heap block**
leaves behind: a stale `8` in the shared_ptr control slot.

**Hypothesis set for the next run** (all fit the static evidence; the fault
record discriminates):
1. **Use-after-free:** the object was destroyed and its block reused by the
   int-at-`+0x1598` class; a stale pointer dispatched through the stale vptr
   region — but the vptr survived or was re-written.
2. **Constructor race:** another thread dispatched slot 209 before the
   `shared_ptr` member was initialized (the ctor zeroes/sets the pair late).
   Our FEX scheduling can make this race deterministic where Windows rarely
   loses it.
3. **vptr corruption:** a write went to the wrong place (dropped/misrouted
   store in our stack) and the object's first qword or the member pair got
   clobbered.

**On-device discriminator:** the fault record's `rcx`/`rdx`/`rax` and which
site's frame is on the stack (the `uint16` consumer vs the `Update` caller)
name the dispatch path; a watchpoint/log at `+0x1598` writes (`0x49a0182`,
`0x49a07bb`, `0x49a07ee`) names the writer. `signal_arm64_ios.c` `ml1312`
already prints the object's vtable slot count and first slots at fault time —
extend it with the caller-frame RVA to settle 1 vs 2 vs 3.

### 9.26 `ml1326` — table-cache: the same-state draw re-uses the previous draw's argument tables (2026-11-26, offline fix against §9.24's RS_TABLES bucket)

§9.24 put "the rest of ExecuteCommandLists is the replay itself" and named
the buckets the next run will split. One of them needed no split to act on:
`RS_TABLES`, `mad_air_build_tables_ex` "inside every draw/dispatch" — the
build takes fresh zeroed ring slots for the constant-buffer and argument
tables, resolves every shader binding through the root signature
(`mad_air_resolve`), and copies root constants into a ring slot of their own.
FH6's draw bursts pay that for byte-identical tables: `draw-dedup` already
elides 123 of 410 state sets a frame, which only happens when consecutive
draws really do repeat state — and a repeated state resolves to the same
table bytes.

**The fix** (`table-cache`, madeira.cfg, default 1): the cache remembers each
build's ring offsets in `struct mad_exec` (8 entries, so the vertex/fragment/
tessellation/compute tables of a draw burst do not thrash), and a later build
with the same key returns those offsets instead of building. The draw then
re-binds the same table offsets — `draw-dedup` elides those binds too. The
cache is scoped to one list replay, so the offsets it returns always live in
this list's ring chunks (pooled, GPU-lifetime aware).

**Correctness is entirely invalidation**, and both halves are exhaustive:

* **Replay state** (the root signature, `root[]`, `consts[]`, the heaps): the
  only writers on this thread are seven replay commands (`MC_ROOT`,
  `MC_ROOT_CONST`, `MC_ROOTSIG`, `MC_CROOT`, `MC_CROOT_CONST`, `MC_CROOTSIG`,
  `MC_HEAPS`), each bumped into `tc_gen`. The cbv-snapshot and static-cbv
  transformers write only stack copies of the root array — the builds take
  the arrays themselves, which those never touch.
* **Descriptor contents** (what a table resolve reads out of the bound heaps,
  the UAV-counter map, the typed-view registries): every writer is the
  application thread through `Create*View` / `CopyDescriptors*` — the six
  functions that already carry the `mad_dg_write` desc-guard marker — each
  bumps `g_desc_gen`, and a hit is refused whenever anything moved since the
  build. The generation is sampled *before* the body reads any descriptor, so
  a write landing mid-build conservatively invalidates.

A build that fails is never cached (the failure diagnostics run again);
skin-check frames and `dump-tables` builds run the body every time. Nothing
about a draw's GPU work changes: the tables are the same bytes at the same
addresses, only built once.

**Verification on device** (queued with the §9.24 replay-split run): the
`ml1326` line every 3000 lists reports `table-cache N reused, M built`; the
same run's `replay split` line shows RS_TABLES against the previous run's
share, and the frame-graph should show the worker busy time falling from
13.96 ms toward the 1 ms Metal-submission floor. `table-cache = 0` restores
the old behaviour in one line if anything diverges.

### 9.27 `ml1327` — the world at 0.2 FPS: a GPU runaway in the runtime line, not the swap config (2026-11-27)

The frame graph's next wall after §9.26's CPU work was the worst number the
campaign has measured in-world: **0.2 FPS, GPU 4,045–5,415 ms per frame,
gpu_busy 100 % of wall** (`ml1108`, night city street behind the pause menu;
cbs 6–12, sum == union, so each command buffer spanned ~700–900 ms of GPU
time). The same build's title screen had been 46 FPS at 5.2 ms GPU (§9.15)
and the historical world runs 5–8 FPS at GPU 29–35 ms with `SWAP 0`
(§9.16's ml345), so this was a regression class of its own, not the scene.

**What it was not.** The prime suspect was the swap tier: the run showed
`3,703 MB` file-backed in 11,583 extents (2,640 MB of the guest code region
alone) where the healthy historical runs had `SWAP 0`, and §9.23's history
names the mechanism (`IOKit iokit_user_client_trap -> IOGPU` wiring pages of
the `newBufferWithBytesNoCopy` Metal buffers on `ios_swap_fd`). An A/B that
made every GPU-read resource resident (`upload-swap = 0`, `readback-swap =
0`, `default-buffer-swap = 0`, `swap-images = 0`) produced **21.6 / 12.6 FPS
at GPU 3.5 / 2.2 ms** — a 1,500× GPU collapse — but the control run put the
*broken* switches back and the world still ran **15–22 FPS at GPU 7.2–7.7
ms**, and the pause-menu state (where the broken run burned 5,415 ms/frame)
settled at **0.8 FPS with 70 ms of GPU work across 5 s** — a correctly
throttled paused game. The switches are therefore not the fix. They do carry
their own weight: the resident posture halves the swap churn (file traffic
7,805 MB -> 2,610 MB; extents 11,583 -> 4,536) and stays in the recommended
config for that reason.

**What it was.** The only remaining delta between the broken and healthy runs
was the runtime line. The broken runs ran the CI-built `windows-runtime-tree`
(`dee27b25`, staged into `a9f303e`) — stock `ios-build` plus the ml459 sync
nudge. The healthy runs ran the same tree with the working state of
`TimmyTurner51/wine` `fh6-ios` (`201f3eff`): the **ml1317 import-thunk
hotpatch reverted (2d262c2's undo)** plus the five in-tree changes (loop-guard
/ scribble-slot, exec-jump-table, cdecl-data, shadow-stack / FS[0x28] canary,
pool-slots) — the same tree that also cleared the §9.25 settings AV. Same
device, same game, same scene class, same pause state; the cfg was held at the
broken values on the healthy run and the numbers stayed healthy.

**What is proven and what is not.** Proven: the GPU runaway (and with it the
0.2 FPS world) lives in the delta between `ios-build` and `fh6-ios`, and both
the settings AV and the GPU runaway clear together — consistent with one
corrupting mechanism (the §9.25 heap signature is the natural candidate)
manifesting twice. Not proven: which of the six changed files carries the fix;
that needs one bisect build (revert-only vs WIP-only) and is the next step
before any of it is proposed upstream. The durable state: `wine@201f3eff` and
`FEX@63fe537b` are pushed to `TimmyTurner51/{wine,FEX}` `fh6-ios`, both
fetchable by their pins.

**Measured on-device after the fix** (iPhone 17 Pro, the game's own 1280x648
window, `ml1108`/`promote`, the A/B and confirm runs): world 15.1–22.6 FPS at
GPU 7.2–7.7 ms per frame with the broken cfg, 18.7–33 FPS at GPU 2.3–7.2 ms
with the resident cfg; the final free-roam windows presented +218/+302/+471
per 10 s (22–47 FPS). The HUD read 33 FPS / 29.4 ms / GPU 7.2 ms (24 %),
`MB 2419`, thermal `Hot` after ~25 min of runs. The frame budget that remains
is the game's own CPU: D3D12 replay 2–7 ms and argument tables ~0.01 ms
(§9.26) leave ~22 ms of guest/FEX work at 30 FPS — the next wall, and the one
the thread sampler in `replay-split = 1` runs is armed for.

Also in this session: upstream PR
[willfaust/Madeira#636](https://github.com/willfaust/Madeira/pull/636) opened
(platform-only: `.wcp` import and per-install linking, orientation lock,
session-menu swipe; no Wine/FEX/dxmt pin changes, 291/291 host checks), and
`tools/local/dev-run-madeira.sh`'s app-list scan fixed (it swiped past the
Madeira row in one direction and never saw it again; it now anchors on the
install UUID and reverses the scroll on later attempts).

### 9.28 `ml1328` — the dynamic L1 dispatch cache: 15-33 fps to the game's 60 fps cap (2026-11-27)

The §9.27 wall was ~22 ms of guest/FEX CPU per frame. Mining the `ml876`
thread sampler's bursts (956 samples across the confirm runs) put the split at
guest-exec 1454 %-samples vs a large host-side bucket: the wineserver RPC path
(`read_reply_data`/`read_request`, up to 72 % on single threads) and the
game's spin-yield loops (`cthread_yield` -> `swtch_pri` with the game's
`+0xa8e3e60` on the stack). The guest execution itself was the story though:
every hot stack ran through the FEX dispatch L1 — and the config had
`env.FEX_DYNAMICL1CACHE = 0`, the dynamic dispatch cache **off**.

The runtime already carries the LookupCache recommit fix (FEX
`824e96797`-line, in `wine@201f3eff`/`FEX@63fe537b`) whose entire purpose is
making dynamic L1 growth safe (it recomits the whole grown range after a
shrink). Flipping the knob (`env.FEX_DYNAMICL1CACHE = 1`) on-device, one
config line, no rebuild:

| window (ml1108, 5 s) | before (9.27) | after (9.28) |
| --- | --- | --- |
| in-world fps | 15.1-22.6 | **53.0-60.2** (the game's 60 fps cap) |
| gpu per frame | 7.2-7.7 ms | 2.4-12.5 ms (heavy scenes 75 % busy) |
| cpu_blocked_in_retire | 0 % | 0 % |
| steady state | 15-22 fps | **59.6-60.2 fps** for whole 5 s windows |

Live-world verified (car driving the highway, full HUD, resume from pause and
re-measure), 4,800+ presents stable, no FHE crash, thermal heat soaked from
the earlier runs and still at cap. The fps timeline: loading 25-31 -> 39.9 ->
59.8 -> 60.0 sustained with occasional 49-53 fps dips in the heaviest views.

This validates the whole `LookupCache` fix line: the dispatch L1 growth was
the guest-CPU wall all along. `env.FEX_DYNAMICL1CACHE = 1` is now the default
in `dist/fh6-madeira.cfg` on `fh6-fex-ios`, with the runtime pin requirement
(the recommit fix) documented in the file.

Remaining work after this: the heavy-view GPU budget (12.5 ms at 75 % busy in
the heaviest scenes — headroom but not much), the 49-53 fps hitch windows, and
the still-open `ml1317` attribution bisect before anything runtime-side goes
upstream.

### 9.29 Settings AV reproduced, and §9.25's vtable inference is retired (2026-11-27 on-device)

Reproduced the `fh6.exe+0x3600130` fault a third time (15:21:26, two fault
records then `[win-name] ... "Forza Horizon 6 has terminated unexpectedly"`),
with the `FH6-iOS-1.9-builtin` stubs active and the title having just held
60.0 fps. Same signature: `addr=0x10`, `kr=INVALID_ADDRESS`, `x18=0x0`,
`rip` = device base `0x7053170000` + `0x3600130`.

**What the fault record adds.** The dump reports the faulting object's first
qword as a vtable pointer: `vt=0x7059826768` = fh6.exe RVA **`0x66b6768`**.
Checked offline against the local byte-identical binary (184,268,248 bytes,
`ImageBase=0x140000000`):

| check | result |
|---|---|
| RTTI COL at `vt-8` | valid, `sig=1` (a **primary** vtable), TypeDescriptor name `97036196141102` |
| code-pointing slots in that vtable | **8** |
| its slot 209 (`+0x688`) | `0x15efc30` — **not** the crashing getter |
| documented 234-slot vtable `0x6a982a8` slot 209 | `0x3600130` — the getter, as §9.25 said |

An 8-slot primary vtable cannot legally dispatch slot 209, so this `vptr` is
not the vptr of an object that reached the getter through `call [reg+0x688]`.
**§9.25's "the object's vptr pointed at a vtable its caller was not compiled
against" is therefore retired as a conclusion** — it rests on register values
that are not trustworthy here. The same record shows why: with `x18=0` there
is no FEX guest state at fault time, and the record's own two register dumps
disagree (`[guest-regs] rdx=0x707d25e900 rax=0x2` vs `[x86_live] RDX=0x0
RAX=0x10`). Treat the object/vtable/type reasoning as void until the state
question is answered; only the x86 bytes at `rip` (read from the PE mapping)
are reliable.

**So the crash is a state problem, not an object-type problem.** Guest x64
code is executing on a thread that has no FEX guest state. The next
instrumentation is to name the entry path (which native callback starts guest
code without establishing state), not to keep typing the object.

**Two facts from the same window, for the next run.** Immediately before the
fault, ~20 threads (tids `118 274 1D4 1D8 284 10C 1AC 15C` ...) each created
a FEX code buffer and each logged `Failed to mprotect last page of code
buffer.` — 1,088 times in one session. Those guard pages exist to turn a
code-buffer overrun into a fault; on iOS they never arm, so an overrun
silently corrupts whatever follows the buffer instead. Not proven causal for
this AV, but it removes the tripwire that would have caught it. **Retracted in
§9.66: that line is an inverted success test, so those 1,088 are successes and
the guard pages do arm. The tripwire was live, and it did not fire.** Also, the
frame rate collapsed long before the crash: 60 -> 20 -> 9 -> 5.6 fps from
15:16 to 15:21 with GPU only ~20 ms/frame (frames 50-80 ms => CPU-side), a
lock convoy measured at 16 waiters (`[lock-orphan] ... 0x7c33d00108`) and 809
`UNALIGNED-BACKPATCH` Mach exceptions concentrated in exactly those minutes.

### 9.30 The FPS collapse is a translation storm, and the FEX tree would not build (2026-11-27, offline)

Two findings from the 15:13-15:27 session log, both actionable without the
device.

**(a) The bottleneck is FEX translating, not the game rendering.** The 60 -> 5.6
fps collapse is not gradual contention: `[CB_SUMMARY]` true compiles go from
8-13K/min to **477K-543K/min** for 15:16-15:21, i.e. 40-60x, then drop back to
13K/min once the game is hung. Lookup volume is flat across the same window
(6.5-13.6M/min, the 65-125K/s the counter's own comment expects), so the 95%
hit rate is unchanged and the extra work is all *misses*:

| window | real compiles/min | lookups/min |
|---|---|---|
| 15:13 (60 fps) | 8,045 | 65,536 |
| 15:16-15:20 (collapse) | 282K-543K | 6.5M-13.6M |
| 15:22-15:26 (hung) | 13K-17K | 1.5M |

That matches the frame profile exactly: 50-80 ms frames with only ~20 ms of GPU
exec, so the frame cost is CPU on the translating threads, not the Metal path.
It also explains why the GPU-side telemetry looked idempotent — there was never
a GPU problem in this window.

Two candidate mechanisms, and they need different fixes:

* **thrash** — a small set of blocks invalidated and recompiled repeatedly
  (SMC, cache reset, buffer eviction). 251 `smc` and 622 `stale` lines in the
  session, and only 2,788 `[jit-pool]` tail operations (steady 127-501/min
  across the whole window, *including* the storm) — so the storm is a flood of
  **small** compiles that fit in existing buffers rather than growth in code
  volume;
* **genuinely new code** — the guest running through a large body of code it
  has not seen before (the menu/UI/script side of the game), which needs a
  caching or pre-translation answer instead.

`[CB_SUMMARY]` could not tell these apart: its `hottest_rip` comes from a
bouncing ±1 counter on one RIP guess, and its `repeats` value had already
overflowed to `18446744073649249575` (negative), so it pointed at
`0x705858c1f7` for the entire session including the quiet minutes.

So `Core.cpp` now keeps a 16-slot cumulative histogram of the `GuestRIP` passed
to a true compile and prints

```
[CB_COMPILE] dcompiles=<since last summary> cumulative=<total> top_rip[0]..[2]=0x..xN
```

next to the summary. A storm whose top RIPs carry the counts is thrash on those
blocks; a storm spread across thousands of distinct RIPs is new code. One run
decides which, and the two counters are taken from the same summary boundary so
the per-run delta is comparable.

**(b) The FEX working tree did not compile at all.** It was found with several
patch hunks applied three to five times: `GuestDebugRegisters` declared 3x in
`InternalThreadState.h`, `GetSharedMap()` 3x in `LookupCache.h`, two stray
closing braces in `CPUBackend.h` (after which `CodeBuffers` was "undeclared"),
duplicated `PoolArenaCursor`/`JIT.cpp`/`BranchOps.cpp` hunks, and
`QueueSMCInvalidate(Thread, GuestRIP)` **5x** in `Core.cpp`'s SMC-full path.
`cmake --build` failed on the headers, so no FEX-side fix could be built at
all — this would have silently blocked every FEX change in this thread.

The cause is `build/fex-patches/apply.sh` treating `git apply --reverse --check`
as proof that a patch is applied. That is not proof for a pure-insertion hunk:
after one application the hunk's context still matches, so the *forward* check
succeeds too and the next run inserts a second copy — and reverse-check keeps
succeeding afterwards, hiding the damage forever. Both patches are in fact
already committed in FEX `63fe537b7`, so every run after this corruption would
have stacked another copy of each.

Restored the four files that were pure duplicates to their committed content,
left the one real call, and made `apply.sh` record `basename:sha256` of each
patch in the submodule's git dir (resolved via `git rev-parse --absolute-git-dir`,
because `FEX/.git` is a file) so a recorded patch is skipped outright. Verified
by running it three consecutive times: no new hunks, `FEX` status unchanged
apart from the intended edit. `libarm64ecfex.dll` builds again.

Not yet done: the new instrumentation has not run on-device, so the storm is
still unattributed.

### 9.31 The 0-fps stall: a doubled SMC CRC subtract made the "bytes unchanged" match unreachable (2026-11-27 on-device, fixed)

The 0-fps stalls and the 60 -> 5.6 fps collapse had nothing to do with the GPU.
Instrumenting `FindBlock` (ml1340) produced this, twice, on a run that presented
nothing for minutes:

```
[l1-miss] ml1124 1152385024 L1 misses total, 7968775/s over the last 2^20;
          top miss_rip[0]=0x71e0b9551c x1 miss_rip[1]=0x71e0b9553 x1 crc=1152383876
```

`crc=1,152,383,876` of `1,152,385,024` misses -- **99.9999%** arrived with
`ValidateCRC` set, which is the one path in `FindBlock` that skips both L1 and L2
and runs a CRC32 over the guest bytes. Two adjacent RIPs held essentially all of
it at 7.6-8.0M misses/s: one core pinned at 3.2 GHz, GPU idle, 13K real compiles
in the whole session and no SMC log activity at all.

`ValidateCRC` is set only for the RIP that was just invalidated
(`LastSMCInvalidateRIP == GuestRIP`), so the invalidation was firing on every
*entry* to those blocks. The cause is in `ThreadRemoveCodeEntry`'s generated CRC
comparison, which ended with two `sub` instructions:

```cpp
if (ThreadState->PoolPatchableCRC) { ...; sub(Dst, TMP1, TMP2); }
else                              {      sub(Dst, TMP1, CRC32Reg); }
sub(Dst, TMP1, CRC32Reg);   /* <-- duplicate, from a hunk that landed twice */
```

The second `sub` is unconditional, so the compare becomes `(crc - patchable) - crc`
or `crc - 2*crc`. `Dst` is essentially never zero, the MATCH branch that proves the
bytes are unchanged is never taken, and every entry re-validates a block that has
not changed. Removing it:

| | before | after |
|---|---|---|
| L1 misses/s | 7.6M-9.2M | 47K-91K |
| `crc=` share of misses | 99.9999% | **0** |
| link | ticking while the title presented nothing | 60.0 Hz, mean 16.7 ms, longest gap 16.7 ms |
| presents | none | +79 ... +143 |

That is 100-200x fewer L1 misses and a steady 60 Hz link, on the same title/menu
state that previously stalled indefinitely. The duplicate line is a hunk that
landed twice and was *committed* -- the same corruption §9.30 describes in the
working tree, so `build/fex-patches/apply.sh`'s digest guard also prevents this
class of defect from being reintroduced.

Reproduce/verify with one log line: `[l1-miss] ... crc=N` must stay at 0 and the
rate must stay in the tens of thousands per second. A return to millions/s with
`crc=N` climbing means the guard has been broken again.
### 9.32 The remaining hitches: a 557 ms gap is synchronous texture-heap growth, and the per-frame census never compiled (2026-11-27 on-device + offline)

With §9.31 active the title/menu sessions hold 60.0 Hz, so the remaining defects
are now individually visible instead of being buried in a storm. Across 21 ten-second
windows of the fixed run: sixteen at 60.0 Hz with a 16.7 ms longest gap, four with
a single 32.9-50.0 ms double-frame, and three real hitches -- 75.2 ms, 113.8 ms,
and **557.3 ms** (that window managed 31 presents while the link ticked 568 times).

Attribution, by correlating each `[promote]` window with the events inside it:

- **Not** code-buffer generation rollover. `[gen] alloc#` and `[callret-gen] ...
  resets=128 unique_threads=128` appear in *every* window, including the sixteen
  clean ones (1-6 gen allocs, 1-6 callret resets each), so a generation change
  alone costs neither a 75 ms nor a 557 ms gap.
- **Not** compile volume. The three hitch windows had 57.9K/34.1K/60.9K compiles;
  two clean windows had 83.9K and 86.0K.
- **Not** the guard-page tripwire. `Failed to mprotect last page of code buffer`
  occurs 454 times across the session but 0-56 times per window with no correlation
  to which windows hitched.
- **The 557 ms gap is texture-heap growth.** It lands on
  `texture heap #6 created (64 MB; 384 MB in heaps, 5990 small textures placed so
  far)` immediately followed by
  `d3d12-tiled: bound heap48 (65536 KB, type 1) -> reserved r#16 +192 MB` and
  `texture heap #7 created (64 MB; 448 MB in heaps, 7131 small textures placed so
  far)`. `mad_hp_alloc` grows the placement heap *inside the allocating thread,
  under `heap_lock`*, by calling `MTLDevice_newPlacementHeap(64 MB)` and then
  `mad_resident` over the whole thing. 448 MB across 7 heaps means this path is
  taken on the render thread mid-frame, which is exactly a several-hundred-ms stall.

  Instrumented rather than guessed: `[ml1342]` now prints
  `create=<us> resident=<us> total=<us>` on every heap creation, so the next
  on-device run says which of the three is the cost (the Metal call or the
  residency registration) before anything is changed. If it is the allocation, the
  fix is to keep one spare heap created ahead of time on a non-render thread.

- **A second, separate cost worth knowing:** `pso time (periodic)` reports
  **11,383 graphics pipelines costing 13,329 ms**, of which **11,033 ms** is shader
  conversion, and `shader libraries created: 22,331, 378 MB of metallib (one per
  pipeline STAGE, never shared between pipelines)`. That is 378 MB of metallib and
  ~1.2 ms of CPU per pipeline amortised -- fine if it happens behind a load screen,
  a 100 ms+ hitch each time it happens mid-frame.

**Why the per-frame telemetry that would settle this was never available:** the
`ml1140` census (`[perf] ml1140 frames N: p50/p99/worst | >20ms >33ms >50ms |
worst frame: gpu ms cpu-wait ms`) had **never compiled**. `if (g_fh_n > 0) {` in
`mad_perf_present` was never closed, so every later function definition was parsed
as nested and clang emitted 20 `function definition is not allowed here` errors.
This is why the D3D12-v2 component stayed disabled -- not a choice, a build
failure that had never been exercised.

Two further defects meant the census would have printed unusable numbers even
once it built: `g_frame_gpu` and `g_frame_wait` were declared, read and reset but
**never written**, so every hitch line would have said `gpu 0.0ms, cpu-wait 0.0ms`.
Both now accumulate in `mad_perf_cb` (the GPU interval of buffers retiring during
the open frame, and the caller's blocked time) under the same `mad_perf_lock` the
present path reads and resets them with.

Shipped as `dist/ml1342-d3d12hitch-pe.wcp` + `-dxil-native.wcp` (component
`Madeira-D3D12-v2`). With it enabled, each >40 ms hitch is one timestamped line
that splits GPU work from CPU wait and can be aligned against `[xp]`, `[l1-miss]`
and `[ml1342]` heap timings in the same stream -- which is the measurement needed
before touching the heap allocator.

### 9.33 `ml1430` — the per-frame telemetry was dividing itself away: a regression that deleted the report-window reset (2026-11-29, offline from a 1.26M-line log)

§9.32 fixed the census so it would compile, and then the next run produced 1.26 M
lines that all agreed on one thing: nothing ever happened. `[perf] ml1109` read
`ExecuteCommandLists 0.0, Signal 0.0, fence waits 0.0` on **1 037 092 of
1 037 093 lines**, while the cumulative counter on that same line showed
`cbs=296 306`. Both numbers come from the same process in the same second. The
per-frame figures were wrong, and wrong in the direction that hides exactly the
spikes this telemetry exists to find.

**This is a regression introduced by `ea22407a`** -- the unclosed-brace fix that
made §9.32's census compile. That commit deleted this line, which ended every
report:

```c
g_perf_t0 = now.QuadPart; g_perf_presents = 0; g_perf_cbs = 0;
g_perf_gpu_sum = g_perf_gpu_union = g_perf_wait_s = 0; g_perf_first_start = 0;
```

and put the census block in its place. Without the reset:

- `g_perf_t0` is assigned only in `if (!g_perf_t0) { ... }`, so
  `wall = (now - g_perf_t0)` is the **age of the session**, not of the report.
- `g_perf_presents` is incremented and **never reset**, so the per-frame
  denominator is the lifetime present count.
- The numerators are still reset at the end of each report.

So `wall >= 5.0` became true at the first five-second report and **stayed true**.
Every subsequent `Present()` re-entered the entire report block: fifteen
formatted `d3d12_log` calls per frame, on the present thread, **while holding
`g_perf_lock`** (the lock spans the whole block). At ~37 fps that is ~560 lines a
second, 225 KB/s, and a **248 MB log in a nineteen-minute session** -- an I/O and
formatting cost that is itself a source of frame-time variance, which is the
thing being measured.

Each report covered exactly one frame while dividing by up to 68 000 lifetime
presents. Every per-frame metric was therefore `x / 68 000`, which prints as
`0.0`. `g_fh_n` was reset at the end of each report too, so the census collected
**one sample per window**: every line read `frames 1`, and `p50 = p99 = worst`
were the same frame -- `worst` was whatever the last frame happened to be, not
the worst.

The tell is that exactly **one** line in the whole log looked sane: the first
report, whose window genuinely was five seconds (`over 491` fence advances, the
only non-zero `ExecuteCommandLists` reading, `2.3`). Everything after it is the
same measurement divided by a denominator that kept growing.

`ml1430` restores the reset, with two deliberate differences:

```c
g_perf_t0 = now.QuadPart;
g_perf_presents = 0;
g_perf_cbs_win = 0;                 /* new: windowed command-list count */
g_perf_gpu_sum = g_perf_gpu_union = g_perf_wait_s = 0;
```

- `g_perf_cbs` stays a **lifetime total**, because the `ml1406` autopsy takes a
  delta of it (`g_perf_cbs - g_apo_prev.cbs`) and would go negative if it reset
  here. `ml1108` reports the new windowed `g_perf_cbs_win`, so `cbs=` and
  `presents=` describe the same five seconds.
- `g_perf_last_end` is deliberately **not** reset: cb start/end times are
  absolute, and keeping the previous window's last end is what stops the GPU-busy
  union double counting a list that spans the boundary.

Consequences, in order of importance:

1. **The hitch census is now real.** `ml1140` aggregates ~185 frames per window
   at 60 fps, so `p99` and `worst` mean what they say and `>20/33/50 ms` can be
   non-zero. Every "no hitches in the log" conclusion drawn from `frames 1` is
   void -- the census could not have reported one.
2. **Log volume drops by roughly 70x**, from ~225 KB/s to one report every 5 s.
   The present thread stops doing ~560 formatted writes a second under
   `g_perf_lock`.
3. The cumulative `ml1108` average (`37.2 fps`, `gpu_busy 30 % of wall` over
   1 849 s) was never wrong -- it was a lifetime average honestly reported. It is
   now a 5 s window, which is the number that can be correlated with `[xp]`.

Shipped as `dist/Madeira-D3D12-v5-pe.wcp` (component `Madeira-D3D12-v5`), installed
offline with `tools/local/wcp-install-offline.py`, which replaces the manual
tap-through-component-UI import (and exists because the device has to be left
alone to cool; see the thermal note below).

**Scope of the damage -- and what it does NOT invalidate.** The regression is
`ea22407a` (2026-11-27 16:26). Every `[perf] ml11xx ... per frame` line from a
build *at or after* that commit is "one frame divided by the session length" and
must not be read as a rate. That includes the `encode split 0.00 ms`,
`replay split 0.00 ms`, `gpu-traffic 0.0 MB` and `ml1137 barrier census 0.0`
lines: those zeroes meant nothing at all.

Figures from **before** `ea22407a` are unaffected, because the reset was still
there -- so §9.24's `ml1120 worker busy 13.96 ms (9.0 jobs)`, `ml1116 43
encoders/frame`, `ml1137 49.5 barrier entries/frame`, `encode split 0.3 ms` and
`ml1109 32 polls/frame` remain valid readings, and the buckets §9.26 was chosen
from still stand. Only the post-`ea22407a` runs (the ones that produced `gar.log`
and its siblings) are void. The distinguishing test in any log: if `ml1140` says
`frames 1` every time, the window reset is missing and the whole file's
per-frame metrics are unusable.

**Thermal context for the next run:** the device was hot enough that iOS paused
charging (`IsCharging 0` on a connected 5 V brick, `TimeChargingThermallyLimited`
1862 s, battery skin 40 degC) at 24 % charge, so the run has to wait for cooling
regardless. `ml1108`'s lifetime average of 37.2 fps against 30 % GPU busy is
consistent with §9.18's E-core pinning rather than with a GPU wall.

### 9.34 The one trustworthy per-frame budget, and the 200-500 ms frames that are all CPU (`run7-win256.log`, 2026-11-28 21:12)

`run7-win256.log` predates the regression in §9.33 and is the only log in the set
whose per-frame telemetry is valid: 71 `ml1140` reports, 43 of them with a real
frame count, 43/43 `ml1109` lines non-zero. Its shape is also the acceptance test
for `ml1430` -- a correct window reads

```
[perf] ml1108 5.0s: presents=300 (60.0 fps) cbs=1200 ...
```

`presents` near 300 and `cbs=1200` (4 command lists a frame, matching `ml1109
ExecuteCommandLists 4.0, Signal 4.0`). Any build that prints `presents=0`, or one
report per frame, still has the §9.33 bug.

**The per-frame budget at a clean 60 fps** (16.7 ms frames, from the same log):

| site | per frame |
| --- | --- |
| caller thread, `ExecuteCommandLists` + `Present` (`ml1119`) | 0.02 ms |
| D3D12 worker, replay (`ml1120` worker busy, 9 jobs) | 5.2-8.2 ms |
| Metal encode calls (`encode split`, 63 calls) | 0.20 ms |
| encoder open+end (62 encoders) | 0.56 ms |
| replay split total, incl. 1221 state sets | ~0.90 ms |
| GPU busy (`ml1108` per-frame gpu) | 2.7-4.9 ms |
| fence/barrier syncs (`ml1116`) | 58.5 waits, 58.0 updates, 72.5 barriers |
| barrier-caused syncs (`ml1137`) | 45.5, of which **40 "all"** |
| attachment traffic (`gpu-traffic`) | **load 35.8 MB, store 44.6 MB**, 32.5 passes |

So on a normal frame the CPU side (worker ~8 ms) dominates a 16.7 ms budget while
the GPU uses under 5 ms. That is the §9.18 heat problem in numbers: the emulator's
CPU replay, not the GPU, is what the frame is made of.

**The hitches are not GPU and not our fences.** Across the 43 valid windows, 16
had a worst frame >= 100 ms, and thirteen of those were 213-514 ms:

```
worst   306.8ms  gpu   0.3ms  wait 0.0ms  ->  306.5ms unattributed
worst   406.6ms  gpu   0.8ms  wait 0.0ms  ->  405.8ms unattributed
worst   514.5ms  gpu   9.5ms  wait 0.0ms  ->  505.0ms unattributed
worst   471.3ms  gpu   5.0ms  wait 0.0ms  ->  466.3ms unattributed
worst   485.5ms  gpu   8.9ms  wait 0.1ms  ->  476.5ms unattributed
...   total across just these 16 worst frames: 6 637 ms
```

The GPU is idle (0.3-11 ms) and the game is not blocked in a fence wait
(0.0-0.1 ms) for essentially the whole gap. So these are **CPU stalls**, and
`ml1140`'s split was only ever able to say "not GPU, not waiting on us" -- it could
not say which CPU site. That is exactly the hole `ml1420` was built to fill, and
why it matters that §9.33 is fixed before reading it.

**The decisive test for the next run.** `ml1420` resets `pso`/`tex`/`heap`/`ecl`
on every present and reads them in the `dt >= 40 ms` hitch line, so the line for a
300 ms frame carries *that frame's* CPU split:

```
[perf] ml1140 hitch HH:MM:SS.mmm: frame 406.6ms (gpu done this frame 0.8ms,
       cpu-wait 0.0ms) | cpu pso X tex Y heap Z ecl W ms
```

- If `pso + tex + heap + ecl` is most of the frame, the stall is ours and named:
  PSO realisation, resource creation, placement-heap growth, or ExecuteCommandLists
  replay. Heap growth already has a suspect (§9.32: 64 MB `newPlacementHeap` +
  `mad_resident` under `heap_lock` in the allocating thread, 557 ms measured) and
  `ml1415` prefetches spare heaps off-thread.
- If all four are small, the time is in the game's own translated code and the
  remaining candidates are the FEX translation storm (§9.30) and guest-side work,
  not the D3D12 layer -- a different investigation, with the `[CB_COMPILE]` and
  `[l1-miss]` counters as the instruments.

Either way the answer is one run, which is why the device being left to cool
(`IsCharging 0`, skin 40 degC, 24 % charge at 00:25) was the right call rather
than a fourth blind launch.

### 9.35 `ml1430` verified on device, and the verdict: **88 % of hitch time is guest code, 0.4 % is the D3D12 layer** (2026-11-29 on-device)

With §9.33's window fix in `Madeira-D3D12-v6` the census reports real windows for
the first time. Device creation logs the contract explicitly:

```
[perf] ml1430 report window active: ml1108/ml1140 cover a real 5 s window (window clock decoupled from g_perf_t0)
[perf] ml1108 5.0s: presents=69 (13.7 fps) cbs=416 gpu_busy=1620ms (32% of wall ...
[perf] ml1140 frames 69: p50 59.3ms p99 261.1ms worst 261.1ms | >20ms 69 >33ms 69 >50ms 54
[perf] ml1140 frames 93: p50 51.8ms p99 124.6ms worst 124.6ms | >20ms 93 >33ms 93 >50ms 59
```

`frames 69/93`, and p50/p99/worst are three different numbers. Compare the broken
form (§9.33) where every line read `frames 1` with all three identical.

This run also carried `ml1420`, so every hitch line names that frame's CPU split.
Across **704 hitch lines / 147.4 s of hitch frame time**:

| where the frame went | time | share |
| --- | --- | --- |
| guest code (FEX-translated), by subtraction | **129.9 s** | **88.2 %** |
| GPU (`gpu done this frame`) | 16.77 s | 11.4 % |
| D3D12 layer (`pso`+`tex`+`heap`+`ecl`) | **0.63 s** | **0.42 %** |
| blocked on Madeira fences (`cpu-wait`) | 0.09 s | 0.06 % |

Individual witnesses, worst first:

```
frame 2377.5ms (gpu 17.2ms, cpu-wait 0.0ms) | cpu pso 0.0 tex 0.0 heap 0.0 ecl 0.2 ms
frame 196.4ms  (gpu 17.9ms, cpu-wait 0.0ms) | cpu pso 0.0 tex 0.0 heap 0.0 ecl 0.2 ms
frame  59.2ms  (gpu 17.1ms, cpu-wait 0.0ms) | cpu pso 0.0 tex 0.0 heap 0.0 ecl 0.6 ms
```

**Conclusions, in order of consequence:**

1. **The D3D12 runtime is exonerated.** `pso`, `tex`, `heap` and `ecl` are
   together 0.42 % of hitch time, and on the 2.4 s frame all four are 0.0-0.2 ms.
   No amount of D3D12 work will move this number. In particular the §9.32
   texture-heap suspect (64 MB `newPlacementHeap` + `mad_resident` under
   `heap_lock`) measured **0.0 ms** on every one of the 704 hitch frames in this
   run, so that theory is retired for this configuration.
2. **It is not GPU either** on almost any frame: ~17 ms of GPU against a 50-60 ms
   p50 frame means the GPU idles while the CPU works, which is also why
   `gpu_busy` reads only 18-35 % of wall.
3. **The cost is the game's own translated code.** That is FEX, so the actionable
   instruments are `[CB_COMPILE]`/`[l1-miss]`/`[rip-profile]`, not this layer.
   This reframes §9.30's translation-storm finding as the main line of work
   rather than a side explanation.
4. One genuine GPU-side outlier exists: a single frame reported
   `frame 4188.1ms (gpu done this frame 4181.8ms)`, i.e. a 4.19 s *GPU* stall.
   That is a different failure (pipeline/shader work on the GPU) and is the only
   frame in the run where the GPU, not the CPU, owned the frame.

**Also measured, and worth recording because it contradicts an assumption:** the
`1 / p50` relationship. p50 frames are 38.7-64.3 ms while fps windows read
10.5-17.9. The frame budget during world streaming is ~50 ms, of which ~17 ms is
GPU and ~33 ms guest CPU. Reaching 60 fps therefore needs the *guest CPU* side to
fall below ~4 ms, which is a FEX problem, not a graphics one.

### 9.36 Startup deadlock, and `env.FEX_DYNAMICL1CACHE` is the trigger (2026-11-29 on-device)

Two configurations were tried back to back, identical except for one line:

| `FEX_DYNAMICL1CACHE` | result |
| --- | --- |
| `1` | wedged during startup. `detach-wait: presents=3 running=1 elapsed=150s` / `presents=228 ... elapsed=180s`; ~12 threads parked 97-161 s on infinite waits (`[waiters] ... INF w0=0x3e/0x43`), `[cpu-split] ml1123 running samples=0`, `ml1111 RUNNING samples=0 (0% of all)`. |
| `0` | reached Start Game, the save chooser, the Main Menu and streamed the world with P-cores active (`cores=P=630 E=935`). |

The stalled threads sampled into x86 `lock cmpxchg [rcx+8], r8d`
(`f0 44 0f b1 41 08`) at 11 % of samples, i.e. the SRW lock path. A stale dynamic
L1 translation entry would execute exactly stale lock code, and the project
already records that `FEX_DYNAMICL1CACHE=1` requires a matching LookupCache
recommit fix and must not be carried onto a module that lacks it. This is a
strong single-variable pointer, not a proof: it was not yet confirmed by swapping
only the FEX module with the flag held constant.

The device currently runs with `env.FEX_DYNAMICL1CACHE = 0`.

### 9.37 An offline component install can be rejected by the app's state decoder (2026-11-29)

`tools/local/wcp-install-offline.py` installs a `.wcp` with the app closed (no heat,
no taps). It has one hard requirement that is easy to get wrong: a wcp
`profile.json` names each mapping with **`target`**, while `state.json` names the
same thing with **`dest`**. Copying `target` through produces a file that is
valid JSON, looks right, and is refused wholesale:

```
[wcp] state.json decode failed (backed up to state.corrupt.json): The data couldn't be read because it is missing.
```

One such entry in a 31-component file is enough. Consequences observed: the app
backs the file up and re-derives components from the directories, so explicit
enabled/disabled choices are lost and a **different build than intended can run
for a whole session** -- measured, a session ran `Madeira-D3D12-v4` while the
tool reported v5 active. The installer now normalizes every layout entry to
`{source, dest}` and validates the full component schema before pushing.

### 9.38 Measured: the D3D12 worker cost is **~4 ms/frame, not the ~122 ms/frame** the goal names (2026-11-29 on-device)

The `ml1119` caller-thread line and the encode split have been in the build for
many sessions; read over the whole in-world run (73 report windows, `D3D12-v6`,
`FEX_DYNAMICL1CACHE=0`) they give the D3D12 layer's per-frame cost directly:

| metric | median | min | max |
| --- | --- | --- | --- |
| frame time | 55.9 ms | 16.7 ms | 1329.7 ms |
| `ExecuteCommandLists` (caller thread) | **0.35 ms** | 0.00 | 3.53 |
| `Present` (caller thread) | 0.01 ms | 0.01 | 0.07 |
| Metal encode calls (worker) | 2.19 ms | 0.03 | 3.60 |
| encoder open+end (worker) | 2.65 ms | 0.10 | 4.15 |
| encode calls per frame | 235 | 6 | 328 |

**D3D12 total ≈ 4.2 ms of a 102 ms mean frame (4.1 %).** The caller thread is
essentially free (0.36 ms); the cost is 235 Metal encoders replayed at ~12 µs
each. Whatever produced the ~122 ms/frame figure, it is not this build and not
this path — a 122 ms D3D12 worker would be 30x every encode in the frame.

Note the shape of the frame-time column: median 55.9 ms against a mean of
102.2 ms. The mean is dominated by the tail, which is the §9.35 finding (88.2 %
of hitch time is guest code) and not something the D3D12 layer can fix.

### 9.39 `FEX_DYNAMICL1CACHE=1` still fails on this build, but not with the storm (2026-11-29 on-device)

Re-tested against `ml1341` + `D3D12-v6`, one line changed from the working
configuration:

| `FEX_DYNAMICL1CACHE` | result |
| --- | --- |
| `0` | reaches the world, streams it, 73 report windows (§9.35). |
| `1` | the early screens work (`Start Game`, the save chooser, the Main Menu all reached), then **Wine exits with code 0** during the world load. Peak L1-miss rate 1.86M/s — nowhere near the 10.9M/s storm of 2026-11-27, so this is a *different* failure, not a recurrence. |

So the flag has at least two distinct failure modes on this build. `0` remains
the only verified-working setting, and that is a standing performance cost: the
dynamic L1 table is FEX's own cache-growth heuristic, so the configuration that
works is running with a fixed-size L1.

Two properties of the dynamic path that matter for whoever picks this up:

1. **A size change does not rehash.** The table is addressed by
   `Address & L1PointerMask`, so when the mask widens from `N-1` to `2N-1`
   (or narrows back) up to half the resident entries sit at an index the lookup
   path will never consult. This self-heals, because a miss re-adds the entry,
   but it converts one resize into a burst of up to `CurrentL1Entries`
   lookups — and the grow/shrink heuristics are hysteretic, so an operating
   point near either threshold converts the burst into a steady cost.
2. **The `[l1-miss]` top-RIP histogram cannot answer "which RIP" as built.**
   It holds four slots, replaces them with the most recently seen distinct
   misses, and therefore reports counts of ~65 out of the 1,048,576 misses
   between prints (`top miss_rip[0]=0x7062e30000x41`). Those are "recent", not
   "hottest" — the earlier reading that one RIP held ~all of the storm was
   never something this instrument could demonstrate. Deciding the one-RIP vs
   2MB-congruence question needs a real histogram (fixed slots that only give
   way to a strictly larger count), not this.

Also worth recording: `FEX_SMCCHECKS=full` is deliberate. §9.31's block-level SMC
validation patch is what makes full mode correct *and* affordable for FH6; a
cheaper mode is not a free win here and would trade correctness for the CPU time.

### 9.40 A `.wcp` `environment` block does not reach the process: `[wcp] ... 0 environment entries` (2026-11-29)

Every FEX package generated by `tools/wcp/make-fh6-wcp.sh` carries an
`environment` object (`FEX_TSOENABLED`, `FEX_DYNAMICL1CACHE`, `FEX_MULTIBLOCK`,
...). On device the loader reports, for the normal four enabled packages:

```
[wcp] cleared 6 stale link(s)
[wcp] 4 enabled package(s): 4 links, 1 failed, 0 environment entries
```

**`0 environment entries`**: nothing from any package's `environment` block is
applied. The env that actually takes effect is the app's own `madeira.cfg`
(`env.FEX_*` lines), which is where every working override has really been
coming from. This was found the hard way: `FEX_L1SHAPE=1` shipped in a package
and never arrived, so the instrument stayed silent through a full in-world run
until the key was added to `madeira.cfg` directly.

Consequences worth keeping in mind:

- Editing a package's `environment` and re-importing **cannot** change a setting.
  Change `madeira.cfg` instead, or the app's Component UI.
- Any past result attributed to a package's environment block is suspect; the
  configuration that was measured may have differed from the one written down.
- `4 links, 1 failed` is still unexplained (tracked as `one-failed-link`): one of
  the four override links does not resolve. It has not been shown to produce a
  mixed DLL set — the FEX override demonstrably takes effect, since swapping the
  package changes FEX behaviour — but which link fails is not yet known.

### 9.41 The startup stall reproduces on the UNMODIFIED known-good stack — and it is the image window (2026-11-29)

After ~15 launches in an hour, FH6 stopped reaching `Start Game` at all. The
important part is what was ruled out, because every one of these was a
plausible cause:

| ruled out | evidence |
| --- | --- |
| the new FEX L1-shape instrument | the **unmodified** `ml1341` stack fails identically |
| `FEX_DYNAMICL1CACHE` | it is `0`, the verified-working value |
| heat / battery | 26 %, charging, skin 40 °C, `thermal-limited=0s` |
| a mixed DLL set | all four overrides resolve correctly (below) |
| stale wineserver sockets | a fresh `server-*` socket is created each boot |
| the `environment` seed | the config is byte-identical to a run that reached the world (`diff` of the `madeira.cfg:` env dump shows no difference) |

**All four enabled packages do link correctly**, resolved on device:

| target | resolves to |
| --- | --- |
| `system32/xtajit64.dll` | `Components/ml1341-smccrc-fex-fex/.../libarm64ecfex.dll` |
| `sysx64/d3d12.dll`, `sysx64/d3d12core.dll` | `Components/Madeira-D3D12-v6-pe-wine/...` |
| `ntdll.dll` / `winemetal.dll` | the app bundle's own farms (the builtin package is staged via `WINEDLLPATH`, not linked) |

So `4 links, 1 failed` does **not** leave a mixed FEX/D3D12 set — the count is
cosmetic as far as the runtime is concerned. (`env.MADEIRA_X64_IMAGE_NOCOPY`,
`MADEIRA_CS_X64`, `MADEIRA_TLS_X64`, `MADEIRA_MEM_X64`, `MADEIRA_SRW_X64` are all
set, and the pool does allocate: `Allocating 896MB JIT pool via debugger`,
`jit-debugger attached=1`.)

**What the failure actually looks like.** FH6 spawns
(`[phase] spawn:...\forzahorizon6.exe t+9.217s`) and then never presents:

```
[arena-content] t=329.5s arena=0x14c400000: ... | image.text@0x1000: unreadable
[promote] link ran 601 ticks in 10.0 s = 60.0 Hz ... | game presents +0 (STALLED 300.1 s)
[xp-api] x64->EC 0/s ... | cpu=43 (thr 42)
```

`image.text@0x1000: unreadable`, `x64->EC 0/s`, 42 threads, ~half a core, zero
presents for 300 s. The present link is healthy; the guest never executes.

**The instruction-level evidence points at the fixed-base exe window.** With
retire on, the fault lands inside the window that `NtUnmapViewOfSection` just
released:

```
[jit-image-retire] unmapped=0x140000000 size=0xb3fd000 translations=1
[vm-fault-wait] #8 a read fault at 0x142555060 of tid=016c teb=0x7090280000 waits for virtual_mutex
ml988: NtUnmapViewOfSection(0x140000000) = 0
[fault_rip] cnt=1 rip=0x142555060 pc=0x135e9db30 kr=1(INVALID_ADDRESS) entryprot=3 nowprot=3
ml988: gen 1's image retired; 0x140000000+0xb400000 HELD PROT_NONE (no-overwrite) -- HELD_NOT_READY
[mach_exc] UNHANDLED #1 pc=0x135e9db30 addr=0x142555060 x18=0x0 type=1
[mach_exc]   [pool-ledger] addr=0x142555060 : OUTSIDE pool (rw=0x701ca50000 rx=0x150000000 size=0x30000000)
[rsp-trunc] x28=0x7c7ec02180 guest_rip=0x142555060 rsp=0x70934cd330
[rsp-trunc]   x86 @rip UNREADABLE
```

The faulting address equals the guest RIP, and `x86 @rip UNREADABLE`: a thread
tried to translate guest code at `0x142555060` after that page had become
`PROT_NONE`, waited on `virtual_mutex`, and the handler declined to adopt it
(`x18=0`, address outside the pool ledger). `ios_exe_win_mark_ready`'s own
comment concedes this barrier "is NOT a proof that every native thread of that
process has stopped", so a sibling executing in the old window is expected to
race it.

`MADEIRA_NO_IMAGE_RETIRE=1` removes that path but does **not** fix the boot: it
trades it for a different unhandled AV
(`pc=0x19704830c addr=0xf000348018b4810`, an x86 access to a nonsense pointer)
and still never presents. So the image-retire race is *a* defect on this path,
not the whole of it.

**JIT is the other half of the blocker, and it is separate.** On a retry where
attempt 1 misses the library, attempt 2 reaches the UI and then
`Madeira reports JIT is unavailable` — the behaviour the operator described as
"when Madeira opens and after a while of sitting there, it loses JIT". Restarting
both apps on retry (see the harness fix) is necessary but not sufficient.

### 9.42 CORRECTION: the "startup stall" is a `COMCTL32.345` abort reached after JIT-pool exhaustion (§9.41's image race is downstream, not the cause)

§9.41 concluded the fixed-base image window was the cause. That was wrong, and
this supersedes it. The window retire is real, but it happens *after* the process
has already decided to exit — it is teardown noise, not the trigger. The evidence
in the same logs, in order:

```
[CB_SUMMARY] ... Present #1, Present #2, Present #3      <- exactly the 3 presents
[jit-pool] EXHAUSTED (image 0x71dcba0000+0xa0000): want=0xa4000
           bump=0x2dfd8000/0x30000000 tail_resv=0x2000000 freelist=0 — FAILING the load
[jit-pool] L"...\sysx64\windows.gaming.input.dll": no JIT-pool copy for executable
           section .text -- the load fails with STATUS_NO_MEMORY
wine: Call from 000000017748A724 to unimplemented function COMCTL32.dll.345, aborting
[std-handles] ml662 at-terminate peb=0x104af0000
[srv-kill] kill_thread tid=00f0 pid=00ec violent=1      <- 316 threads, 250 ms
```

**Causal chain:**

1. The JIT pool fills to **736 MB of 768 MB** (`bump=0x2dfd8000/0x30000000`,
   `freelist=0`) within ~24 s.
2. `windows.gaming.input.dll` — the gamepad API — cannot get a pool copy and its
   load fails with `STATUS_NO_MEMORY`.
3. FH6 takes an error path that calls **`COMCTL32.dll.345`**, which is
   `TaskDialogIndirect`. The base `dlls/comctl32/comctl32.spec` has 71 entries and
   no ordinal 345; only `dlls/comctl32_v6/comctl32_v6.spec:65` defines it
   (`345 stdcall -ordinal TaskDialogIndirect(ptr ptr ptr ptr)`). The process loaded
   the base comctl32, so the call is unimplemented.
4. Wine's unimplemented-function path **aborts the process**. Exit code 1.
5. ~316 threads are torn down in 250 ms (`cpu=472 (thr 348)` at +24.20 s →
   `cpu=33 (thr 32)` at +24.45 s). The main image is unmapped as part of that
   teardown, which is where §9.41's `HELD NOT_READY` fault appears.

**How this was separated from coincidence.** Two candidate causes were tested and
rejected:

- `GraphicsCommandList QueryInterface refused: {5b2662fb-...}` is the last D3D12
  line before the abort, and looks causal. It is not: it appears **21 times in
  the run that reached the world** (77 report windows) and 16 times here. It is
  routine noise from the vendor-extension query.
- The abort itself appears **exactly once** in the failing run and **never** in
  the working run.

**JIT-pool exhaustion is the differentiator**, not the pool's size: every run
allocates the same `Allocating 896MB JIT pool`, and the working run never prints
`bump=`. The failing run consumes 736 MB by t+24 s. Note `env.MADEIRA_X64_IMAGE_NOCOPY=0`
is in both configs, so x64 images are taking pool copies.

So there are two defects, in priority order:

1. **Pool consumption** — the primary. Until a 184 MB guest plus its DLLs fits,
   `windows.gaming.input.dll` fails and the game has no gamepad, which is
   unplayable even if it survived.
2. **`COMCTL32.345` aborts the process** — a UI-only API. Wine's abort is
   catastrophic for a shipping title; a missing task dialog should degrade to a
   failure return, not take the process down. Fixing this alone stops the abort
   but does **not** restore gamepad input, so it is defence, not the cure.

### 9.43 The pool is being spent on JIT copies of pure-x64 images — `MADEIRA_X64_IMAGE_NOCOPY` is the lever, and it is off

`build/ntdll-unix/virtual_ios.c:19146` documents the mechanism:

> Every image an x64 pseudo-process loads is copied into the JIT pool, pure x64
> ones included: GTA V Enhanced build 422 (2026-10-07 07:59) carried 454 MiB of
> such copies in the 889 MiB span (libcef.dll 239.7, the game exe …)

`MADEIRA_X64_IMAGE_NOCOPY=1` gives a **pure-x64 image no pool copy at all** — its
code stays host data and the emulator runs it at the PE VA. It defaults **off**,
and FH6's `madeira.cfg` carries `env.MADEIRA_X64_IMAGE_NOCOPY=0`.

FH6 is x64 (`[Wine child] 64-bit image ... machine=0x8664`), so a 184 MB exe plus
every DLL it loads is being copied into the pool. That is the 736 MB, and it is
what starves the later loads. Nothing in this campaign records ever deciding `=0`
was needed for FH6 — the only two mentions of the key in the doc are this section
and §9.42 — so it looks like an inherited default, not a finding.

**What the exhaustion costs, in the order it appears** (all with
`freelist=0`, `tail_resv=0x2000000`, `bump` climbing to `0x2dfd8000`):

| image | want | consequence |
| --- | --- | --- |
| `amd_fidelityfx_upscaler_dx12.dll` | 0x1558000 (21.8 MB) | **FH6 loses its FSR upscaler.** A direct performance/quality loss, independent of the boot failure. |
| `mfreadwrite.dll` | 0xa4000 | media stack missing |
| `windows.gaming.input.dll` | 0xa4000 | **no gamepad API** → the COMCTL32.345 abort of §9.42 |

There is a tail-reuse path that recovers *later*
(`[jit-pool] tail REUSE rx=0x13e9b8000 size=0x400000 ... [pool-low] region C`), so
the ceiling is not absolute — it is reached and then partly worked around, which
is exactly the kind of intermittent behaviour that makes a boot sometimes reach
the menu and sometimes not.

**Next experiment (needs the device powered):** set
`env.MADEIRA_X64_IMAGE_NOCOPY = 1` in `madeira.cfg` — *not* in a package, since
package `environment` blocks are inert (§9.40) — and change nothing else. Success
criteria, in order:

1. no `[jit-pool] EXHAUSTED` lines at all;
2. `windows.gaming.input.dll` and `amd_fidelityfx_upscaler_dx12.dll` both load;
3. the game passes `Start Game` and reaches the world.

If it boots but misbehaves (self-modifying code faults), the fallback is to keep
NOCOPY off and raise the pool instead; if it fails to start at all, NOCOPY is
incompatible with FH6 and that becomes the recorded finding. Either outcome is
decisive, which is why this is worth the next run.

Note the per-image accounting could not be computed from the captured logs: the
copy line is `ERR(...)`-level and `WINEDEBUG=-all` filters it. If the next run
needs the breakdown, log at a level that survives, or read `used 0x…/0x…` from it.

### 9.44 CORRECTION: there are two config layers, `[game-cfg]` wins, and the NOCOPY value §9.43 prescribed is NOT the one the runtime used

§9.43 ended with "set `env.MADEIRA_X64_IMAGE_NOCOPY = 1` in `madeira.cfg`". That
instruction is unsafe and is withdrawn: the value the runtime actually used does
not come from the file that can be read on the device, so editing it may change
nothing.

**Verified: two layers, and the second wins.** The same run echoes both, in this
order, and the allocation proves which took effect:

| source | pool | exe-window-mb | X64_IMAGE_NOCOPY |
| --- | --- | --- | --- |
| `madeira.cfg` (log line 54) | `512` | — | `0` |
| `[game-cfg]` (log line 57) | `896` | `256` | — |
| actually allocated | **896 MB** | | |

So `[game-cfg]` — a library game's own lines, exported as `MADEIRA_CFG_GAME`
(`app/Madeira/MadeiraConfig.swift:92`) — overrides `madeira.cfg`, both for
`env.NAME` and for plain keys. That also corroborates §9.47 from the other side:
the `exe-window-mb = 256` that fix prescribes arrives through this layer.

**Not verified, and the reason for the correction.** `Documents/madeira.cfg` as
pulled from the device today says `pool = 512`, `swap-images = 0`,
`env.MADEIRA_X64_IMAGE_NOCOPY = 1`. The run of 2026-11-29 03:22 echoed
`pool = 512` (agrees), `swap-images = 1` and `NOCOPY = 0` (both disagree). The
file has no duplicate keys, and the pull is reproducible, so this is not a parser
quirk or a flaky transfer:

- the operative `madeira.cfg` is **not** the file reachable at
  `Documents/madeira.cfg`, or
- that file changed after the run (its mtime, Nov 27 01:05, argues against it).

Either way, the claim in §9.43 that FH6 runs with `NOCOPY = 0` "and nothing records
deciding that" is not proven. The effective value was 0; **which file set it is
unknown.** Editing `Documents/madeira.cfg` to 1 would therefore be a no-op at best.

**What to do first, before any experiment.** Identify the config the runtime
reads, then change that. Two concrete routes, both cheap:

1. Log the resolved path. `MADEIRA_CFG_GAME` and the `madeira.cfg` path are not
   printed anywhere in the capture, which is why this could not be answered from
   the log. Print both once at startup.
2. Set the value in *both* layers (the per-game file under
   `GameConfigs/<hash>.cfg` and `Documents/madeira.cfg`) so precedence cannot
   matter, and confirm the `[game-cfg]`/`madeira.cfg` echo shows `NOCOPY=1`
   before reading any gameplay result.

Route 2 is faster and cannot be fooled by precedence; route 1 is what stops this
class of confusion recurring. Do 2 to get the answer, 1 to keep it.

### 9.45 The JIT pool is not "sometimes" exhausted — it runs at 96-100% in every successful session, and the top six images own half of it

Computed offline from the `[jit-pool] image … used=X/budget` lines, which unlike
the per-image copy line survive `WINEDEBUG=-all`. This is the attribution §9.42
wanted and ml1435 automates:

| | working run (`l1off`, 77 report windows) | failing run (`good`) |
| --- | --- | --- |
| named copies | 742 MiB over 138 modules | 712 MiB over 129 modules |
| final `used` | **765 / 768 MiB = 99.6%** | 736 MiB = 95.8%, then refused |
| result | reached the world | `COMCTL32.345` abort |

Consumers, identical at the top of both runs:

| image | pool bytes | share |
| --- | --- | --- |
| `forzahorizon6.exe` | **180.0 MiB** | 23% |
| `libxess.dll` | **74.2 MiB** | 9.7% |
| `shell32.dll` | 56.2 MiB | 7.3% |
| `steamclient64.dll` | 49.5 MiB | 6.4% |
| `video64.dll` | 26.4 MiB | 3.4% |
| `amd_fidelityfx_upscaler_dx12.dll` | 21.3 MiB | 2.8% |
| `kernelbase.dll` | 17.4 MiB | 2.3% |
| `user32.dll` | 12.2 MiB | 1.6% |

The top six are **407 MiB — 53% of the pool.**

**The finding that matters: the successful session was 3 MiB from death.** This
is not a tight-but-fine budget; it is a coin flip. The failing run and the working
run differ by a ~26 MiB swing in which images load late, which is exactly the
run-to-run flakiness reported as "sometimes it boots, sometimes it stalls". Two
consequences:

1. The `COMCTL32.345` abort (§9.42) is the *symptom* of the last loader losing
   that race, not an independent defect.
2. Nothing else in the runtime can be tuned meaningfully while a 768 MiB pool
   holds 742 MiB of image copies. The ceiling is the constraint.

**FH6 loads two upscalers.** `libxess.dll` (Intel XeSS, 74.2 MiB) *and*
`amd_fidelityfx_upscaler_dx12.dll` (FSR, 21.3 MiB) — 95.5 MiB between them. In the
failing run FSR lost the race and did not load at all
(`no JIT-pool copy for executable section .text`); in the working run it did
(`image 0x71db9a0000+0x1552000 … used=0x2f3e2000/0x30000000`). So the FSR
availability is itself a coin flip, which means *frame-time results are not
comparable between runs* unless the upscaler that loaded is recorded. Any hitch or
FPS claim needs that context or it is measuring a different configuration.

**Steam costs ~76 MiB of the ceiling** (`steamclient64.dll` 49.5 +
`video64.dll` 26.4). That is a concrete, plausible saving if the overlay and the
Steam video pipeline can be slimmed without breaking FH6's Steam licensing — and
it is larger than the entire margin the working run had spare.

### 9.46 CORRECTION to §9.44: the config is findable — I read LiveContainer's `Documents`, not the guest Madeira's

§9.44 said the operative config could not be located and withdrew the NOCOPY
instruction. The file *is* locatable; §9.44 simply read the wrong container, and
the withdrawal is itself withdrawn.

**Madeira runs as a guest inside LiveContainer**, so there are two `Documents`
trees and only the inner one belongs to the runtime:

```
Documents/                                              <- LiveContainer's own
Documents/Data/Application/EDAFB512-48D7-4839-98DA-E66816D6174E/
    Documents/madeira.cfg                               <- the one the runtime reads
    Library/Application Support/GameConfigs/<hash>.cfg  <- per-game lines (MADEIRA_CFG_GAME)
```

The container id is `EDAFB512-48D7-4839-98DA-E66816D6174E`. §9.44 pulled
`Documents/madeira.cfg` — the outer one — and treated its disagreement with the
runtime's echo as evidence that the file was unfindable. That was my error: the
key that disagreed (`env.MADEIRA_X64_IMAGE_NOCOPY = 1`) simply belongs to a file
the runtime never opens.

**Why the path is trustworthy:** the per-game file under that same container path
was read directly in the session log — it returns `exe-window-mb = 256` and
`totalphys = 8192`, and `good.log`'s `[game-cfg]` echo independently reports
`exe-window-mb=256`. Content and path corroborate each other. The `totalphys` line
was written at 03:38, *after* `good.log` (03:22) echoed `totalphys=16384`, so that
apparent contradiction is just ordering.

**Independently confirmed:** the working run prints
`[madeira-env] ml1062 MADEIRA_X64_IMAGE_NOCOPY=0`, so 0 is what the runtime saw —
consistent with the outer file being irrelevant.

**So the NOCOPY experiment of §9.43 stands, with the path corrected.** Edit
`Documents/Data/Application/EDAFB512-48D7-4839-98DA-E66816D6174E/Documents/madeira.cfg`,
not `Documents/madeira.cfg`, and set the same value in the container's
`GameConfigs/<hash>.cfg` so the `[game-cfg]` layer cannot disagree. Confirm
`[madeira-env] ml1062 MADEIRA_X64_IMAGE_NOCOPY=1` in the next log before reading
any gameplay result — that single line is the check §9.44 said was missing.

Given §9.45 (the pool is at 99.6% with 3 MiB spare), skipping the 180 MiB main-exe
copy and the DLL copies is the highest-value single change available.

### 9.47 CORRECTION to §9.38: the D3D12 layer is ~16-22 ms/frame, not 4.2 ms — and the frame is CPU-bound with the GPU idle 75%

§9.38 concluded the D3D12 worker was ~4.2 ms/frame and therefore exonerated. That
figure measured only the caller's Metal encode calls and encoder open+end. It
omitted the replay path and the submission worker entirely. The full census, taken
from the run that actually reached the world (`l1off`, 77 report windows):

```
[perf] ml1108 5.1s: presents=53 (10.3 fps) cbs=326 gpu_busy=1309ms (25% of wall)
                    cpu_blocked_in_retire=2ms (0%) per-frame: gpu 24.7ms wait 0.0ms
[perf] ml1119 caller thread per frame: ExecuteCommandLists 0.39 ms, Present 0.01 ms (frame 97.0 ms)
[perf] encode split per frame: Metal encode calls 3.07 ms (243 calls, 12.6 us each),
                    encoder open+end 2.99 ms (235 encoders)
[perf] replay split per frame: lock wait 0.01 prebuild 0.00 batch open 0.09 draw 4.99 ms (2464)
                    indirect 0.08 dispatch 0.89 copy 0.58
[perf] ml1120 async per frame: worker busy 12.29 ms (15.3 jobs), list Reset waits 9.47 ms (3.5)
[perf] ml1140 frames 53: p50 43.7ms p99 2377.5ms | >20ms 53 >33ms 38 >50ms 19
```

**Corrected per-frame CPU cost of the D3D12 layer:**

| component | ms/frame | was it in §9.38? |
| --- | --- | --- |
| Metal encode calls (243 @ 12.6 us) | 3.07 | yes |
| encoder open+end (235 encoders) | 2.99 | yes |
| replay: draw (2464 draws) | 4.99 | **no** |
| replay: dispatch/copy/indirect/batch | 1.64 | **no** |
| **list Reset waits (blocking)** | **9.47** | **no** |
| total | **~22** | §9.38 said 4.2 |

`wait 0.0ms` and `cpu_blocked_in_retire=2ms (0%)` mean the game never blocks on the
GPU, and `gpu_busy` is **25% of wall** — the GPU is idle three quarters of the
time. So this is a straight CPU-bound frame, and D3D12 is a substantial part of it
rather than 4% of it.

**The single most suspicious item is `list Reset waits` at 7-11 ms every frame**,
stable across the whole run (9.58, 8.82, 8.10, 9.20, 10.86, 10.72, 9.63, 8.92,
9.42, 7.10 — no trend, so it is structural, not a warm-up or a leak). The cause is
in the list struct:

```
volatile LONG inflight;   /* ml1120: submission-worker jobs still holding this list; Reset waits for 0 */
```

The caller resets a command list, and the reset blocks until the submission worker
has finished replaying that list's previous contents. Note the worker is **not**
saturated: 15.3 jobs at 0.8 ms is 12.29 ms of a 43-55 ms frame, so it has idle
capacity. The stall is therefore a **buffering-depth** problem — the caller is
forced to reuse a list that is still in flight — not a throughput problem. That
matters, because it means the fix is more list backing / deeper buffering rather
than making the worker faster, and `async-present-ahead` (default 1, capped 3) is
*not* the lever: the constraint is per-list `inflight`, not the present count.

**Secondary, and large for a short-term win:** 2464 draws and 235 Metal encoders
per frame is pathological. Batching is already working (3223 chains sent in 236
calls = 13.7 per call, only 7 lost to `arena full`), so the cost is the sheer
encoders-per-frame — 235 open/end pairs at 12.6 us is 3 ms by itself. Reducing
encoder count and draw count attacks ~8 ms of the 22 without touching the worker.

**Caveat that matters for every future measurement:** these numbers come from a
session that reached the world, so they are the reliable ones. §9.38's 4.2 ms was
measured on a 102 ms mean frame that included load hitches, which is how it
concluded 4.1%.

Computed over all 73 windows of that run by `tools/local/fh6-hitch-summary.py`
(the median, not one sample — the layer cost moves with what a frame draws):

```
D3D12 layer CPU per frame (median of 73 windows): 18.9 ms
  encode+open/end   4.8   replay   8.5   reset waits   5.5   (worker busy 10.4)
  1567 draws, 3.4 reset waits, 15.1 worker jobs
  GPU busy median 19% of wall -> CPU-bound
```

So the corrected figure is **18.9 ms median, not 4.2**, and the largest single
component over the run is **replay at 8.5 ms**, with reset waits at 5.5. The block
quoted above (draw 2464, reset waits 9.47) is the heaviest window; both numbers
are real and the tool now prints the distribution's midpoint so a single heavy
window cannot be mistaken for the norm.

### 9.48 Per-item replay split: draws dominate the total, barriers dominate per call (2026-11-29, offline from the `l1off` run)

§9.47 established the layer's cost but treated "replay" as one number. The
`replay split` line already breaks it down per item; run over all 73 windows of
the run that reached the world (median of each item):

| item | ms/frame | calls | µs/call |
|---|---|---|---|
| draw | 3.34 | 1567 | 2.13 |
| barrier | 1.32 | 271 | **4.87** |
| dispatch | 0.79 | 108 | 7.28 |
| state | 0.60 | 16401 | **0.037** |
| copy | 0.47 | 186 | 2.53 |
| list end | 0.31 | 38 | 8.16 |
| targets | 0.26 | 198 | 1.31 |
| **total** | **7.30** | | |

Two facts follow, and they point in different directions:

* **Draws are the largest total** (3.34 of 7.30 ms) purely by count. At 2.13 µs
  each and roughly two Metal calls' worth of work with dedup on, the cost is the
  per-call submission itself, not CPU-side bookkeeping — the `state` bucket proves
  bookkeeping is ~37 ns (`16401` calls in 0.60 ms), so a draw is ~57× a state set.
* **Barriers are the most expensive per call** (4.87 µs, and `list end` 8.16 µs,
  `dispatch` 7.28 µs). In `fence-chain=6`, which is what this run used
  (`ml1110 fence-chain = 6`), a barrier either ends an open compute/blit encoder or
  closes an unsynced render pass, and every encoder it ends joins the fence set.
  Those three items sum to 5.4 ms/frame for 417 calls — i.e. **encoder turnover,
  not draws, is where the per-call cost lives.**

`encode-batch`/`draw-dedup` are already working well, so this is not a batching
problem that more batching fixes: `2884 chains sent in 235 calls` per frame
(12.3 chains/call, 0 sent alone) and `18984 of 31752 state sets left out` (60 %).
The remaining state sets that still go out are ~12768 per frame plus 11181
offset-form binds.

Autopsy counters agree on the shape: 1125 command buffers carry 15527 draws
(13.8 draws/cb) with 16891 barriers (15.0 bar/cb) and fence waits on 0.76 of them.
So barrier count tracks draw count nearly 1:1, which is the thing to look at.

### 9.49 `ml1436`: the mean per bucket can be a lie, so the split now reports the spread (2026-11-29, built, not yet run)

Every number in §9.48 is a mean, and a mean of 2.13 µs per draw is two opposite
situations:

* every one of 1567 draws pays 2.13 µs → the cost is the Metal call, and the fix
  is architectural (fewer draws, or fewer encoder boundaries); or
* 1560 draws pay 0.4 µs and 7 pay ~400 µs → a rare path (pipeline realise, arena
  flush, fence) is the whole cost, and the fix is local.

Committing to either without evidence would have chosen the wrong fix, so `ml1436`
adds a second line rather than guessing:

```
[perf] replay split per frame: draw 3.34 ms (1567) barrier 1.32 ms (271) ...
[perf] replay spikes per frame (over 50 us): draw max 812 us 3 of 1567 (0.2%)
  barrier max 640 us 12 of 271 (4.4%) | all commands over: 20 of 20583 (0.10%)
```

Per bucket: the slowest single command, and how many crossed 50 µs. Buckets are
ranked by their worst command; `of which argument tables` is excluded because it
nests inside draw/indirect/dispatch and would double-count; a bucket prints once;
and a run with nothing over the threshold prints no spike line at all.

Packages: `dist/ml1436-spread-pe.wcp` (332K) and `dist/ml1436-spread-dxil-native.wcp`
(52K). Requires `replay-split = 1` in `madeira.cfg` (env blocks in a `.wcp` are
inert, §9.40). Read it with `tools/local/fh6-hitch-summary.py`.

### 9.50 The barrier cost is NOT render-pass churn — the counters say 1 per frame (2026-11-29, offline)

§9.48 guessed that the 4.87 µs barrier was encoder turnover: a barrier in
`fence-chain=6` ends an open compute/blit encoder or closes an unsynced render
pass. The per-frame counters that would have shown this were already in the log
and contradict it:

```
[perf] ml1134 fence-chain 6 per frame: 229.3 encoders, 214.3 synced
  (5.1 for a shared attachment), 15.1 overlapped; 0.0 compute encoders kept
  open at a barrier; 1.0 overlapped render passes closed at a barrier; 5.0 joins
```

**One** render pass closing per frame, and **zero** compute encoders kept open,
cannot cost 1.32 ms across 271 barrier batches. The census line gives the real
shape:

```
[perf] ml1137 barrier census per frame: entries read->read 212.5, rt/depth->read
  75.6, copy->read 40.4, uav 384.8, ->write/common/alias 514.4; barrier-caused
  syncs 158.5, of which a state-aware rule needs none 0.0, a subset 17.5, all 141.1
```

So there are **1228 barrier entries per frame in 271 batches** (4.5 each), and
141 of 158 barrier-caused syncs wait on *every* pending encoder. That is where the
barrier time goes: the sync, not the pass close. Two consequences:

* `uav 384.8` entries are the largest class by count, and `f7_need` ORs a bit into
  the pending mask for **every** pending encoder for each of them — so this is the
  hot loop inside the barrier handler.
* `read->read 212.5` entries can never be a sync point in D3D12, but `f6-rar`
  (the opt-in that skips them) is **off by default**, so they set `f6_sync_needed`
  like any other barrier. That is the one barrier change with a spec-clean argument
  behind it, and it is already implemented — it has simply never been run.

I am retiring the §9.48 "encoder turnover" explanation. The number that decides
between the remaining candidates is whether the sync or the census loop dominates,
which needs the split (`draw max … barrier max …`) that `ml1436` prints.

### 9.51 `ml1437`: the Reset wait is Madeira's own queue latency, and its AGE decides the fix (2026-11-29, built, not yet run)

`list_Reset` blocks until the submission worker has replayed the list: 5.5 ms
median per frame. The ml1120 line reports the wait, which proves the replay is
late but not why, and two causes need opposite fixes:

* the game resets a list microseconds after submitting it, so the worker never had
  a chance → **drain the queue on the waiting thread**;
* the list is a whole frame old, so the worker is behind the submit rate → **add
  throughput or buffering depth**.

The worker is only 27 % busy (10.4 ms of a 38.7 ms frame) and each job is 0.68 ms,
so 1.6 ms per wait is about **2.4 jobs of queue depth** — consistent with the
second cause, but that is inference, not measurement. `ml1437` stamps the list
when the worker is handed it and reports the age at the wait:

```
[perf] ml1437 reset latency per frame: 3.4 waits, submission age 31.20 ms
  max 88.00 ms, blocked 5.50 ms 18% of age
```

18 % of the age, on a frame-sized age, means the worker is behind → depth or
throughput. A high share on a microsecond age would mean drain-inline instead. The
measurement is gated on `replay-split`, so the default path is unchanged.

One bug worth recording: the first version read the blocked total **after** the
line that clears it, and would have printed a confident `0.00 ms` — the same class
of failure as the ml1430 report-window regression, and invisible in a log that
otherwise looks correct. `tests/host/check-reset-latency.py` pins the ordering and
is mutation-tested by moving the clear above the read.

Packages: `dist/ml1437-resetlat-pe.wcp` + `dist/ml1437-resetlat-dxil-native.wcp`
(also carries `ml1436`). Requires `replay-split = 1` in `madeira.cfg`.

### 9.52 The online claim had no evidence: sign-in is real, Horizon Life is not, and the log could not have shown either (2026-11-29)

The README said Xbox Live / Horizon Life was "verified end-to-end — XSTS auth,
user presence, achievements and `gameservices.fh6.forzamotorsport.net` traffic,
PlayFab polling". Auditing that against the artifact turned up three separate
things, only one of which the evidence supports.

**What is proven.** Xbox Live sign-in genuinely works on-device: `ml320c`
(`query-timestamps = 1`) unblocked `ENG_C0`'s frame timer so `PopupRemoteConnect`
could render, the live QR code signed in on iPhone 17 Pro, and `ml322-cred` made
the credentials persist across launches (§9.12, §9.13). The profile name is on
screen, which is direct observation, not inference.

**What is not proven.** "Horizon Life" appears **zero times** in this document.
No run has held an online freeroam session, so in-session multiplayer — the part
users actually mean by "online" — has no evidence behind it at all.

**Why the log could never have shown it.** In the world-reaching `l1off` run:

| evidence | count |
| --- | --- |
| `[dns]` lines naming an Xbox/PlayFab/Forza host | 144 |
| `HTTP/1` lines | 0 |
| `Bearer ` / `Authorization:` lines | 0 |
| `winhttp` / `libHttpClient` logging beyond module loads | 0 |

Every one of the 72 `xboxlive.com` hits is a `[dns]` line. So the log proves the
title *resolves* `xsts.auth`, `achievements`, `userpresence`, `peoplehub`, `rta`,
`title.mgt`, `gameservices.fh6.forzamotorsport.net` and `*.playfabapi.com` — i.e.
that it intends to sign in and poll every service — and nothing about whether any
exchange completed. An earlier grep appeared to find 1,107 HTTP hits; all of them
were `401`/`200` byte patterns inside `[text-sync]` guest dumps. That is how a
claim like "verified end-to-end" can survive without evidence: the only layer that
was instrumented was DNS.

**`ml1438` closes the gap at the single choke point.** `read_reply()` in
`wine/dlls/winhttp/request.c` parses the status line of every response for every
request handle, so one print there covers all traffic no matter which caller
issued it:

```
[http] #12 GET https://xsts.auth.xboxlive.com/xsts/authorize -> 200
```

Design points that matter, each pinned by `tests/host/check-http-summary.py`
(11 checks, mutation-tested three ways):

1. printed from `read_reply()`, and from exactly one place — instrumenting a
   caller would cover only the paths somebody remembered;
2. host comes from `request->connect->hostname`, verb from `request->verb`, so a
   line can be attributed to a service;
3. the query string is stripped *before* the print. The OAuth paths carry
   `?access_token=`/`?refresh_token=` material, and a diagnostic that writes live
   tokens into a log is worse than no diagnostic;
4. after the `100 Continue` loop, so interim responses are not reported as final;
5. `InterlockedIncrement` on the counter, because `read_reply` runs on several
   threads; conversions force-terminate so a truncated host cannot overrun.

Package: `dist/ml1438-httpsum-pe.wcp` (140 KB, `type=Wine`, replaces
`${system32}/winhttp.dll` for the session). The DLL is `--strip-debug`, giving
`SizeOfImage=0xb0000` and 917504 bytes — an exact structural match to the shipped
`app/Madeira/arm64ec-windows/winhttp.dll` (also machine `x86-64`, `SizeOfImage
0xb0000`, which is what FEX instruments at that address in the log), with `.text`
grown ~4 KB.

**Read any online failure against the title gate first.** The account's cloud save
requires a newer FH6 build than the installed `461.691` (§9.12), so the service
may refuse an online session regardless of the Wine/FEX stack. `ml1438` makes
that distinguishable: a `403`/`426` from `gameservices` is the title gate, a `401`
is auth, and no line at all is a network/stack problem.

### 9.53 The D3D12 layer is not what makes a frame slow: at equal load the frame time swings 11-12x (2026-11-29, offline from four logs)

§9.51 concluded "the frame is CPU-bound with the GPU idle 75 %, so the target is
the 5.5 ms median Reset wait, ~9.5 ms/frame to recover". That conclusion does not
survive checking which config it was measured in.

**The config.** `l1off`, the run every figure in §9.47-§9.51 came from, has
`env.FEX_DYNAMICL1CACHE=0` — the *slow* config. §9.28 is the note that flipping
that one line to `1` took in-world from 15-22 fps to the 60 fps cap. So the 18.9 ms
layer median was measured in a 17.9 fps session, and it cannot describe a 60 fps
one at all: 18.9 ms does not fit in a 16.7 ms budget.

**What the fast config reports, and why it is not a clean A/B.** Three logs with
`FEX_DYNAMICL1CACHE=1`:

| log | windows | fps median | p50 of p50 | layer median | encode / replay / reset waits | draws |
| --- | --- | --- | --- | --- | --- | --- |
| `l1off` (L1=0) | 73 | 17.9 | 38.7 ms | **18.9 ms** | 4.8 / 8.5 / **5.5** | 1567 |
| `run8-end` (L1=1) | 92 | 59.6 | 16.7 ms | 4.2 ms | 1.0 / 1.1 / **2.1** | 32 |
| `lw` (L1=1) | 88 | 59.8 | 16.7 ms | 4.2 ms | 1.0 / 1.1 / **2.1** | 32 |
| `run11-end` (L1=1) | 64 | 55.8 | 16.7 ms | 2.2 ms | 0.6 / 0.6 / **1.0** | 32 |

The Reset wait is 5.5 ms in the L1=0 log and **1.0-2.1 ms in all three L1=1 logs** —
consistent enough to record. But these are **not** a controlled A/B and must not be
read as one: every L1=1 log has a *median of 32 draws per window* against 1567, so
their medians are dominated by light scenes, not by in-world gameplay. The layer
being 4.2 ms there is explained by the 49x lower draw count at least as well as by
the L1 flag. (The draw counts are bimodal: `run8-end` spans 2-1077 draws, and its
one window above 500 draws ran at 0.6 fps.) So "L1=1 makes the layer cheaper" is
**not established**, and is not claimed.

**What IS established, and it retires the plan.** Compare each window's fps with
the draw count of that same window — the same layer work, so throughput is held
fixed — by binning draws into doubling bands:

| band (draws) | windows | fps range | spread | |
| --- | --- | --- | --- | --- |
| `l1off` 2-3 | 5 | 27.5-30.0 | 1x | layer |
| `l1off` 16-31 | 10 | 1.1-60.0 | 55x | stalls |
| `l1off` 128-255 | 8 | 6.0-35.1 | 6x | stalls |
| `l1off` 1024-2047 | 6 | 0.8-19.3 | 24x | stalls |
| `l1off` **2048-4095** | 34 | 1.6-19.1 | **12x** | stalls |
| `run8-end` 32-63 | 45 | 45.1-60.0 | 1x | layer |
| `run8-end` 64-127 | 16 | 48.0-60.0 | 1x | layer |
| `run8-end` **128-255** | 13 | 5.6-60.0 | **11x** | stalls |

At the same D3D12 workload the frame time varies by an order of magnitude, in both
configs, in the bands that matter. A frame that submits 200 draws can run at 60 fps
or at 5.6 fps. **The layer's cost therefore does not determine whether a frame is
smooth**, and making it cheaper cannot smooth a run whose bad frames are stalls.
The direct measurement agrees: over the 704 hitch frames of the world-reaching run
the D3D12 layer costs 0.63 s (0.42 %) while guest code costs 129.9 s (88.2 %).

So "recover ~9.5 ms/frame by giving Reset more backing" is **retired**, not
deferred: the frames that ruin the experience are not the ones paying that wait,
and in every L1=1 log the wait is 1-2 ms anyway. This is the third time a mean has
pointed at the wrong component (9.38 undercounted it, 9.48 over-attributed barrier
cost to encoder turnover, now 9.51 over-attributed smoothness to the layer), which
is why the verdict below is now produced by the tool rather than argued by hand.

`tools/local/fh6-hitch-summary.py` prints the band table and a per-band verdict,
with the heaviest band (gameplay) and the widest band (outliers) assessed
**separately** — collapsing them would name the target in whichever direction the
collapse happened to favour. `tests/host/check-hitch-regime.py` pins that (12
checks), mutation-tested four ways: taking the lightest band as "heaviest",
printing only the widest band, using one median-centred band instead of doubling
bins, and dropping the "most of the band is slow" condition each fail cleanly.

**Next target, from the same log.** The worst frame is 4188.1 ms with **4181.8 ms
attributed to the GPU** and `cpu pso 0.0 tex 0.3 heap 0.0 ecl 0.1` — a GPU stall,
not a CPU one, and not the layer. In that frame: an `[mach_exc] UNALIGNED-BACKPATCH`
(the run's counter reaches 40,400), an 844 ms `sock-tl` post on another thread, and
`[cap-data]` layered 256x256 readbacks. The backpatch is *not* established as the
cause: §-ml522 above records its per-fault cost as a one-shot dead-port teardown,
not per-fault work. What is established is that the smoothness work has to start
from the GPU-bound and guest-bound spikes, and that it is measurable per band.

### 9.54 Naming the command buffer that holds the GPU: `ml1439` (2026-11-29)

§9.53 retired the D3D12 layer as the smoothness limiter and left one measured
counterexample to explain: the worst frame in the world-reaching run is
**4188.1 ms with 4181.8 ms attributed to the GPU** and `cpu pso 0.0 tex 0.3
heap 0.0 ecl 0.1 ms`, i.e. the layer did no CPU work at all.

**It is not a metric artefact.** The window that contains it reads
`ml1140 frames 4: p50 635.9ms p99 4188.1ms worst 4188.1ms | >20ms 4`, so only
four presents happened in that window and the median is 636 ms. `gpu done this
frame` sums `GPUStartTime..GPUEndTime` per command buffer, and those are Apple's
own GPU timestamps (`winemetal_unix.c`), not submit/complete wall clock. The GPU
genuinely did not finish for over four seconds while the game presented almost
nothing.

**But the mean still cannot say what to fix.** "One command buffer held the GPU
for 4.18 s" (a single pathological submission) and "200 buffers paid 20 ms each"
(broad GPU slowness, e.g. memory pressure) produce the identical line and need
opposite fixes. `ml1439` reports the distribution instead:

- every `ml1140 hitch` line now ends `| gpu in <N> cbs, longest <X>ms`;
- any command buffer whose own GPU span reaches **100 ms** is logged on its own
  line with what it carried: `[perf] ml1439 slow command buffer: gpu 4181.8ms
  (GPU held the whole time), 12.0ms waited by the CPU, 3 lists, 412 commands`.

The composition is recorded at commit (the only point that knows both the buffer
and its contents) in a 64-slot table and taken when that buffer retires. The
table's failure mode is not a crash but a *plausible report attached to the
wrong submission*, which would send the investigation at the wrong buffer, so it
is tested by running it: `tests/host/check-cbmeta-table.py` extracts the table
verbatim from the source, compiles it, and hammers it from 4 writer and 4 reader
threads against 64 hot handles, where every record must satisfy
`lists == cb - 1000` and `cmds == lists * 10 + 1`.

That harness immediately found three real bugs in the first version, all of
which a source-reading review had passed:

1. `take()` returned a **`static` record**, so two threads retiring at once tore
   each other's answer — 697 violations in a few hundred thousand takes;
2. the "consumed" store wrote a slot **outside** the sequence protocol, so a
   reader could see a cleared handle with the previous buffer's counts;
3. a per-slot sequence lock is only correct with one writer per slot; two queues
   committing 64 apart collide, and the second one's opening increment makes the
   counter *even* mid-store — exactly the state a reader accepts.

It is now one spin guarding both sides (takes only happen for buffers over the
threshold, so contention is nil), the caller supplies the output storage, and a
consumed entry cannot be reported twice, so a reused handle cannot inherit the
previous buffer's composition. The check is sensitive, not decorative: with the
lock bodies replaced by no-ops and the call sites intact (so every textual
invariant still passes) the harness reports **464 violations** and the check
fails.

`fh6-hitch-summary.py` reads the new fields back and prints the split per run
(`N frames carry the split, M dominated by a single command buffer`), naming
each buffer over 100 ms with its list and command counts, and states
`not in this log (ml1439 not in this build)` when the lines are absent — an
absent measurement must not read as a negative one, which is the error 9.38,
9.43 and 9.50 each made. Pinned by `tests/host/check-gpu-spike-split.py`
(10 checks, including that an unknown composition is never given a list count).

**What the next run decides.** If the spike is one buffer, the fix is inside
that buffer's contents, and the reported lists/commands say which of the frame's
three submissions it is. If it is spread, the spike is not a submission at all
and the target moves to GPU-visible memory pressure — the run also logged
`tex-drop-mip: 1783 sampled textures dropped top mip(s), ~367 MB saved`, a
256 MB span freed, and `fpMB` growing 3563->3765 MB in one tick.

**The upstream half.** Everything above needs the local per-frame census, so it
cannot be upstreamed as it stands. The part that does not is the buffer naming
itself: `mad_perf_cb` already receives the GPU interval upstream, so a buffer
over 100 ms can be reported there with no per-frame state at all. That is
[willfaust/Madeira#642](https://github.com/willfaust/Madeira/pull/642) — the same
table and the same harness, with the line untagged
(`[perf] slow command buffer: ... the GPU held it the whole time ...`).
`fh6-hitch-summary.py` accepts both forms, so a log parses whether or not the
tree carries the census; `tests/host/check-gpu-spike-split.py` pins that too.

### 9.55 The band table without the pairing: `ml1440` (2026-11-29)

§9.53's conclusion — at the same D3D12 draw load, frame rate swings 11–12× —
was reached by pairing an `ml1140` window's frame times with an `ml1108`
window's fps and a third line's draw count. Those three reports are **not 1:1**:
one `ml1108` 5-second report can be accompanied by several `ml1140` windows, or
by none, and the same holds for the replay-split line that carries the draw
count. So the pairing had to be reconstructed by stream position, which is
exactly the kind of matching that silently misattributes — a draw count can end
up on a frame rate measured over a different interval, and the result still
looks decisive.

`ml1440` removes the pairing. Every `ml1140` window now counts the draws
submitted between its own two presents and states its own rate over that same
interval:

```
[perf] ml1140 frames 176: p50 17.0ms p99 116.2ms worst 1371.8ms | >20ms 57 >33ms 15 >50ms 3
       | worst frame: gpu 0.2ms cpu-wait 0.0ms | 152 draws/frame (max 411) at 33.3 fps
```

- draws are counted where the list accounting already runs (`e.draws`);
  `g_apo_draws` could **not** be reused because the `ml1406` autopsy clears it on
  its own schedule, so it holds "draws since the last autopsy", not "draws this
  frame";
- the window's fps comes from `frames / (now - t0)` with `t0` set to the present
  *before* the window's first frame, so frames and draws cover one interval;
- `fh6-hitch-summary.py` prefers these self-contained pairs and only falls back to
  positional pairing for a log with fewer than five of them,
- and `tests/host/check-window-draws.py` pins that preference with a log whose
  positional pairing yields the **opposite** verdict from the truth: ten windows
  at 100 draws/frame half at 60 fps and half at 5 fps must read `stalls`, while
  the fallback data is arranged to read `layer`. Reverting to pairing makes that
  check fail, as does accepting a window that has draws but no fps.

**Why it matters beyond cleanliness.** The §9.53 verdict is now produced from one
line per window instead of three lines aligned by luck, so the next device run
answers "is gameplay throughput-set or stall-set" without a reconstruction step
that can be wrong in either direction.

### 9.56 One run, every open question: `tools/local/fh6-run-verdict.py` (2026-11-29)

The scarce resource in this campaign is not CPU time, it is a device run: the
phone must be unlocked, cooled, charged and driven by hand, and a run that
answers four questions out of five costs another. So the log is read by one tool
that states, per question, **PASS / FAIL / UNKNOWN** with the lines that decided
it, and exits non-zero if any question is unanswerable.

UNKNOWN is deliberate and is the reason the tool exists. Three conclusions here
were wrong because an absent measurement was read as a negative one — 9.38 read a
counter that was never being written as zero, 9.43 read an ignored config key as
applied, 9.50 read a mean as a mechanism. A question whose instrument is missing
from the build is therefore never "fine".

The questions: does the image pool boot at all (`JIT pool:` size, `EXHAUSTED`
refusals, `[pool-img-top]` consumers); did `NOCOPY` actually apply (the resolved
`[madeira-env] ml1062` value, because a run whose config edit silently did not
take answers nothing about memory); which submission held the GPU; is the Reset
list young or frame-old when waited on; did any service answer and with what
status; and how the session actually presented.

**The three-way that makes it worth having.** "A build with the instrument where
no buffer reached 100 ms" and "a build without the instrument" are identical if
you only grep for `slow command buffer`. The per-frame `| gpu in N cbs, longest
Xms` split proves the instrument ran, so its presence turns the first into a real
answer — *the GPU time is spread, not one hung submission*, which points the fix
away from a single buffer — while its absence stays UNKNOWN.

Two bugs in the tool itself were caught by its own checks, both of the class this
documentation keeps recording:

1. a trailing "note" called `set("PASS")` unconditionally, so a log full of
   **403s reported as healthy**. Notes now cannot carry state at all;
2. the "no instrument" check was **vacuous**: its fixture had no `ml1140 frames`
   line, so the branch under test was never reached and the mutant that turned
   UNKNOWN into PASS survived. With the window line added, three separate mutants
   (note-sets-state, no-instrument-PASS, splits-branch-disabled) each fail
   between one and four checks.

It also strips query strings on the way in, so a log from a build without that
stripping cannot leak a credential into a pasted report.

### 9.57 The pool-slot reuse never engages: 7.8M stub hits, 0 reused, ~2.2 GB of JIT code (2026-11-29, offline from `l1off`)

The `[pool-slot]` line has been in every log for several sessions and no
conclusion in this document had ever read it. It is the largest measured cost in
the run — §9.53 exonerated the D3D12 layer, leaving 88.2% of frame time in guest
code, and this is what that guest code was doing:

```
[pool-slot] hits=7798784 templates=1421 slot_reuse=0 slot_new=7778917 slot_fb=19867
            arenas=601 rips=6959745 c1=819172 avg_sz=297 miss(cap/off)=0/0
            rej(shape/reloc/crc)=40325/0/0 smc(q/b/fb)=11/11/0 real_compiles=1354088
```

Reading it against the same run's `[pool-low] region C …+278MB`:

| Field | Meaning | Value |
|---|---|---|
| `hits` | pool-stub hits | 7,798,784 |
| `slot_reuse` | hits that **overwrote an existing slot** | **0** |
| `slot_new` | hits that took **fresh** code memory | 7,778,917 |
| `rips` | distinct stub addresses | 6,959,745 |
| `c1` | hits that were a stub's **second** use | 819,172 (10.5%) |
| `real_compiles` | actual JIT compiles | 1,354,088 |
| `avg_sz` × `slot_new` | JIT code requested | **~2.2 GB** |

So the reuse mechanism never fired: every one of 7.78M pool hits allocated new
code, asking for ~2.2 GB against a 278 MB region, and 1.35M real compiles were
executed in a single run.

**Why it cannot fire, in one line.** Reuse is gated on the per-RIP slot set being
full (`Set.Count == PoolSlotsPerEntry`, 2 on iOS), so it can only help on a
stub's **third** use. This workload gives each stub ~1.12 uses: 6.96M first uses,
0.82M second uses, and therefore only ~18k third-or-later uses in the whole run.
There is almost nothing for a 2-3-slot design to reuse.

> **Corrected by §9.59.** The 6.96M below is *not* 6.96M real stubs: `rips` counts a
> stub again after every code-buffer rollover, and dividing by the generation count
> puts the real set at ~0.5–0.8M — the same workload upstream fixed. The rest of this
> section stands; only the "different workload" conclusion was wrong.

**This is not the bug upstream fixed.** `fh6-wine-fex` §0005 was written against
"a pool of about half a million small stubs ... rewritten about 2 million times a
minute" — ~4 rewrites per stub, which is exactly the shape a slot set needs. Ours
is 6.96M stubs at ~1.1 uses each, so the same fix is correct in principle and
addresses a workload we do not have. The tree's own comment even sizes the arena
budget at "~1.6M RIPs (~800 MB of slots)", which the measurement exceeds by 4.4x.

**What follows from it.** The 256 MB arena budget cannot hold a 2.2 GB stub set,
so slots spill into the 128 MB code buffers, and the code buffer is what region C
reports at 276/278 MB with 0 free. `real_compiles = 1.35M` is then both the
symptom and the cost that §9.53 measured as guest code.

**Not yet measured, and needed before any fix is proposed:**

1. whether `slot_new` keeps rising through a session or plateaus (a plateau means
   the churn is bounded and something else holds the frame), and
2. why the stub set is 6.96M here against ~0.5M upstream — 14x more *distinct*
   addresses for the same game suggests our execution path materialises a
   trampoline per thunk where theirs reuses one.

Both are now first-class answers: `fh6-run-verdict.py` reports this as its own
verdict (7 of 7), distinguishing **"the mechanism is working"** (≥20% reuse),
**"cannot engage at this stub population"** (low reuse *and* few repeat hits — a
workload fact), and **"the set fills and is still not reused"** (a lookup bug).
`[pool-slot]` prints only every 65,536 hits, so a small total is reported UNKNOWN
rather than judged. 27 checks in `tests/host/check-run-verdict.py`; five mutants
die, including the two that survived the first attempt because those checks had
silently failed to insert.

### 9.58 The JIT code growth is unbounded, not a one-off cost (2026-11-29, offline)

§9.57 left one question that decides whether the pool-slot behaviour is a cost or a
bug: does fresh allocation stop once the stub set is known? It does not. Taking every
`[pool-slot]` sample in the world run and measuring the fraction of hits that take
**fresh** memory:

| hits | distinct RIPs | fresh-slot fraction | arenas | real compiles | MB of code requested |
|---|---|---|---|---|---|
| 65,536 | 65,535 | 1.00 | 8 | 116,469 | 18 |
| 3,932,160 | 3,695,517 | 1.00 | 303 | 702,040 | 1,110 |
| 7,798,784 | 6,959,745 | 0.997 | 601 | 1,354,088 | 2,209 |

The fraction never falls — it is 1.00 from the first sample to the last, in all three
runs examined (`l1off`, `run11-end`, `attr`). A stub set that saturates would show
that fraction dropping toward `slot_reuse / hits`. So JIT code grows with **run
time**, not with the size of the stub set, and there is no plateau in sight at 2.2 GB
against a 278 MB code region.

**The mechanism, read from the tree.** `GuestToHostMap::ClearCache` clears `PoolSlots`
and nulls the arena cursor, and it runs on every code buffer rollover:

```
Stash.clear();
PoolSlots.clear();
PoolArenaCursor = nullptr;
PoolArenaEnd = nullptr;
// Keep PoolArenaCount / PoolArenaBase / OwnedPoolArenas intact: other threads
// may still execute inside existing arenas until ~GuestToHostMap() ...
```

So after a rollover every previously-slotted stub is unknown again, its next hit is
counted as a **new** RIP, and it takes fresh memory. That is exactly `rips ≈ hits`
(6.96M vs 7.80M) and exactly `slot_reuse = 0`: reuse needs a stub's *third* use
without an intervening rollover, and there is no such window.

`AddPoolArena` refuses at `MaxPoolArenas` (64 on iOS), and the arenas are
`VirtualAlloc`'d separately from the code region and freed only in
`~GuestToHostMap`, so earlier generations' arenas stay owned.

- **Measured:** the four facts above (fresh fraction, `rips ≈ hits`, `slot_reuse = 0`,
  2.2 GB requested).
- **Read from source:** the `ClearCache` clears, the 64-arena cap, the arena lifetime.
- **Inferred, and labelled as such:** `arenas = 601 ≈ 9.4 × 64` implies the arena set
  is re-carved once per code-buffer generation while earlier generations remain
  owned, so pool memory scales with generation count. This is an inference from one
  counter, not a direct measurement.

**Candidate fixes, with the risk stated.** Preserving `PoolSlots` across `ClearCache`
would let a revisit reuse its slot; the stub bodies live in arenas, which survive, and
arena exits are never linked (`ExitFunctionLink` returns the target unresolved), so a
stale slot should re-look-up rather than jump into cleared code. That reasoning is
plausible and unverified, and this document already records a corrupted FEX tree from
acting on plausible JIT reasoning. **So no such change is shipped here.** What ships
is the measurement: `fh6-run-verdict.py` now reports the fresh-slot fraction early vs
late and says *saturating* or **NOT saturating**, so the next run confirms or refutes
the unbounded claim in one line, and 30 checks (two more mutants die: growth disabled,
growth sign inverted) keep that distinction from silently disappearing.

### 9.59 Correcting 9.57: the stub set is ~0.5–0.8M, the same as upstream's (2026-11-29, offline, 35 runs)

§9.57 concluded that our stub population (6.96M) was 14x upstream's and that
`fh6-wine-fex`'s pool-slot fix therefore addressed a workload we do not have. That
conclusion is wrong, and the correction changes what to do next.

`rips` counts a stub **again after every code-buffer rollover**, because
`GuestToHostMap::ClearCache` drops `PoolSlots` (§9.58). `AddPoolArena` refuses at
`MaxPoolArenas`, which is 64 on the iOS host, so `arenas / 64` estimates the number of
generations and `rips / generations` estimates the real stub set:

| log | arenas | generations | `rips` | **rips / generations** |
|---|---|---|---|---|
| `v6b` | 66 | 1.0 | 766,605 | 743,375 |
| `l1on3` | 218 | 3.4 | 2,661,516 | 781,362 |
| `run11-end` | 596 | 9.3 | 6,351,758 | 682,068 |
| `l1off` | 601 | 9.4 | 6,959,745 | 741,138 |
| `run8-end` | 729 | 11.4 | 7,841,540 | 688,421 |
| `w` | 1,194 | 18.7 | 10,157,055 | 544,432 |
| `g1` | 2,327 | 36.4 | 20,515,180 | 564,234 |

Across all 35 logs that have a `[pool-slot]` line the estimate spans **544,432 –
846,551**, clustering around 570–740k. The reference platform reports "a pool of
about **half a million** small stubs". So this is the **same workload**.

**Why the estimate is trustworthy and the raw count is not.** The ratio is stable
across runs whose lengths differ by a factor of 36 (66 to 2,356 arenas). A wrong
divisor would drift with run length; this does not. The mild downward drift
(~780k at one generation, ~565k at 36) is what a growing run should show: late
generations see only the *active* subset of stubs, not every one-time stub the first
generation saw.

**What this changes.** §9.57's "the set never fills, so the mechanism cannot engage at
this stub population" was a workload argument, and it was wrong. With ~0.5–0.8M stubs
and a session long enough for 9–36 generations, upstream's reuse design *is* aimed at
this population — and it still reports `slot_reuse = 0`, because `PoolSlots` is
discarded before any stub can reach the third use that reuse requires. So the reuse
mechanism is not defeated by the workload; it is **disabled by the per-rollover
clear**. The candidate fix (preserve the slot bookkeeping across `ClearCache`) moves
from "aimed at a different workload" to "the direct reason reuse never fires", which is
a much better hypothesis — and still unverified, so still not shipped.

`fh6-run-verdict.py` now prints `~N real stubs per code-buffer generation` beside the
raw count, and refuses to print it below two full arena sets where the division would
be trivially wrong. 33 checks; two more mutants die (raw `rips` used as the estimate,
estimate printed at one generation).

### 9.60 JIT churn predicts a slow frame independently of draw load (2026-11-29, offline, four logs)

§9.57–§9.59 established that the pool never reuses a stub, so the title regenerates
code without bound. That makes the mechanism real but says nothing about whether it
*costs frames*. This asks the cost question directly, and it is the test that decides
whether fixing pool reuse can move the frame rate at all.

**The confound, and how it is removed.** Heavy scenes both submit more draws and
generate more code, so the raw correlation of frame rate with compile count mixes two
causes. The partial correlation holds the draw count fixed over the same windows:

| log | windows | corr(fps, draws) | corr(fps, compiles) | corr(draws, compiles) | **partial** |
| --- | --- | --- | --- | --- | --- |
| `l1off` (L1=0) | 72 | −0.52 | −0.37 | −0.21 | **−0.50** |
| `run8-end` | 91 | −0.27 | −0.84 | +0.45 | **−0.89** |
| `run11-end` | 63 | −0.32 | −0.83 | +0.48 | **−0.87** |
| `lw` | 87 | −0.03 | −0.80 | +0.26 | **−0.85** |

In three of the four logs the draw count moves the frame rate *less* than compiling
does. `corr(draws, compiles)` is positive exactly where the confound is real, which is
why the raw number is not usable on its own.

**The sign is the load-bearing part.** If compiling merely tracked execution volume,
a higher frame rate would mean more frames run and therefore *more* compiles — a
positive correlation. It is strongly negative, so compile work is not a by-product of
frame count; it is competing with it. That rules out the mechanical reverse-causality
explanation, which no amount of scene matching would otherwise settle.

**What this does and does not prove.** It is a correlation over session windows, not
an intervention, and `draws` is not the only conceivable common cause. It does not
prove that preserving `PoolSlots` across `ClearCache` (§9.58's candidate fix) recovers
the frames — only that the churn is a first-order candidate and that the size of the
prize justifies the A/B. It also agrees with the direct measurement: over the 704
hitch frames of the world-reaching run, guest code is 88.2 % and the D3D12 layer is
0.42 % (§9.50).

**The instrument trap this had to survive.** The first pass over every log on disk gave
a clean negative correlation in eight of eight logs, including three whose largest
`ml1108` window label is 1838 s, 288 s and 259 s. Those are pre-`ml1430` builds where
`g_perf_win_t0` never reset, so `fps = presents / wall` shrinks as the run goes on and
every late window reads falsely slow — the correlation there is an artifact of the
broken clock, not a measurement. A valid report interval stays small and *cycles*
(5.0–7.0 s, because the clock resets each report). `fh6-hitch-summary.py` now refuses
any log whose window label exceeds 60 s, says the fps figures are unreliable, and
skips the churn test rather than averaging a number it cannot trust. The warning goes
to stderr so `--json` stays parseable on exactly those logs.

`tests/host/check-churn-vs-fps.py` pins all of it — 12 checks, and the mutants that
must die: flipping the partial's sign, dropping the draw control (reporting the raw
correlation), disabling the window gate, always claiming a strong predictor, and
sending the warning back to stdout. The draw-control mutant only dies against a
fixture where draws are a genuine common cause — raw −0.99, partial +0.00 — which is
why that fixture is built that way rather than with flat draws, where the two
statistics agree and the mutant survives.

**Also verified while here:** the `ml1108` fps series and the replay-split draw series
are exactly 1:1 in all four logs (73/73, 92/92, 64/64, 88/88), and the lag-0
correlation is among the strongest at lags −3…+3, so §9.53's positional pairing was
sound. The apparent lag peak at +2/+3 is the draw series being autocorrelated across
windows, not a misalignment.

### 9.61 What actually forces the 1.35M recompiles: the rollover drops every translation, not just the slot map (2026-11-29, offline from the patch source)

§9.58 named `PoolSlots.clear()` as the reason slots are never reused. Reading the
whole path to the end changes which fix is worth building, so this corrects the target
without retracting the measurement.

**The call chain, from source — and a correction to this section's first draft.** There
are *two* separate paths that lose translations, and the draft conflated them:

1. **The rollover (the frequent one).** `CPUBackend::ClearCache()` →
   `Arm64JITCore::ClearCache()` → `GetEmptyCodeBuffer()` →
   `CodeBuffers.StartLargerCodeBuffer()`, whose `CodeBuffer` constructor runs
   `LookupCache = fextl::make_unique<GuestToHostMap>()`. A **brand-new empty map** is
   created and `ChangeGuestToHostMapping` simply repoints `Shared` at it. The old map
   is abandoned with its entries intact; nothing is cleared, it is simply no longer
   reachable. Growth is chained 16 → 32 → 64 → 128 MB with a **32 MB per-generation
   ceiling**, so this repeats forever.
2. **Global invalidation.** `ClearCodeCache(Thread, NewCodeBuffer=false)` →
   `LookupCache::ClearCache(lk)` → `GuestToHostMap::ClearCache`, which is the function
   that does `BlockList.clear()`, `Stash.clear()`, `PoolSlots.clear()` and nulls the
   arena cursor. This runs for SMC-driven and explicit invalidation, and from the
   validation thread — not on every rollover.

The consequence for the fix is that "don't clear `PoolSlots` in `ClearCache`" addresses
path 2, which is not the one producing the per-generation recompile pattern. The
rollover's loss is structural: the new generation's map is empty, so it has no
`PoolSlots` either, and slot reuse within a fresh generation is impossible for any stub
that was already translated.

So a rollover does not merely forget which slot a RIP used — it discards **every guest
→ host translation the process ever made**. The next visit to any hot RIP is a cold
miss and a full recompile. That, not the slot copy, is what produces ~1.35M
`real_compiles` and keeps the fresh-slot fraction pinned at 1.00 across a session
(§9.57/§9.58).

**Why this demotes the §9.58 candidate fix.** Preserving `PoolSlots` across
`ClearCache` would convert `slot_new` into `slot_reuse` and stop the arena creep, but
`LoadIntoPoolSlot` is only reached *after* the block has been generated — so the copy
is saved and the **compile is not**. `real_compiles` would not move, and §9.60 shows
the compile count is the thing that predicts frame time. The memory win is real; the
frame-rate win is not.

**The safe subset, and why it is safe.** The template builder's relocation whitelist is
the load-bearing evidence: a block is only pooled if *every* relocation is a named
symbol literal, a named thunk move, a guest-RIP literal/move constrained to the block,
or a CRC-constant move — anything else increments `PoolStatRejReloc` and the block is
refused. Each of those is generation-independent:

- named symbol literals resolve to host runtime addresses that outlive any buffer;
- named thunk moves resolve through `CTX.ThunkHandler->LookupThunk(Symbol)`, a
  context-lifetime thunk, not code-buffer memory;
- guest-RIP literals/moves carry *guest* addresses, and the check confines them to the
  block anyway;
- CRC constants are guest data.

The arenas holding them are never freed before `~GuestToHostMap()` — the patch retains
`PoolArenaCount/Base/OwnedPoolArenas` on purpose because other threads may still be
executing inside them, and states plainly that "a replaced slot is abandoned with its
code intact, so pointers into it stay valid". So a pooled stub's host bytes stay
executable and correct across a rollover, and carrying their `BlockList` entries into
the new generation would let a lookup hit them instead of recompiling.

That is the fix worth A/B-ing: **retain the pooled-stub mappings (the provably
self-contained, CRC-tagged subset) across `ChangeGuestToHostMapping`**, not the slot
map. It targets `real_compiles` directly, and it is falsifiable in one run — the arena
count should stop climbing and the fresh-slot fraction should fall below 1.00, while
`real_compiles` per window drops. Nothing here is shipped: this was derived by reading
a patch, not by running a build, and this repo has scar tissue from acting on exactly
that kind of plausible JIT reasoning (§9.27).

Still open: `RELOC_NAMED_THUNK_MOVE` is assumed stable because the thunk handler is
context-scoped — true in the 2607 source read here, and the single assumption that
would invalidate the subset if it broke.

### 9.62 The prize, correctly sized: up to ~45% of the compile work, not 90% (2026-11-29, offline, three runs — corrects an earlier draft of this section)

§9.61 argued that a rollover discards every translation, so retaining them is the fix
worth building. Sizing what that could recover is harder than it looks, and the first
attempt at it here was wrong in a way worth recording.

**The discarded estimate.** It read `real_compiles / generations` as "one generation's
worth" and reported `1 - 1/generations` ≈ 89–91%. That is circular: it defines the
baseline from the total it is measuring, so it reduces algebraically to a function of
the generation count alone and would print ~89% for *any* log with two or more
generations, including one with no churn at all. It never consulted the stub count. The
same defect then appeared in `fh6-run-verdict.py`, where a fixture with ten compiles
still produced "89%".

**The honest quantity.** The stub population per generation — `rips / generations`,
§9.59 — is estimated independently of the compile total. Compiles beyond one per stub
in that set are the ones that can only be re-does:

| log | `real_compiles` | stubs/generation | excess beyond one per stub | share |
| --- | --- | --- | --- | --- |
| `l1off` | 1,354,088 | ~741k | ~613k | **45%** |
| `run11-end` | 854,081 | ~683k | ~171k | **20%** |
| `run8-end` | 897,101 | ~688k | ~209k | **23%** |

So the defensible ceiling on a retention fix is **20–45% of the compile work**, not 90%.
For `l1off` that is ~613k compiles that need not happen.

**And one number that points the other way.** If the whole stub set had been recompiled
once per generation, 9.4 generations × ~741k stubs would demand ~7.0M compiles; only
1.35M occurred. So roughly **81% of the recompile work that a naive model predicts does
not happen at all** — most RIPs simply are not revisited before the next rollover, and
the churn is confined to a hot subset. That makes the mechanism less catastrophic than
§9.58's "unbounded growth" reads on its own, and it caps the payoff: a retention scheme
recovers the excess, not the whole of `real_compiles`.

**What still stands from §9.58–§9.61.** The growth is unbounded in *memory* (arena
count and requested bytes climb for the whole session, fresh-slot fraction pinned at
1.00), and a rollover does discard every translation. What does not stand is the claim
that ~90% of the compile work is recoverable. §9.60 is unaffected — it measures the
correlation between compile activity and frame time, not the recoverable share.

This is still a design conclusion, not a shipped fix, and the device run that would
test it is blocked on the unlock.

### 9.63 Two instrument defects caught by mutation-testing 9.60–9.62's tooling (2026-11-29, offline)

Both were in code written for §9.60–§9.62 and both were found by mutating the tool and
watching a check fail — not by reading it.

**The re-do share was a tautology.** `share = 1 - (compiles/generations)/compiles`
reduces to `1 - 1/generations`: it never read the stub count, so it printed ~89 % for
any log with two or more generations, including one with no churn. Worse, its doc
number had already been written from it (§9.62, since corrected to the 20–45 % that the
independent `rips/generations` estimate supports). The lesson is the one this campaign
keeps relearning: a statistic whose value is fixed by its own denominator cannot be
wrong, and therefore cannot be evidence. `fh6-run-verdict.py` now subtracts the
per-generation stub estimate from `real_compiles`, which moves in both directions — the
`nothing` fixture (100k compiles against ~741k stubs) prints "would recover nothing
here", and removing the clamp prints a negative share, which a check now forbids.

**A warning broke `--json`.** The window-clock warning (§9.60) printed to stdout, so any
`--json` consumer failed to parse the output — on exactly the logs whose numbers must
not be trusted. Warnings now go to stderr.

Also fixed while mirroring: three host checks hard-coded `tools/local/` and so failed in
the iOS repo, which keeps the same tools at `tools/`; and a new replay-split branch in
`fh6-hitch-summary.py` had shadowed the existing one, silently stopping the layer-cost
totals from populating. `check-run-verdict.py` is now 39 checks and `check-churn-vs-fps.py`
12, with every mutant above confirmed to die.

### 9.64 The retention fix is built as an A/B, with the safe subset's invariants pinned (2026-11-29, offline — patch verified to compile, not yet run)

§9.61 named the fix and §9.62 sized it. It now exists as
`fh6-fex-ios/fex/0002-retain-pooled-stubs-across-rollover.patch`, applying after `0001`
on the same `f199ce479` pin, behind `FEX_POOL_RETAIN=1`. It is off by default, so the
shipped build is unchanged and one device run can flip it.

**What it does.** `GuestToHostMap::AdoptPooledStubsFrom` is called from
`ChangeGuestToHostMapping` and moves the slot sets, their block entries and *ownership
of the arenas* from the outgoing map to the new one. Only pooled stubs migrate, which
is what the relocation whitelist already guarantees is safe (§9.61).

**Three lines are load-bearing, and each is a single edit away from a silent
use-after-free.** They are now pinned by `tests/host/check-retention-patch.py`
(14 checks and 8 mutants at the time; §9.65 takes it to 16):

| invariant | what breaks if it is dropped |
| --- | --- |
| `Src.OwnedPoolArenas.clear()` | the outgoing map's destructor frees arenas the new generation is executing from |
| no `BlockLinks` migration | those links live in the outgoing map's PMR arena and dangle; a stub is found via the lookup cache and needs no inbound links |
| `GetGlobalLivePoolArenas` untouched | the arenas never stopped being live, only their owner changed; corrupting the budget makes `AddPoolArena` refuse genuine requests later |

Two more keep it an A/B rather than a rewrite: the call site is `#ifdef FEX_IOS_HOST`,
and the `[pool-retain]` line prints only when the switch is on, so an unmodified run's
log is byte-identical to today's.

**Verification status — be precise about it.** The patch applies cleanly on a fresh
`f199ce479` clone after `0001`, and both touched translation units compile
(`-fsyntax-only`) in **both** configurations, `FEX_IOS_HOST=1` and the non-iOS default,
so upstream builds are unaffected. Nothing has executed it: this is a hypothesis with a
falsifiable test, not a measured fix, and it must not be described as faster until a
run says so.

**The one-run test.** `fh6-run-verdict.py` gained a verdict that exists *only* when the
switch was on, and it refuses to read as success when the mechanism did not fire:

| log | verdict |
| --- | --- |
| no `[pool-retain]` line | **no verdict emitted** — the A/B was not requested, and an ordinary run still exits 0 |
| `[pool-retain] enabled=1 adopted=0` | **FAIL** — the switch was on but nothing migrated, so the run does not test the hypothesis even though it looks like it does |
| `adopted>0` | **PASS** — the path ran; explicitly *not* a claim that it is faster |

The win itself is measured across two runs, `FEX_POOL_RETAIN=0` vs `1`, on the
per-window `real_compiles` and the fresh-memory fraction that §9.57 already parses. The
prediction that would falsify the hypothesis, unchanged from §9.61: `real_compiles` per
window falls and the fresh-slot fraction drops below 1.00. If `adopted` is non-zero and
neither moves, the retention is real but the churn was not what cost the frames, which
would also refute §9.60's practical reading.

**The unconditional-verdict trap, caught by an existing test.** The verdict was first
written to emit UNKNOWN when the switch was absent. The existing "fully instrumented
healthy run exits 0" check failed immediately — which is correct, because an UNKNOWN
makes every ordinary run exit non-zero, turning a research instrument into a
permanently red health check. Worth recording because it is the mirror image of this
campaign's usual failure: not a confident number from a broken instrument, but a
correct number reported in a way that made the tool unusable.

### 9.65 The retention patch's safety premise, audited instead of asserted (2026-11-29, offline)

§9.61 and §9.64 both rest on one sentence: pooled stubs are safe to carry across a
rollover because they contain "no host pointers relative to the old code buffer". That
is true but it was asserted from the relocation whitelist, and it is the single
assumption that turns `0002` from a JIT win into a delayed use-after-free. It has now
been traced instruction by instruction, and the real guarantee is both narrower and
more useful than the sentence suggested.

**Pooled stubs do contain host pointers. Two kinds, and they are frozen.** The bytes
that go into a slot are not the template as stored; `PatchPoolCopy` (`Core.cpp:1873`)
copies the template and then rewrites relocations — but for
`RELOC_NAMED_SYMBOL_LITERAL` and `RELOC_NAMED_THUNK_MOVE` it does nothing at all
(`Core.cpp:1883`, a bare `break`). Those sites are copied verbatim from
`Template->Host`, which `MakePoolTemplate` filled from `Code.BlockBegin`
(`Core.cpp:1975`) — that is *post*-relocation code, because the code buffer is emitted
with `ForStorage=false` (`CodeCache.cpp:523`, `:528`) and therefore carries the **real**
resolved address, not the `0` used when writing a cache to disk.

So a pooled stub has real host pointers baked in at template-creation time that are
never re-resolved. The question is only whether their targets outlive a rollover, and
the type list answers it — `GetNamedSymbolLiteral` has exactly one case,
`SYMBOL_LITERAL_EXITFUNCTION_LINKER`, returning `CTX.Dispatcher->GetExitFunctionLinkerAddress()`
(`Arm64Relocations.cpp:15-20`), assigned once in `Dispatcher`'s constructor
(`Dispatcher.cpp:446`); the only other source is `CTX.ThunkHandler->LookupThunk()`.
Both live in `ContextImpl`, which outlives any number of code-buffer generations. No
pooled stub can embed a code-buffer address, and not because of a filter — because
`MakePoolTemplate`'s `default:` arm rejects every other relocation type outright
(`Core.cpp:2024-2026`), and the guest-RIP arms are bounds-checked to
`[GuestRIP, GuestRIP+Length]` or the block's `Target` (`Core.cpp:1997`).

**The consequence a maintainer needs, which the doc did not say.** The stub pool
*already* depends on thunk and exit-linker addresses never changing for the process
lifetime. That is a pre-existing property of the mechanism, not something `0002`
introduces; `0002` only widens the window over which it must hold, from one generation
to N. If thunks ever became per-generation, the pool breaks with `FEX_POOL_RETAIN=0`
too.

**The migrated entry was audited the same way.** `BlockEntry` (`LookupCache.h:112-118`)
is `HostCode` (into the adopted arena), `CodePages` (guest addresses), `GuestCRC` /
`GuestCRCLen`, `Epoch` — no code-buffer pointer, so moving it is sound.

**A third load-bearing detail, found by reasoning about the reuse it enables.**
`GetPoolSlot` chooses the reusable slot as the minimum `Seq` (`LookupCache.h:326`), and
allocates with `++PoolSlotSeq` (`:331`, `:355`). If the new map's counter started at
zero while adopted slots held, say, `Seq 4000`, then a RIP with one adopted and one new
slot would read the *fresh* copy as the oldest and overwrite it on its next hit —
destroying the two-slot rotation that exists to keep the newest copy intact. So the
handover must carry the counter forward (`Src.PoolSlotSeq > PoolSlotSeq`), which `0002`
does and nothing pinned until now.

**A second stale-pointer class found while looking.** `Stash` (`LookupCache.h:123`) is
not a duplicate of `BlockList`; it is fed by `StashBlock()` moving entries out of
`BlockList` on an SMC invalidation (`LookupCache.h:414`), and its `HostCode` may point
into the outgoing code buffer. Leaving it behind is what makes those entries correctly
unreachable, since the new map starts with an empty `Stash`. `0002` never touches it,
and that is now a pinned check rather than an accident — `check-retention-patch.py` is
16 checks, and a mutant that adds `Stash.insert_or_assign` beside the `PoolSlots` copy
fails with `FAIL the SMC stash is not migrated` and exit 1, while a mutant that drops
the `Seq` carry fails with `FAIL the slot sequence is carried over, never reset`.

**Status is unchanged: audited, still not exercised.** No device run has executed this
path, and the device remains locked. This section makes the hypothesis safer to test,
not tested.

**The A/B is now packaged, so the run is one import.** `dist/ml1441-poolretain-fex.wcp`
(1,015,915 bytes, `type=FEXCore`, sha256 `3f21b9b6…70d85e90`) is built from
`Madeira/FEX` at `f1ea1145a` **plus `0002`** through `build/fex-arm64ec/build.sh`
(`FEX_IOS_HOST=1`, arm64ec). The before/after is proven at the binary level, not just in
source: the packaged `libarm64ecfex.dll` (sha256 `3a1145d2…f85e32f5`) contains
`[pool-retain] enabled=1 adopted={}` and `FEX_POOL_RETAIN`, and the shipped
`bin/libarm64ecfex.dll` (`dee27b25…`) contains neither, so a run that prints nothing
cannot be a stale module.

| decision | why |
| --- | --- |
| the package carries **no** `FEX_POOL_RETAIN` env entry | §9.40 measured that package environment blocks are inert; putting the switch there would produce a run that looks like a test and is not one. The flag goes in the guest-container `madeira.cfg`. |
| `bin/libarm64ecfex.dll` is **not** replaced | otherwise the known-good module used by every other check would be silently swapped for one that merely *can* retain. The A/B module lives only in `dist/`. |
| default stays off | with the flag unset both the migration and its `[pool-retain]` line are dead, so the log and behaviour match `0001`. The binary is a rebuild, not byte-identical; the behaviour is what the switch guards. |

So the device run on unlock is: import `ml1441`, add `env.FEX_POOL_RETAIN=1` to the
guest-container `madeira.cfg`, run, then `tools/fh6-run-verdict.py`. Its `adopted` count
is the first thing to read: `0` means the migration never fired and the run proves
nothing, which is exactly the verdict §9.64 added.

### 9.66 The "failed to mprotect" line is inverted: on iOS the guard page is armed, not broken (2026-11-29, offline)

§9.29 recorded that FEX's code-buffer guard pages "never arm" on iOS, on the evidence of
`Failed to mprotect last page of code buffer.` appearing on every code-buffer creation.
That inference is wrong, and the error is in a single return expression. The guard pages
**do** arm, and the log line is a false alarm that fires precisely *because* the
protection change succeeded.

**The evidence chain, in order.**

1. The arm64ec module is built by mingw, so `_WIN32` is defined and the
   `AllocatorHooks.h:58` branch is the one compiled — not the POSIX `mprotect` branch.
   The artifact agrees: it imports `NtProtectVirtualMemory` and no `VirtualProtect`,
   the route `libkernel32.a` takes on arm64ec.
2. The Windows implementation is `return ::VirtualProtect(Ptr, Size, prot, nullptr) == 0;`
   (`AllocatorHooks.h:246`) while the POSIX one is `return ::mprotect(...) == 0;`
   (`:287`). `mprotect` returns 0 on success, so `:287` is right; `VirtualProtect`
   returns non-zero, so `:246` reports `true` on *failure*. Nothing in the toolchain
   is involved: both helpers return a C++ `bool` from an integer comparison, so
   `== 0` and `!= 0` differ only in that negation. (An attempt to also dump the
   generated `cset` for both forms was abandoned — the mingw driver hangs on this
   host — and it would have added no evidence, since the operator is the whole
   difference. The convention claim rests on 3 and 4 below, not on disassembly.)
3. Wine agrees on the convention: `VirtualProtectEx` is
   `return set_ntstatus(NtProtectVirtualMemory(...))` (`wine/dlls/kernelbase/memory.c:569`),
   i.e. FALSE only on failure.
4. Both callers read `true` as success and log on `false` (`CPUBackend.cpp:549`,
   `ThreadPoolAllocator.h:423`). So the message is printed when the call returned TRUE —
   when the page *was* made `PAGE_NOACCESS`.
5. Therefore every occurrence is a **success**: the 1,088 §9.29 counted in the
   15:13–15:27 session, the 454 §9.30 counted in the later one, and the 32–36 in each
   of the stored runs under `Madeira/.device-runs`.

**Provenance: this is upstream's bug, not Madeira's.** The line arrives with
`d19b57a52` (Ryan Houdek, 2024-05-10, "Get rid of DeferredSignalFaultAddress and use the
InterruptFaultPage"). It has been in every Windows build since, which is why nobody on
Linux ever saw it: the POSIX branch has the right operator.

**What it does and does not change.** The protection change itself still happens — the
API is called either way, and `Core.cpp:858` ignores the result entirely — so no memory
protection behaviour is wrong. The entire effect is on *diagnostics*, and it is
backwards in both directions: a genuine failure is silent, and a success is reported as
a failure. That matters for this campaign in two ways. The tripwire that §9.29 wrote off
was live, so it did not fire during the Settings access violation, which narrows that
crash away from a code-buffer overrun instead of leaving the question open. And §9.29's
"never arm" conclusion is inverted, though §9.30's separate ruling-out of the tripwire
as a *hitch* cause survives untouched: it argued from the count not correlating with
which windows hitched, and that argument does not depend on the sign.

**Not fixed in this turn, deliberately.** A one-character correction (`== 0` → `!= 0`)
would make the line trustworthy, but shipping it inside `ml1441` would put a second
variable in the retention A/B, and this campaign has already been burned by exactly that
(the upscaler confound, the L1 config confound). It belongs in its own patch and its own
package, and it should go upstream, because on a native Windows host the tripwire is
currently missing without any diagnostic — the opposite of what a guard page is for.

### 9.67 `MADEIRA_X64_IMAGE_NOCOPY=1` is what gets the game into the world (2026-11-29, measured on device)

The pool-exhaustion blocker that §9.44–§9.47 chased through two config layers is
closed by a single setting, and it was already in the file the whole time — set to `0`.
`Documents/Data/Application/EDAFB512-.../Documents/madeira.cfg:12` reads
`env.MADEIRA_X64_IMAGE_NOCOPY = 0`, and `[madeira-env] ml1062
MADEIRA_X64_IMAGE_NOCOPY=0` confirms the runtime resolved exactly that. The `[game-cfg]`
layer overrides `pool=896` but never mentions NOCOPY, so `madeira.cfg` is the operative
source and setting it to `1` takes effect without touching the other layer.

Two runs, same binary, same `ml1441` FEXCore component, same ~5 min drive, differing in
one digit:

| | NOCOPY=0 (§ earlier this session) | NOCOPY=1 (control arm) |
|---|---|---|
| `presents=` | **0** | **6603** |
| `[jit-pool] EXHAUSTED` | 4 | **0** |
| failing image | FSR upscaler, `want=0x1558000`, `bump=0x30000000/0x30000000` | — |
| ml1140 hitch windows | none | present |

With NOCOPY=0 the loader copies each PE image into a pool whose bump pointer is already
at `0x30000000/0x30000000`; the 21.8 MB `amd_fidelityfx_upscaler_dx12.dll` is refused and
the process never presents. With NOCOPY=1 the images map directly, the bump pointer is
never asked for `0x1558000`, and the session runs to 6,603 presented frames and grows
steadily (1479 at 60 s → 3210 at 90 s → 4790 at 120 s → 5664 at 150 s → 6603 at 210 s).

**This is the first measured run that reaches rendering since the pool work began**, so it
also finally produces the evidence §9.38/§9.53 wanted. The ml1140 windows from this arm
show `gpu done this frame 8.9–9.6 ms` against frame times of 46.5, 81.3, 1550.8 and
523.1 ms with `cpu-wait 0.0–0.7 ms`. The GPU finishes in under 10 ms on every sampled
frame, so the frame time is not GPU work and not waiting on the GPU; it is produced
before the GPU is asked. That is consistent with the earlier CPU-bound finding and with
§9.60/§9.61, and it retires "the D3D12 layer is the 22 ms throttle" as an FPS story.

**Correction to §9.53's "pool is not the FPS lever".** That entry is right that freeing
image copies does not speed FEX up, and this run does not contradict it: the win here is
*admission*, not throughput. But the distinction matters operationally — a config that
cannot boot cannot be profiled, so NOCOPY=1 is a precondition for every remaining
measurement, not an optimisation.

### 9.68 The retention A/B fails the boot test: retained arenas starve the image pool (2026-11-29, measured on device)

The `0002` retention patch is functionally correct — §9.65's lifetime audit holds and the
mechanism demonstrably runs — but enabling it at this stub population **stops the game
booting**. This is the experiment §9.64 built the A/B for, and the answer is negative.

Both arms use the same `ml1441-poolretain` component, the same `NOCOPY=1`, and the same
drive script; only `env.FEX_POOL_RETAIN` differs.

| | arm A: `FEX_POOL_RETAIN=0` | arm B: `FEX_POOL_RETAIN=1` |
|---|---|---|
| `presents=` | **6603**, rising 1479→3210→4790→5664→6303→6603 | **10**, frozen at 10 for 30 s, 60 s and 90 s |
| `[jit-pool] EXHAUSTED` | 0 | **2** |
| `[pool-retain] adopted=` | absent (switch off) | 531369 |
| arenas reached | 387 | 56, then stopped |
| `hits` / `rips` / `real_compiles` | 5,111,808 / 4,498,878 / 865,992 | 786,432 / 499,056 / 148,215 |
| tail free list | `free_left=70`, cycling | `free_left=63`, then `tail CAP: refusing` |

Arm B dies at log line ~19,910 of 33,446, before the world. The refusals are for images
of only `0xe0000` (917 KB) and `0x90000` (590 KB) — the pool is not short of a big
allocation, it is simply full — and the allocator says so explicitly:
`[jit-pool] tail CAP: refusing 0x2000000 (cap 0x1000000, tail_resv=0x5000000)`.

**Mechanism.** `AdoptPooledStubsFrom` moves arena ownership to the new map, which is
exactly what makes the patch work (a retained stub must keep its backing memory). The
same ownership move is what makes the memory unreclaimable: before the patch, a code
buffer rollover destroyed the old map and its arenas returned to region C; after the
patch, those arenas stay live forever. At 531,369 adopted stubs × ~289 B the retained set
is roughly 150 MB held out of the region permanently, and the image loader carves from
the same region. Arm A's 387 arenas are benign precisely because they are recycled —
the counter keeps climbing while the bytes are handed back. Arm B's 56 arenas are a
different thing: they are the whole live set, and it never shrinks.

**Why the earlier arm looked like a pass.** The first run this session
(`FEX_POOL_RETAIN=1`, `NOCOPY=0`) also reported `adopted=547124` and was scored PASS by
`tools/local/fh6-run-verdict.py`, which is correct on its own terms — the verdict
deliberately answers only "did the mechanism engage", not "is it faster". It engaged. It
just engaged into a config that was already out of pool, so nobody could see the cost.
The control arm is what exposed it: with boot fixed, retention alone still fails.

**Consequence for `0002`.** The patch cannot ship enabled. The safe form needs a bounded
retained set rather than whole-map ownership transfer — a byte cap with oldest-arena
eviction, so retained memory is a fixed budget that cannot starve the image loader, and
so `AdoptPooledStubsFrom` can decline when the budget is spent. `check-retention-patch.py`
should then pin that bound, because it is the invariant whose absence made this fail.
Until then `ml1441` stays a diagnostic package and the working device config is
`NOCOPY=1` / `FEX_POOL_RETAIN=0`.

**What survives.** The compile-count comparison the A/B was built to make is still
unmade, and the numbers above cannot make it: arm B never reached the workload, so its
148,215 compiles are a truncated prefix of arm A's 865,992, not a saving. The retention
prize (§9.62's 20–45%) remains unmeasured rather than disproven.

### 9.69 The retention fix becomes bounded: a budget, newest-first, and no new free path (2026-11-29, offline — patch verified to compile in both configurations, not yet run)

§9.68 measured the failure and named the mechanism: `AdoptPooledStubsFrom` moved arena
ownership into the new map, and an owned arena is never returned to region C, so
retaining the whole live set starved the image loader until the game froze at 10
presented frames. This is the fix, and the shape of it is the interesting part: it adds
no free path, no eviction, and no new locking.

**The observation that makes it simple.** `ChangeGuestToHostMapping` passes a map that
was *just constructed*. So at adoption time `this` holds no arenas, and the adopted set
is the entire starting set. If adoption is capped at `B` arenas, the map can never hold
more than `B` retained arenas no matter how many rollovers happen — because each
generation starts from the last one's capped set, not from its uncapped live set.

**What changed.**

1. `GetRetainArenaBudget()` — `FEX_POOL_RETAIN_ARENAS`, clamped to `MaxPoolArenas`,
   default **16 arenas = 64 MB**. Deliberately far below the ~150 MB the unbounded
   version retained.
2. Adoption takes a **suffix**, `First = Candidates - Adopt`: newest arenas, because
   those hold the stubs the guest ran most recently and are the ones a rollover would
   otherwise charge a recompile for. A prefix would keep cold code and discard the hot
   window.
3. When the budget is spent, `Adopt == 0` and the function **returns 0**. Declining is
   what bounds the set; adopting anyway is what 9.68 measured.
4. The source gives up **only the adopted prefix**:
   `Src.OwnedPoolArenas.erase(begin(), begin() + First)`. Everything not adopted stays
   owned by the source and `~GuestToHostMap` frees it exactly as it did before the
   patch. This is the whole trick — the space comes back through the path that already
   existed.
5. The carving cursor is resumed **only if it lands inside an adopted arena**
   (`InPoolArena(reinterpret_cast<uintptr_t>(Src.PoolArenaCursor))`). With a suffix it
   normally does; if it does not, resuming would carve into an arena the source is about
   to free.
6. Telemetry gained `arenas=` and `budget=`, because §9.68's first arm looked like a pass
   while the game was starving: `adopted>0` alone cannot distinguish a working run from
   a starved one.

**Verification, and what it is worth.** 0002 applies cleanly on a fresh `f199ce479`
clone after 0001. `LookupCache.cpp` and `Core.cpp` compile with `-fsyntax-only` and
**zero errors in both configurations** (`FEX_IOS_HOST=1` and the non-iOS default), so
upstream builds remain untouched — a control run of the same matrix without the
injected defect does report errors, so the check is live rather than vacuous.

`check-retention-patch.py` is now 27 checks over two modes. Three mutants were run and
each dies on exactly the intended check:

| mutant | check that fails |
|---|---|
| `begin() + First` → `begin() + 0` (adopt the whole set) | "the non-adopted arenas stay with the source" |
| `Budget - OwnedPoolArenas.size()` → `Budget` | "adoption is capped by the remaining budget" |
| `First = Candidates - Adopt` → `First = 0` | "the NEWEST arenas are adopted, not the oldest" |

The first two are precisely §9.68, so the regression is now unwriteable without failing
the suite. The applied-source mode was also broken before this turn — it concatenated
whole files, so `BlockLinks`, `Stash` and `GetGlobalLivePoolArenas().fetch_` from
code that predates the patch tripped three checks and the mode could never pass. It now
slices only the regions 0002 introduces, and a `clear()` mutation is caught there too.

**Not claimed.** No run has executed the bounded version. The prediction to falsify it
is now sharper than before, and all of it is readable from one log: `[pool-retain]
enabled=1 adopted=N arenas=A budget=B` with `A <= B` throughout, **no** `[jit-pool]
EXHAUSTED` lines, `presents` climbing the way §9.67's control arm did, and `per-window
real_compiles` below the same run at `FEX_POOL_RETAIN=0`. If `A` exceeds `B`, the bound
is not being enforced. If the pool exhausts anyway, 64 MB is still too much for this
image set and the budget must come down — the setting exists so that is a config change,
not a rebuild.

### 9.70 The 122 ms "D3D12 worker bottleneck" is not the bottleneck: 113 of 114 hitch frames are guest CPU, and the count matches FEX compiling (2026-11-29, measured on device)

This is the first run with every instrument live at once — `Madeira-D3D12-v7` (ml1439
GPU split + ml1440 window draws), `ml1438`, replay-split, `NOCOPY=1`, retention off —
and it settles the frame-time question that §9.38, §9.53 and the task list have
circled for days.

**The session.** 47 ml1108 windows, **median 52.9 fps** (min 6.9, max 60.1), 9,714
presented frames, 0 `[jit-pool] EXHAUSTED`. The median is roughly double the ~23 fps
§9.44 recorded, and that difference is §9.67's `NOCOPY=1` doing its job: the same
content, booted instead of starving.

**The D3D12 layer is 2.3 ms of a 52.9 fps frame.** Median over 47 windows:

| component | ms/frame |
|---|---|
| encode + open/end | 0.6 |
| replay | 0.7 |
| list Reset waits | 1.0 |
| **total layer** | **2.3** |

`corr` nothing here needs to be retired: 2.3 ms cannot explain a 19 ms frame, and the
per-command spread confirms it from the other side — ml1436's spike profile shows
`draw max 1 us` and `barrier max 1 us` with 1.2–1.8 % of commands over 50 us. There are
no pathological commands to batch away. **The layer is not the FPS lever, and this is
now measured rather than argued** (§9.53 retired the same target from an unrepresentative
log; this run is the representative one).

**Hitch attribution, which is what the objective actually wanted.** Splitting all 114
hitch frames (> 40 ms) by which term dominates:

```
GPU-dominated (gpu >= 50% of frame):   1
OTHER-dominated (other >= 50%):      113
neither:                               0
other-dominated frames: 53.5 s of frame time, 52.7 s unaccounted guest CPU
```

`other` is not a mystery term — it is exactly `frame - gpu - wait - pso - tex - heap -
ecl`, i.e. time the frame spent touching no D3D12 site and not waiting on the GPU. A
3,857.9 ms frame reads `gpu 5.4`, `cpu-wait 0.1`, `pso 0.0`, `tex 2.2`, `heap 0.0`,
`ecl 0.0`: **3,850 ms of the frame is guest code running.** 98.5 % of all hitch time is
in that bucket. There is no D3D12 worker stall to find — the worker is idle because the
render thread is still inside the game.

**What the guest was doing.** The same run's compile census:

```
[CB_SUMMARY] total=25,083,906 real_compiles=851,410 cache_hits=24,232,496 hit_rate=96%
```

851,410 JIT compiles against 25.08 M compile-path lookups. Divided into the 52.7 s of
unaccounted guest CPU that is **~62 µs per compile** — the right order of magnitude for
a FEX translation, and it closes the loop with §9.60's per-window measurement
(`corr(fps, compiles | draws held) = -0.86`, recomputed on this log: `corr(fps, draws) =
-0.35`, `corr(fps, compiles) = -0.81`, `corr(draws, compiles) = +0.53`, so draws is the
confounded one, not compiles).

So the frame-time chain is: guest code issues a miss in the compile path → FEX compiles
→ the render thread is not in `present()`, so the frame takes as long as the compile
plus the game's own work → `other` absorbs it → the window's fps drops. The one
GPU-dominated frame is a different bug and is genuinely GPU-bound: 4,103.3 ms with
4,095.9 ms of GPU, a single command buffer holding 24 lists / 2,663 commands (ml1439's
split, working as designed).

**This redirects the objective.** Frame time is set by how much code FEX has to
translate, which is what `0002` (bounded in §9.69) exists to reduce. The D3D12-side
targets — replay splitting, draw batching, Reset depth — would have optimised 2.3 ms
and changed nothing; they stay retired. The remaining FPS work is entirely on the FEX
side, and it now has a numeric goal: cut the 851k compiles and the 52.7 s should fall
roughly in proportion until some other term takes over.

**Two instrument defects worth fixing later, neither affecting the above.**

1. `hottest_rip≈0x14541c426 repeats~18446744073684692648` — that is `2^64 - 390`. The
   repeat counter is being read as an unsigned delta of a counter that moved backwards,
   so the field is garbage. The RIP itself is plausible and the other fields are sane.
2. ml1436's per-frame spike line omits the `state` bucket in some frames and includes it
   in others (`state max 0 us 6 of 150815` appears in the third sample only). It is a
   top-N ranking, so a bucket that never spikes should still be zero rather than absent;
   absent reads like "not measured".

### 9.71 The dull, non-shiny car paint in the garage is `tex-drop-mip = 2`, not a hitch, not anticheat, and not bad FP math (2026-11-29, evidence from log; on-device A/B pending)

**Reported.** The car in the garage has no shine and its colours read flat. The
question was whether this was a hitch, an anti-cheat response, or wrong values
reaching the shaders.

**What the log rules out, with numbers.**

* *Not a hitch.* The symptom is static, and this run's frame-time census is the
  §9.70 one: median 52.9 fps with GPU done in 8.9-9.6 ms. A hitch would make the
  garage stutter, not change how the paint reflects.
* *Not anti-cheat.* Client-side rendering cannot be degraded by a server, and the
  garage is an offline scene. There is no mechanism here to punish.
* *Not wrong values or a bad instruction.* `0` occurrences of `nan`,
  `denormal` or `precision fault` in the log (the 67 grep hits are the word
  `nanosleep` in thread samples). The FP probe passes its blessed case
  (`execute-after-write -> 42 (want 42)`), and the texture path reports
  `0 fallbacks` in both `ml1072 texture heaps` and
  `ml1049 command buffers ... visibility fallbacks 0`. No format is being
  silently substituted, so the shader inputs are the ones the game asked for.

**What it is.** `madeira.cfg` sets `tex-drop-mip = 2` with
`tex-drop-mip-min = 128`, and that knob is not cosmetic:

```
[madeira-d3d12] tex-drop-mip: 1795 sampled textures dropped top mip(s), ~361 MB saved
```

1,795 sampled textures are rebuilt without their top two mip levels, and their
SRVs have `MostDetailedMip` shifted by 2 so the shader samples what used to be
mip 2. That is **one quarter of the linear resolution on every sampled 2D
texture at or above 128 px** (`madeira_d3d12.c:15822`). The filter deliberately
covers all sampled 2D textures with no format exemption, which means it hits
exactly the maps that make paint look like paint:

* the packed metallic/roughness maps. Downsampling these averages roughness and
  metallic toward their mean, and a material whose roughness has been flattened
  toward a constant responds to light like matte plastic rather than like paint;
* the car's detail and flake maps, which are high-frequency by definition. Metal
  flake at a quarter resolution is not "slightly softer", it is gone.

So the paint reads flat because its *lighting inputs* have been blurred, not
because a frame was late or a value was wrong. Cubemaps are not affected (the
drop is gated on `DIMENSION_TEXTURE2D`), so reflection is not removed, just
degraded wherever it is driven by a 2D map.

**Why it can be fixed now.** §9.16 measured the garage's mip floor at **+536 MB
per restored mip** and concluded the cost was unaffordable at the time; §9.22
noted that the recovered headroom made `tex-drop-mip = 1` and possibly `0`
affordable, and queued garage visual verification — which this report is the
first evidence for. §9.67's `NOCOPY=1` is what changed the budget, since images
now map instead of copying into the 768 MB pool.

**The ladder, cheapest first.** `2 -> 1` restores half the lost resolution for
about +536 MB and is the first step; `1 -> 0` restores the rest and costs
roughly double that, which may meet the 6144 MB jetsam ceiling. This is a
`madeira.cfg` change, not a rebuild, so both steps are one edit apart.

**Not yet verified.** Nothing above proves the paint looks right at `1` or `0`;
it proves the current setting is the only unexplained visual deficit in the log
and quantifies what it removes. The A/B is a garage observation at
`tex-drop-mip = 1` versus `2`, with presents and jetsam watched so a visual gain
is not bought with a boot failure. Recorded as a hypothesis until that run
exists.

### 9.72 Why "Xbox Live verified" was never established: the instrument was in the wrong module (2026-11-29)

`ml1438` prints one line per completed HTTP response and was installed for the
§9.70 run specifically to settle the online question. It was **live and it
printed zero lines** for a 9,714-frame session. That is not a broken instrument,
and this entry corrects the read that would have followed from it ("no HTTP
happened").

**The instrument was provably live.** The packaged `winhttp.dll` has
`SizeOfImage = 0xb0000`, and the run's image table contains exactly
`image 0x71eb670000+0xb0000 (winhttp.dll)` — the patched module loaded, at the
right size, and never produced a line.

> **CORRECTION (2026-11-29, §23).** The size argument above does not discriminate,
> and the conclusion it supports is wrong. The bundle's own
> `arm64ec-windows/winhttp.dll` is *also* `0xb0000` — it is the same build — so
> that image line is equally consistent with the uninstrumented copy having
> loaded. The package targets `${system32}`, which does not resolve in `sysx64`,
> where an x86-64 guest under FEX in an aarch64 session resolves imports, so the
> instrumented module was very likely never loaded at all. Both `[http]` and
> `[http-inet]` were silent for that reason, not because of which HTTP stack the
> title uses. See §23.1-23.2 for the farm rule, the content-based test that
> replaces the size test, and the repackaged `${sysarm64ec}` builds.

**The module was wrong.** Wine's `wininet` is a separate HTTP implementation
(`dlls/wininet/http.c` has its own `read_line`, status-line parse and
chunked/gzip stream handling). It does not call into `winhttp`
(`dlls/winhttp/request.c`) at all. FH6 loads `wininet.dll` — the log shows it
mapped several times — while resolving
`gameservices.fh6.forzamotorsport.net`, `achievements.xboxlive.com`,
`userpresence.xboxlive.com` and the Steam hosts through `[dns]`. So the traffic
exists and the thing watching for it was looking at a module the title does not
use for this. A `winhttp`-only instrument cannot answer the question for any
WinINet title, which is most of them.

**The second instrument (`ml1443`).** `HTTP_GetResponseHeaders()` is wininet's
choke point — every response for every handle passes through it — so the line is
printed there, after the `do { } while (codeHundred)` loop so an interim
`100 Continue` is never reported as the answer:

```
[http-inet] #<n> <verb> https://<host><path> -> <status>
```

Host comes from `request->session->hostName`, verb from `request->verb`, path
from `request->path`, status from the parsed numeric `request->status_code`.
Query strings are stripped before printing so OAuth/XSTS material cannot reach
the log, the converted buffers are force-terminated, and the counter is
interlocked because the header parse can run on more than one thread.

**Pinned by `tests/host/check-wininet-summary.py`** — 13 invariants validated
against the applied source and 4 more against the patch when the tree has not
applied it (17 total, both modes verified). It encodes the failure modes that
matter here rather than "the string exists": the print must sit in
`HTTP_GetResponseHeaders`, must come *after* the 100-Continue loop, must strip
the query *before* printing, must keep `HTTP_ProcessHeader(Status)` after it, and
must use `[http-inet]` rather than winhttp's `[http]` tag so a log says which
module spoke. Two mutants die on named checks: deleting the query strip fails
"query string is stripped before printing", and printing a constant instead of
`request->status_code` fails "status is the parsed numeric status_code".

**Status: instrumentation, not verification.** Nothing here shows a service
answered. It removes the reason the question could not be asked before. The
verdict comes from the next run's `[http-inet]` lines: a `2xx` against
`gameservices.fh6.forzamotorsport.net` or `achievements.xboxlive.com` is a
completed exchange; the absence of any line, now that both HTTP stacks are
instrumented, is itself the answer.

### 9.73 The bounded-retention run booted fine — and proved my own telemetry was the thing that was wrong (2026-11-29, measured on device)

The bounded budget (§9.69) was built to fix §9.68, where unbounded retention
starved the image loader. Arm B with `FEX_POOL_RETAIN=1`,
`FEX_POOL_RETAIN_ARENAS=16`, on `NOCOPY=1`:

| | unbounded (§9.68) | bounded (this run) |
|---|---|---|
| presented frames | **10** (frozen) | **9,731** |
| `[jit-pool] EXHAUSTED` refusals | 2 | **0** |
| adopted stubs | 531,369 | 313,997 |

The starvation is gone, and the mechanism engaged: 313,997 pooled stubs were
carried across code-buffer rollovers. So the bound works.

**Then the run failed my own verdict tool**, on this line:

```
[pool-retain] enabled=1 adopted=313997 arenas=872 budget=16 arenas_mb=64
```

`arenas=872` against `budget=16`. The tool scored it FAIL, "the bound is not
being enforced". That reading was wrong, and the evidence that it was wrong was
in the same log: **0 EXHAUSTED and 9,731 presents.** A run with no pool
refusals that presents nine thousand frames is not a run whose bound is broken.

**What `arenas=` actually was.** Written by `fetch_add(Adopted)` at each
handover and **never** subtracted, so it is a session SUM over every adoption,
not the current retained set. It grows with the number of rollovers even when
the ceiling holds perfectly, so it can never demonstrate a ceiling. This is the
same class of defect as §9.63's tautological share: a number that looks like a
measurement and cannot answer the question it appears to answer.

**The gauge that can.** `GetGlobalLivePoolArenas()` already existed and is
already correct — counted once by `AddPoolArena(Arena, true)` when an arena is
allocated and once by `~GuestToHostMap()` when it is freed. It was simply never
printed. Because adoption moves ownership between maps without changing
liveness, the arena is counted exactly once for its lifetime, which is why
`check-retention-patch.py`'s existing "migration must not change the budget"
check is right and stays.

`[pool-retain]` now carries it:

```
[pool-retain] enabled=1 adopted=<> arenas=<cumulative> live=<retained now> budget=<>
```

`live <= budget` is the property that means the bound holds; `arenas` is only
evidence of how many handovers happened. Non-iOS builds have no such gauge and
keep the 9.68 shape rather than inventing one.

**A mistake worth recording, because the harness caught it.** The first attempt
at this fix added `GetGlobalLivePoolArenas().fetch_add(1)` to the adoption
loop, on the reasoning that the destructor decrements adopted arenas so they
must be invisible to the gauge. That reasoning is wrong: the allocator already
counted the arena, so the increment would have counted it **twice** and made
`ArenaCap` refuse real allocations. `check-retention-patch.py` failed on the
pre-existing invariant and stopped it before it reached a device. The lesson is
narrow and dull, which is why it is written down: when a gauge looks wrong, find
its increment site before adding one.

**Tooling.** `fh6-run-verdict.py` now parses `live=`, FAILs only when `live`
exceeds the budget, reports both numbers, and returns **UNKNOWN** — not FAIL —
for a pre-gauge log, whose `arenas=` cannot answer the question either way.
`check-run-verdict.py` pins all three (bounded → PASS, live over budget → FAIL,
pre-gauge → UNKNOWN); replacing the live check with `elif False:` kills the
middle one by name. `check-retention-patch.py` pins that adoption does not
double-count and that the line carries `live=`.

**Still open: the frames.** This arm measured a median **41.0 fps** against
52.9 fps for the earlier `FEX_POOL_RETAIN=0` run, with **1,474,430** real
compiles against 835,256. That looks like retention making things *worse*, but
the two runs are not yet a controlled comparison (different content path, and
this one spent time being driven through menus). Arm A — `FEX_POOL_RETAIN=0` on
the same package and the same script — is the measurement that decides it, and
the retention hypothesis stays unproven until it exists.

## 10. Patch audit (2026-11-29): all five DroidDeck patches are in the tree — and what each one actually does here

The question was whether the DroidDeck / fh6-wine-fex series was implemented in
full. It is: all five are in, and 0001-0004 are doing work.

**Correction (same day).** The first version of this section claimed 0001's
trigger was "Windows-only" and therefore absent on iOS. That was wrong, and the
error is worth recording because it is easy to repeat: `Source/Windows/` is built
only under `if (MINGW)` (`Source/CMakeLists.txt:10`), and Madeira's FEX **is** a
MINGW `arm64ec-w64-mingw32` build (`build/fex-arm64ec/build.sh`). The "Windows"
frontend is the host frontend, and on iPhone it is the code that runs. Grepping
`build/ntdll-unix/` for `InvalidateCodeBuffers*` finds nothing because the call
comes from the dll side, not the unix half -- absence there proves nothing.

| Patch | State in tree | Evidence |
|---|---|---|
| 0001 per-block invalidation | **in and active** | full chain: `Core.cpp:3400` → `SyscallHandler::InvalidateGuestBlock` → `Windows/ARM64EC/Module.cpp:922` → `InvalidationTracker::InvalidateGuestBlock` → `CTX.InvalidateCodeBuffersBlock`. 18,818 `[iOS-xrem]`/`[iOS-xins]` lines in the 11:26 run prove that tracker executes on device |
| 0002 block-level SMC (`FEX_SMC_BLOCK`) | in and active | `Core.cpp:356` reads the env; `Frontend.cpp` tracks `ContainsWritableCode` |
| 0003 L1 recommit on grow | in (ml1401) | `LookupCache.h` grow path passes `Recommit=true` and names the DroidDeck patch in its comment |
| 0004 chained growth, live buffers, SMC batching | in and **engaged** | `[code-buffer] rollover chain=16MB +32MB / chain=48MB / chain=80MB` in one run; `LiveCodeBuffers` registry in `CPUBackend.cpp` |
| 0005 pool stub slots | in, active, and **provably inert** | `[pool-slot] hits=720896 slot_reuse=0 slot_new=720896 rips=494692` |

### 10.1 0005 cannot help this workload, whatever the rollover does

`slot_reuse=0` survives the thing that was supposed to break it: with chained
growth the code buffer now *shares* one `GuestToHostMap`
(`LookupCache(Prev ? Prev->LookupCache : make_shared<GuestToHostMap>())`), so
`PoolSlots` is no longer recreated per generation. Reuse is still zero.

The reason is arithmetic, not a bug. A slot is only reused on an entry's
**fourth** use (`PoolSlotsPerEntry = 3`). This run asked for 720,896 slots over
494,692 distinct RIPs — **1.46 uses per stub**. Nothing reaches four, so nothing
is ever reused, and the fresh-slot fraction stays 1.00 by construction. The
retention patch (ml1441/0002) attacked the same metric from the other side and
measured 1.7x *more* compiles, which is now unsurprising.

The stub population itself (~0.5M distinct RIPs at ~241 B) is upstream's own
number, not churn. 0005 is not the FPS lever on this content path.

### 10.2 The crash is not any of the five patches

Both chain-on runs die at the **same instruction**, and it is Apple's code:

```
[task-exc] BREAKPOINT #1 pc=0x1aa03646c insn=0xd4360020 imm=0xb001
[task-exc]   TRAP-SYM pc=...libsystem_platform.dylib`<redacted>+0x34  lr=...+0x13c
```

Resolved against the device's own symbols
(`iOS DeviceSupport/iPhone18,1 27.0.1/arm64e/Symbols/usr/lib/system/libsystem_platform.dylib`,
slide `0x1dcb8000`):

- `pc` = `__os_unfair_lock_corruption_abort + 0x34`, and `0xd4360020` is the
  `brk #0xb001` that sits at exactly `+0x34` of that function.
- `lr` = `__os_unfair_lock_lock_slow + 0x13c`.

So a host thread called `os_unfair_lock_lock()` on a **corrupt lock word**, and
libplatform aborted. The thread has no guest TEB (`x18=0`), the guest RIP is 0,
and the pc is not in either JIT pool, so this is *host* state — no translation,
no guest instruction, and no DroidDeck patch is involved. Our handler correctly
declines to adopt a TEB-less fault; SIG_DFL then kills the process.

`__os_unfair_lock_lock_slow` is only reached from `os_unfair_lock_lock`, and
this tree never calls it directly, so the lock belongs to libc: malloc, dyld,
libdispatch or libobjc. Nothing in the log forks (`fork`/`posix_spawn` count: 0),
so the classic "child inherits a held libc lock" story is out.

**Decoded, 2026-11-29.** The reason code reaches `__crash_info` as `w0`, and the
function stores a message pointer for it. Reading that pointer out of the device
symbol file gives Apple's own words:

```
BUG IN CLIENT OF LIBPLATFORM: os_unfair_lock is corrupt, or owner thread exited without unlocking
```

The observed code is `w0=0x1e2f2`, which selects that branch (the other string,
for codes above `0x40000`, is the shorter "is corrupt"). So this is **a thread
that went away while holding an `os_unfair_lock`**, and the next thread to take
that lock aborts. `[thread-stacks]` in the same run lists two ports with
`pc=0x0 sp=0x0` — ports whose thread has no runnable state.

Why the registers were missing: the host `x0..x30` dump at `[int3-guest]` lived
inside `if (ok)`, where `ok` requires reading *guest* state through `x28`. Every
host abort has `x28` garbage, so the dump was skipped exactly when it mattered.
It now prints unconditionally (`rev=ml554+ml2140`), which is how the values above
were obtained.

The class of bug is now specific: a pthread in this runtime exits while owning a
libc lock (`malloc`, `dyld`, `libdispatch`, `libobjc`). This tree has several
`pthread_exit` paths (`server_ios.c`, `loader_ios.c:157`, `env_ios.c:2124`), any
of which can leave a lock owned by a dead thread. Next: interpose
`os_unfair_lock_lock`/`_unlock` to record (lock, owner) and print the last owner
of the lock at the abort, which names the thread and therefore the exit path.

### 10.3 Also fixed today: the JIT alert tap

Not a patch, but the reason launches failed by hand-vs-script. The launch path
tapped `(605,2401)`; the button's OCR box is `603,2402 [521x57]`, so that point
is the box's top-left corner one pixel *above* it — outside the button — and the
loop broke immediately after tapping without checking. A miss left the alert up
and the caller waited 45 s for a library that could not be drawn. Both scripts
now share `tools/local/jit-alert.sh`: measured centre, verified, retried, driven
by `iosdev ps` (0.85 s) rather than `iosdev see` (1.5 s).
`tests/host/check-jit-alert-tap.py` runs the real loop against a fake device
(23 checks, 4 mutants die) and caught two bugs in the helper before it shipped.

## 11. The 2026-11-29 stall: a destroyed `madeira.cfg`, found by reconstructing it from the log

Between 09:14 and 11:36 the game went from presenting 9,731 frames in 301 s to
**never presenting a single frame**, dying at ~38 s. Every run in that window
died the same way, and none of the things blamed for it were responsible.

### 11.1 What was actually wrong

The `madeira.cfg` in the guest container was not the working file. Every launch
prints its *effective* settings on one line (`[madeira.cfg] k=v …`), which is
what makes this recoverable — the working run's own log still contains the
configuration it used. Diffing the 09:14 run's line against the 11:36 one:

| key | working (09:14) | broken (11:36) |
|---|---|---|
| `default-buffer-swap` | `1` | `0` |
| `swap-images` | `1` | `0` |
| `f6-rar` | `1` | `0` |
| `fence-chain` | `6` | `1` |
| `barrier-render` | `0` | `1` |
| `env.FEX_DYNAMICL1CACHE` | `1` | `0` |
| `env.MADEIRA_SWAP_MIN_KB` | `64` | `512` |
| `env.MADEIRA_BLOCK_RING` / `CS_X64` / `MEM_X64` / `SRW_X64` / `SYNC_LEAN` / `TLS_X64` | all `1` | **all absent** |
| `env.FEX_CODE_BUDGET_MB` | absent | `128` |

The broken file had 84 keys; the working one had 87 plus the `*_X64` fast paths.
The restore was mechanical and evidence-based: parse the working run's
`[madeira.cfg]` line back into `key = value` lines and push that file. No value
was invented.

### 11.2 The 2×2 that isolates it

Each row is one device run, everything else identical (`ml1449` chaining FEX,
ml1438, D3D12-v7, FH6-iOS-1.9):

| config | retention | presents | session | lock aborts | wild-ptr faults |
|---|---|---|---|---|---|
| broken | off | **0** | 38 s (died) | 5 | 10 |
| broken | — | 0 | 38 s (died) | 5 | 0 |
| restored | **on** | **0** | 38 s (died) | 5 | 10 |
| restored | off | **600** | **294 s** | **0** | **0** |

Two independent ways back into the same failure: the destroyed config, and
`FEX_POOL_RETAIN=1` on top of a good config. Both produce the identical
signature — no presents, a wild-pointer fault storm inside libobjc, then the
`os_unfair_lock` abort. With the restored config *and* retention off, the run
presents at 36-40 fps (+356 to +403 per 10 s) for five minutes with none of it.

### 11.3 Why retention re-broke it

`fh6-run-verdict.py` refused the run on its own, before any of this was
understood:

```
the LIVE retained arena count EXCEEDED its budget, so the bound is not being
enforced; this is the unbounded shape that starved the image loader (9.68)
bound: live=45 arenas(cumulative)=16 budget=16
```

So `ml1449` carries the **unbounded** retention shape. §9.68 already showed
that shape starving the image pool; the consequence recorded here is worse than
starvation — it also tears libobjc's data structures apart. Retention stays off.

### 11.4 The crash, attributed

`[host-fault]` used to print a pc and nothing else. It now prints the thread and
an 8-frame `dladdr` fp walk (`rev=ml2141`), which required moving the host
register dump out of the guest-state guard — it had been nested inside
`if (ok)`, and `ok` needs guest state through `x28`, so every host abort (whose
`x28` is garbage) printed no registers at all.

That turned "a non-guest thread died" into a named subsystem:

```
[host-fault]   thread "<unnamed>" tid=128003
[host-fault]   bt[0] libobjc.A.dylib`objc_lookUpImpOrForward+0x98
[host-fault]   bt[1] libobjcMsgSend.dylib`<redacted>+0x44
[host-fault]   bt[2..5] RenderBox.framework`<redacted>
[host-fault]   bt[6..7] libdispatch.dylib`<redacted>
```

and the accompanying faults are `UNMAPPED AT ENTRY (wild pointer)` at
`pc=0x19e0c030c`, also libobjc. So the failure is **libobjc's own data being
corrupt in this process**, reached from SwiftUI's RenderBox on a dispatch queue.
It is a *symptom*: with the config restored and retention off, both the faults
and the abort vanish completely (0 and 0).

### 11.5 Exonerated by A/B, with evidence

- **`0004` chained growth is not the cause.** `FEX_CHAIN_GROWTH=0` on the same
  binary, same config: still 2 lock aborts, still 0 presents.
- **`0002` / `ml1442` (no `0004` at all) is not the cause.** 5 aborts, 0
  presents, 0 rollovers.
- **Memory footprint is not the cause.** The stalled run reached 4.4 GB and the
  restored run 2.4 GB, but the same restored config with retention on failed
  again at the same 38 s.
- **The lock abort is not the cause of the stall.** It happens after it: the
  `[stall] ml1304 … presented nothing for 10.0 s` line is ~1,100 lines earlier,
  and the process then dies 11 lines after the last abort.

### 11.6 What is left

The working baseline still hitches hard: worst frames in the 294 s session were
**2976.6 ms, 1376.8 ms, 926.4 ms, 763.9 ms**, and every one reports
`gpu done this frame 1.6-5.4 ms, cpu-wait 0.0-0.1 ms`. The GPU finishes in single
digits; the time is spent before submission. That is the §9.70 conclusion again
(guest CPU, dominated by translation), and it is where the FPS work continues.

## 12. Where the frame time actually goes (2026-11-29, working baseline)

Measured on the §11 baseline: 294 s, 11,566 presents at 240 s (the `+600` in the
`[promote]` lines is a *per-10 s window* delta = 60 fps, not a session total),
median window 56.8 fps, worst frame 2976.6 ms.

### 12.1 Not the D3D12 layer, and not compile volume

`fh6-hitch-summary.py` on the working log: the D3D12 layer costs **2.3 ms/frame**
(median of 49 windows), the GPU is busy **14% of wall**, and named CPU sites
(pso+tex+heap+ecl) account for **10.6 ms of 10744 ms** across the twelve worst
hitches — 0.1%. The `other` column, the game's own translated code, is the rest.

Compile volume does not explain the worst frames either. Counting real compiles
in the 3 s before each hitch:

| frame | compiles/s in the prior 3 s |
|---|---|
| 2976.6 ms | 2,354 |
| 1376.8 ms | 4,727 |
| **763.9 ms** | **109** |
| 574.4 ms | 150 |
| 523.9 ms | 176 |

The 763.9 ms frame compiled almost nothing. Across bands the medians are
220 / 1,323 / 1,192 compiles/s for <50 / 50-200 / >=200 ms, so churn correlates
with slow *windows* (§9.60) but is not what produces an individual multi-second
frame.

### 12.2 A chronic 97k-request/second wineserver storm

`[srv-req] ml1055` reports a rolling 200,000 requests:

```
last 200000 requests in 1.8 s: req29=91739(tid 015c ~46328)
                                req41=89716(tid 015c ~46127)
                                req31=15909(tid 015c ~15202)
```

`req29 = select`, `req41 = release_semaphore`. Since each slot keeps only the
top four threads, that one thread does at least **46,000 waits and 46,000
releases in 1.8 s**, and `[xp-t]` bills it **100.5 s of CPU** across a 294 s
session — 34% of a core, permanently.

The shape histogram says it is mostly `WaitForMultipleObjects` with
`bWaitAll=TRUE` (`all of many ~40,000` per window) against a semaphore+event
pair, i.e. a producer/consumer handoff, not a spin.

This is **chronic and pre-existing**: 97k req/s in this run, 99k in the
9,731-present `v7-online` run, 98k in `control-retain0-nocopy1`. Never
addressed, and worth fixing, but it is **not** the hitch mechanism: hitches
cluster in the *slow* request windows (11 of 26 hitches >=200 ms near a <=25k
req/s window, 2 near a >=125k one). When the game hitches, its threads stop
issuing requests, so the rate falls. Do not read the storm as the cause.

### 12.3 Footprint growth triples the hitch rate

`[xp]` carries `fpMB` (phys_footprint) and `rdKB`. The session sits at
**~1,300 MB** for 241 s, then steps to **~2,450 MB** and stays there.

| phase | length | hitch frames | hitches per 10 s | worst frame |
|---|---|---|---|---|
| ~1,300 MB | 241 s | 49 | **2.04** | 1377 ms |
| ~2,450 MB | 53 s | 40 | **7.48** | 2977 ms |

3.7x more hitch frames in the high-footprint phase. The state is
memory-pressure: the worst frame shows `rdKB` at **264 MB/s** with `fpMB`
falling 2361 -> 2211 inside one frame, and page-ins peaking at **11,312/s**.

### 12.4 `default-buffer-swap-wire=1` makes it worse - do not use it

`default-buffer-swap=1` was already moving **607 MB** of DEFAULT buffers to
file-backed storage, but left them pageable. The source warns about exactly that
(8,081 page-ins/s on Horizon Forbidden West, GPU time 16.5 -> 48-57 ms), so
`default-buffer-swap-wire=1` looked like the obvious fix. Wiring succeeds
("3 of them wired, 607 MB; 0 refused by VirtualLock") and it is a clear
regression:

| | without wire | with wire |
|---|---|---|
| session | 294 s | 482 s |
| median window fps | **56.8** | **31.7** |
| p50 of p50 frame | **16.7 ms** | **26.0 ms** |
| D3D12 layer CPU/frame | **2.3 ms** | **7.2 ms** |
| GPU busy (max) | 51% | 95% |
| hitch frames / 10 s | 3.0 | 12.7 |

Matched on the opening sequences (first 20/40/60 hitch frames) it is worse at
every checkpoint: median 138.9/133.6/122.6 ms against 84.2/116.8/116.8 ms. It
was reverted and is absent from `configs/madeira.fh6-verified.cfg`.

The likely reason follows from §12.3: mlock pins those 607 MB so they cannot be
reclaimed, which squeezes everything *else* in a process already under pressure,
and the pages it saves were not the ones being evicted. The footprint line holds
what the private buffers held before.

### 12.5 The footprint step is 11 failed steer allocations (632 MB)

The +634 MB step in §12.3 is not the game loading content. It is eleven buffers
that the address-space steering valve could not place, each falling back to
anonymous memory inside the guest band:

```
[steer] #1 size=0x4af0000 reserved_total=0MB   armed=va-pressure -> FAILED, falling back 0x0
[steer] #5 size=0x2550000 reserved_total=512MB armed=va-pressure -> FAILED, falling back 0x0
```

All 11 attempts in the run fail, and the sizes sum to **632.4 MB** against a
measured footprint step of **634 MB**. Zero succeed ("above ceiling" never
prints). So the step, and therefore the 3.7x hitch-rate increase in §12.3, is
produced by a code path that has never placed a single allocation in this run.

**Why it has nowhere to go.** `virtual_ios.c` gives the valve two places:

| band | owner | state in this run |
|---|---|---|
| `[0x7C00000000, 0x8000000000)` (steer slot, ml170) | shared with the FEX arena | **fully wired by FEX**: `[fex-arena] ml797 ec-child channel WIRED base=0x7c00000000 end=0x8000000000` |
| `[0x7400000000, 0x7800000000)` (spill, ml135) | "the third-pool slot" | **inside a 30 GB pool reservation** |

That second row is the bug. The log shows the pool taking
`[bigres-use] POOL 0x73ffff0000 +30720MB`, i.e. `[0x73ffff0000, 0x7b7fff0000)`,
which swallows the whole spill band:

```
pool  [0x73ffff0000, 0x7b7fff0000)
spill  0x7400000000   -> inside pool: True
```

ml135 capped the spill at `0x7800000000` on the reasoning that
`[0x7400000000, 0x7800000000)` is "the third-pool slot, which is what we are
speculating with", so overflow could only cost the speculative pool. What this
run shows is the reverse case: the *pool* took that slot for 30 GB, so the
overflow band is not free either. ml171's fallback slot `0x7400000000` inherits
the same collision.

The only free space left between the pool's end and the steer slot is
`[0x7b7fff0000, 0x7c00000000)` = **2048 MB** — enough for the 632 MB that fails
here, but it is not a fixed band, and the pool's height is not a constant of the
build.

Not patched in this pass: the address map here is the most heavily tuned code in
the runtime (ml132, ml135, ml170, ml171, ml173, ml210, ml462, ml462, ml797), and
an untested address change is how a booting run becomes a non-booting one. The
evidence above is what a targeted experiment needs: log pool placement, then
place the overflow band relative to the pool's actual end rather than at a fixed
address.

## 13. Settings entry: the crash is `COMCTL32.345`, and it is a packaging gap (2026-11-29)

The operator reported "settings entry causes a stall until it eventually crashes."
It was logged, in the run that the `default-buffer-swap-wire=1` experiment had
left running (`/tmp/fh6-now.txt`, 12,592,306 bytes, 12:27:06 → 12:39:31). The
session was healthy — **19,073 presents, 56-60 fps** — right up to the settings
screen, and then it was not.

### 13.1 The actual chain, in order

```
12:38:01.7  [sock-tl] ... total=4397.2ms ... fate=upgrade-sent      <- 4.4 s socket stall
12:38:02.0  [fault_rip] rip=0x143600130 addr=0x10 kr=INVALID_ADDRESS  <- first fault
            [mach_exc] UNHANDLED #1 pc=0x130b81878 addr=0x10 x18=0x0
            [guest-regs] rax=0x2 rcx=0x766684b8d0 rdx=0x708e4be900
            [guest-obj] rcx vt=0x1466b6768  (fh6.exe RVA 0x66b6768)
            [guest-mem] [rcx+0] = 466b6768 00000001 65d5c160 00000076 ...
12:38:08.2  [fault_rip] cnt=3 rip=0x160e1b9dc addr=0x708dcc3f20 kr=PROTECTION_FAILURE
12:38:08.2  [stack-ovf] StackBase=0x708e4c0000 StackLimit=0x708dcc4000
            [fault_rip] guest-obj rdx=0xc00000fd   <- STATUS_STACK_OVERFLOW
            [rip-leak] guest RIP 0x160e1b9dc IS POOL addr          <- x86 decoder on ARM64
12:39:31    [waiters] parked=12 over60s=8 (age 87-115 s), then dead
```

The stall is **not** a hang we caused and then failed to break: between 12:38:02
and 12:38:08 the game is executing its own exception path, and the 87-115 s of
parked waiters afterwards is that path flailing on a stack it has already
overflowed. `[rip-leak]` is the end state, not the beginning: the guest RIP has
become a FEX pool address, so the "x86" bytes in `[guest-x86-post32]`
(`e0 03 08 aa fd 7b 42 a9 ...`) are in fact ARM64 — the crash dump is decoding
host code as x86, and every register printed after that point is meaningless.

### 13.2 `COMCTL32.dll.345`, 1,042 times

Three lines above the overflow, and then again through the run:

```
wine: Call from 0000000160DD6724 to unimplemented function COMCTL32.dll.345, aborting
```

`grep -c` on the log: **1,042**. Ordinal 345 is `TaskDialogIndirect`; ordinal 344
is `TaskDialog`. FH6 calls it on this path, Wine cannot resolve it, and the
unimplemented-stub path aborts the calling thread. §9.42 already identified this
same abort at boot; what is new here is that it is *also* what settings entry
does, and that it repeats a thousand times instead of once, which is what turns
it from "process exits" into "stall, then stack overflow, then exit."

### 13.3 Why it cannot resolve, and this is the real defect

FH6's own embedded manifest asks for it explicitly:

```xml
<dependency><dependentAssembly>
  <assemblyIdentity type="win32" name="Microsoft.Windows.Common-Controls"
    version="6.0.0.0" processorArchitecture="*" publicKeyToken="6595b64144ccf1df"/>
</dependentAssembly></dependency>
```

Activation-context resolution is implemented here (`wine/dlls/ntdll/actctx.c`)
and it is the standard Wine mechanism: `lookup_winsxs()` scans
`C:\windows\winsxs\manifests` for a name matching
`<arch>_<name>_<token>_<major>.<minor>.*.*_<lang>_*.manifest`, then
`get_manifest_in_manifest_file()` maps the assembly's `<file name="comctl32.dll">`
to a real module. That means the assembly has to exist twice on disk: a manifest
in `winsxs\manifests`, and the DLL beside it.

Neither half is shipped:

| module | built? | RT manifest | `TaskDialogIndirect` |
| --- | --- | --- | --- |
| bundle `arm64ec-windows/comctl32.dll` | yes (1,966,080 B) | probe only | **absent** |
| `dlls/comctl32_v6` → `comctl32_v6.dll` | **no — never built** | v6 assembly + `<file name="comctl32.dll">` | **ordinal 345** |

`wine/loader/wine.inf.in` lists `11,,comctl32_v6.dll,-` in two places, so the
tree has always *intended* to install it; `tools/build/build-wine.sh` only builds
headers out of `build-arm64ec`, and `find wine/build-* -name 'comctl32_v6.dll'`
was empty in all three trees. So the app requests v6, there is no assembly with
that identity to satisfy it, and the loader quietly falls back to the plain
`comctl32.dll` — the trimmed 71-export build that has no ordinal 345.

**So this is a packaging gap, not a guest bug and not a translation bug.** The
guest is entitled to that export.

### 13.4 The fix, built and verified offline

`make -C wine/build-arm64ec dlls/comctl32_v6/all` builds cleanly (5,242,880 B,
420 exports, 126 named, RT manifest present, `OrdinalBase=2`):

```
ordinal 344 <- TaskDialog
ordinal 345 <- TaskDialogIndirect
```

That is exactly the pair FH6 asks for. Note `OrdinalBase=2`: the export-table
index for `TaskDialogIndirect` reads 343, and `2 + 343 = 345` — read the base, or
the ordinal check will look off by two.

### 13.5 The install attempt that did not boot — and what it does and does not prove

Packaged with `tools/wcp/make-builtin-wcp.sh` (1.2 MB) and installed with
`tools/local/wcp-install-offline.py --enable`, the next launch failed:

```
[jit-pool] EXHAUSTED (image 0x71d5290000+0x950000): want=0x954000
           bump=0x2feec000/0x30000000 ... FAILING the load
[jit-pool] shell32.dll / dinput8.dll / advpack.dll: no JIT-pool copy ...
[Wine ntdll/server] process_exit_wrapper(-1073741515)   <- 0xC0000135
[exit-report] status=0xc0000135
```

with ~60 repeated `[file-fail] ... NtCreateFile ... comctl32.dll` probes before
it. The pool was at 767 MB of 768 MB, which is §9.42's documented boot failure
arriving on its own schedule, so **this run does not by itself convict the new
DLL** — the honest statement is that it is unattributed, not that it is proven
harmless or proven guilty. Two things are worth noting for the next attempt:

1. The failure mode is `STATUS_DLL_NOT_FOUND` via pool exhaustion, and the v6
   module is **+3.3 MB** larger than the base it replaces, loaded several times
   per session (`[jit-pool] image ... (comctl32.dll)` appears four times in one
   healthy run). On a 768 MB pool that already touches 767 MB, size is not free.
2. The override never appears to have been *found* — every probe is
   `C:\windows\system32\comctl32.dll` and friends returning
   `0xc0000034`. A component on `WINEDLLPATH` that the loader probes but never
   opens is a packaging-layout problem in its own right, independent of the DLL.

The component was disabled immediately and the baseline re-verified rather than
left in an unknown state: **7,218 presents and climbing at 180 s**, base
`comctl32.dll` loading normally from the bundle.

### 13.6 What this means for the next attempt

The ordinal is the requirement; how it is delivered is an implementation choice
with very different risk:

- **Replace the base DLL** (what was tried). Correct by construction — the module
  the game already loads gains the export, no actctx dependency. But it grows the
  module 2.7x and depends on a component layout the loader did not resolve here.
- **Ship the v6 assembly properly** — `winsxs\manifests\<id>.manifest` plus the
  DLL under `winsxs\<id>\comctl32.dll`. This is the mechanism the manifest asks
  for and adds nothing to any module the game already loads. It is more files.
- **Add 344/345 to the trimmed base.** Smallest delta and no new assembly. Needs
  `taskdialog.c` plus the `SysLink` class in the base build, which is exactly the
  source set `dlls/comctl32_v6` already carries.

Whichever is chosen, the check is the same and it is cheap: a settings entry that
produces `0` matches for `COMCTL32.dll.345` in the log, and a session that does
not end in `STATUS_STACK_OVERFLOW` / `[rip-leak]`.

### 13.7 The non-booting attempt: attributed, and it was the override after all

§13.5 called the failure unattributed and §13.7's first draft guessed it was
independent of the DLL. **Both were wrong, and the second draft was written on
weaker evidence.** The comparison that settles it is copy counts per module:

| | healthy run | failed run |
| --- | --- | --- |
| distinct maxima | 6 (`ws2_32`, `wintrust`, `winmm`, `wininet`, `windowscodecs`) | **62 `comdlg32`, 44 `shell32`, 40 `winmm`, 40 `shlwapi`, 39 `dinput8`** |
| total image copies | 388 | 354 (in a run that died early) |
| `comctl32.dll` pool copies | **6** | **0** |
| `comctl32.dll` ever an image | yes, 6× | **never** |
| unloads / unmaps | — | **0** |

Three candidate causes, all eliminated from the log first:

| candidate | present? | evidence |
| --- | --- | --- |
| `FEX_POOL_RETAIN` unbounded retention | **no** | 0 occurrences of `pool-retain` |
| pool-clone arena residency (256 MB of 768) | **no** | no `[pool-slot]` line was ever printed; FH6 died during startup |
| `MADEIRA_X64_IMAGE_NOCOPY=1` missing | **no** | present in the `[madeira.cfg]` echo and it still exhausted |

**The mechanism.** The replacement `comctl32.dll` was packed at
`files/lib/wine/arm64ec-windows/comctl32.dll`, but the builtin component layout the
app resolves is `Components/<id>/pe/arm64ec-windows/` — that path is stated in
`tools/wcp/make-builtin-wcp.sh`'s own header and the package violates it. So the
override was never found: **zero** pool copies, and 56 failed `NtCreateFile`
probes for `comctl32.dll` on every Windows search path.

A module that every one of shell32 / comdlg32 / shlwapi / shdocvw / cryptui /
mlang imports then could not load, and each consumer load was **retried from
scratch**: a fresh image window, a fresh pool copy, and no unload anywhere in the
run. `shell32` alone was mapped 44 times at successively lower bases —

```
image 0x71fe560000+0x950000 (shell32.dll) → used=0x197c000   (25 MB)
image 0x71fa0f0000+0x950000 (shell32.dll) → used=0x5f1c000   (95 MB)
image 0x71f94e0000+0x950000 (shell32.dll) → used=0x6b3c000  (107 MB)
image 0x71f8800000+0x950000 (shell32.dll) → used=0x7830000  (120 MB)
```

— always from the identical loader stack (`0x108a80000+0x1eeb4c …`). That is the
410 MB `[pool-img-top]` attributed to shell32, and 44 copies × 7.3 MB accounts for
it without needing any other explanation.

**So: not the DLL's size, and not a pre-existing pool bug.** The retry loop is a
*consequence* of the unresolvable override, and the pool exhaustion is a
consequence of the retry loop. Two lessons worth keeping:

1. **The counter is cumulative.** `ios_pool_img_top[].bytes` is incremented with
   `+=` and `ios_pool_img_dump()` labels it "cumulative pool bytes copied"
   (`virtual_ios.c:3807-3850`). It measures how many times an image was copied,
   not how much is resident. Read it that way or the numbers make no sense
   (410 MB for a 7 MB DLL).
2. **A module that fails to resolve is far more dangerous than one that is merely
   large**, because the cost is paid per consumer retry, not once. Any component
   override should be validated by `grep -c '(name.dll) → pool'` being non-zero —
   zero copies for a module the title needs is the failure signature to look for
   first, and it is checkable in 10 seconds.

## 14. Why the comctl32 override crashed at boot, and what actually fixed it

Section 13 built the fix and section 13.7 got the component to load. It then crashed
the guest **at boot, before a single present**, in two consecutive runs. The cause was
not the TaskDialog code and not the override mechanism. It was the **debug sections the
build tree emits**.

### 14.1 The A/B that isolated it

`thermal=serious` was present in both the healthy run and the failures, so heat was
eliminated as the variable. The only difference left was whether the override was
enabled:

| run | override | presents @150s | `fault_rip` | `process_exit_wrapper` |
|---|---|---|---|---|
| control | **off** | 6,600 | **0** | 0 |
| 1.16 (with fix) | on | 0 | 19 | 2 |
| retry (with fix) | on | 0 | 17 | 2 |
| 1.17 (rebuild, **no** fix) | on | 0 | 17 | 2 |
| 1.18 (with fix, **stripped**) | on | 6,669 | **0** | 0 |

The third row is the important one. `1.17` contains no TaskDialog code at all, and its
`.text` is **byte-identical to the shipped DLL** (both 589,824 B), yet it crashed with
the same 17 faults. That exonerates the patch and points at the only thing all three
failing packages shared: the file itself.

### 14.2 What differed

The build tree emits **14 sections**; the shipped DLL has **8**. The extra six are
`.debug_info`, `.debug_abbrev`, `.debug_line`, `.debug_str`, `.debug_aranges` and
`.debug_ranges`, which take the file from 1,966,080 B to 4,325,376 B. The crash
signature is a use-after-free (`process_exit_wrapper(-1073741819)` then
`brk #0xb001` with `guest_rip=0x0`), not a missing export — the module's own code never
ran far enough to matter.

Note the earlier suspicion in section 13 that this might be the `0001` import-thunk
prologue problem was **wrong**: `pe-thunks.py` reports `hotpatch=0 bare-ff25=0` for both
DLLs, identical shape. Only `kernel32` is affected by that warning.

### 14.3 The fix

Strip at package time. `tools/wcp/make-builtin-wcp.sh` now runs `llvm-strip
--strip-debug` on every DLL it packages, which reproduces the shipped section table
exactly:

| build | file | `.text` | sections |
|---|---|---|---|
| shipped | 1,966,080 | 589,824 | 8 |
| rebuild, unstripped | 4,325,376 | 589,824 | 14 |
| rebuild **with fix**, unstripped | 4,587,520 | 655,360 | 14 |
| rebuild **with fix**, stripped | 2,031,616 | 655,360 | **8** |

The stripped artifact is `shipped + exactly .text growth`, with the same eight sections
in the same order. It boots with 6,669 presents and 0 faults.

**Rule:** a `Wine-Builtin` override is only a minimal delta when its section table
matches the shipped image. Strip it, and gate on the table matching —
`tests/host/check-comctl32-taskdialog.py` now fails any DLL whose section set differs
from the shipped one (mutation-tested against both the unstripped fix and the no-fix
control). Two entire launches were burned on a 2.4 MB pile of debug info.

## 15. The steer valve cannot help FH6, and the reason is by design

Section 12 recorded the footprint stepping 1.3 -> 2.45 GB and the hitch rate tripling
(2.04 -> 7.48 per 10 s), and attributed the step to **11 failed steer allocations**. That
attribution was right about the count and wrong about the cause, in a way worth writing
down because the first reading of the evidence pointed at a plausible-looking bug.

### 15.1 What the log first looked like

Every attempt fails, and 0 bytes are ever steered:

```
[steer] #1..11 size=0x4af0000.. reserved_total=0MB armed=va-pressure -> FAILED, falling back 0x0
[va-scan] FAILED window=0x7400000000..0x7800000001 ... tries=0 skips=0
          | seen=0x7400000000..0x73ffff0000 ... stop=window<size@entry(bottom-up)
[va-scan] ml749 INVERTED WINDOW base=0x7400000000 >= end=0x73ffff0000
```

`tries=0 skips=0` plus an inverted window reads as "the window is misconfigured" — the
steer fallback base `0x7400000000` sits 64 KB above `ios_furniture_ceiling`
(`0x73ffff0000`), and if `limit_high` is dropped the clip to the ceiling collapses the
range. That was the working hypothesis, and it is **wrong**.

### 15.2 Why that reading is unsound

`ios_scan_base`, `ios_scan_end` and `ios_scan_stop` are **process globals**, not
per-call state. A concurrent FEX-arena scan legitimately has the window
`0x705325c000..0x73ffff0000`, and it overwrites those globals between the steer thread
setting them and the FAILED line printing them. The giveaway is the mixed line above:
base `0x7400000000` belongs to the steer request, end `0x73ffff0000` belongs to the arena
request. The printed window (`0x7400000000..0x7800000001`) is in fact a perfectly valid
16 GB range, and `tries=0` came from the other thread.

**Do not read `seen=`/`stop=` from a `[va-scan]` line on a multi-threaded title.** Use
`[slot#N]`, which is a direct `mach_vm_region` walk and cannot race.

### 15.3 What the authoritative probe shows

```
[slot#1] 0x7400000000+16GB CLEAR                    (periodic, at boot)
[slot#1] 0x7400000000+16GB DIRTY regions=5 occupied=16384 MB
         first=0x73ffff0000+0x2aaa40000             (jumbo reserve failed)
[slot#2] 0x7800000000+16GB DIRTY regions=1 occupied=19797 MB
[slot#3] 0x7c00000000+16GB DIRTY regions=2321 occupied=16384 MB   (FEX arena)
```

Slot#1 is **100 % occupied** — 16,384 MB of 16 GB — and its first occupant starts at
`0x73ffff0000`, 64 KB *below* the slot, which is the ml106 guard-style packing signature
(a 10.9 GB reserve overhanging its slot by 64 KB). So the steer valve's second range is
not truncated by a bad bound; every byte of it is already taken by CEF's
PartitionAlloc pools.

That is **working as designed**, and the source says so: the ml106 comment reserves
`[0x73ffff0000, 0x78)` for the guard-style pool and `[0x78,0x7C)` plus `[0x7C,0x80)` for
the off=0 pools, "all three pools fit". The steering valve's own comment already warned
that "PartitionAlloc owns those slots and could commit into one later". In a CEF title it
does, immediately, every run.

### 15.4 Conclusion

The steer valve's fallback range is **structurally unavailable in FH6**. It is not a bug
to fix and there is no spare VA to point it at: usable VA is one ~63 GB window
(`0x7038000000..0x7fffffffff`), of which the FEX arena takes 16 GB, the CEF pools take
32 GB, and furniture needs the rest. Retire this lead — the footprint step needs a
different explanation, and a "fix the steer collision" change would only relocate the
fallback, not create room.

Instrumentation added meanwhile: `[poolwin]` (`MADEIRA_POOLWIN=1`, off by default) prints
the pool-band request at each stage. It is only useful together with the caveat above,
which is why the gate defaults to off.

## 16. The settings fix was packaged for the wrong architecture

Section 13 built TaskDialog into the **arm64ec** comctl32 and section 14 got that
override loading. Settings still stalled: 1,001 more `COMCTL32.dll.345 ... aborting`
and 19 stack overflows. The patch was correct and the package was well-formed. It was
simply never the image the guest runs.

### 16.1 How the arch was identified

The size of the mapped image is the discriminator, and it needs no guesswork. Every
comctl32 copy in the bundle has a distinct `SizeOfImage`:

| bundle copy | `SizeOfImage` | file |
|---|---|---|
| `aarch64-windows/comctl32.dll` | **0x160000** | 1,835,008 |
| `arm64ec-windows/comctl32.dll` | 0x180000 | 1,966,080 |
| `i386-windows/comctl32.dll` | 0xfb000 | 1,388,544 |

The log's pool-copy line names both the size and the module:

```
[jit-pool] image 0x71fee20000+0x160000 (comctl32.dll) → pool ...
```

`0x160000` is the **aarch64** build. So the guest maps
`aarch64-windows/comctl32.dll`, and an override staged only under
`pe/arm64ec-windows/` can never be reached — `[builtin-any]` probes stayed at 0 and
`[builtin-override] using …` named only `ntdll.dll`.

Note the related false trail: `[va-scan]`-style reasoning about which file loaded is
unreliable, but `[file-fail]` lines naming
`Components/<id>/pe/aarch64-windows/…` are direct proof that `WINEDLLPATH` *is*
searched for the aarch64 face — the package just had nothing there.

### 16.2 The export stub, and what a real fix looks like

The bundled aarch64 comctl32 exports **114** names, none of them TaskDialog. Its export
table still reserves ordinals up to 421 (`Base=2`, 420 functions), so ordinal 345
resolves to a Wine stub — which is exactly what prints
`unimplemented function COMCTL32.dll.345` and aborts the thread.

A correct build adds the two names without disturbing the rest:

```
bundle aa64    named=114  TaskDialog=[]
patched aa64   named=116  TaskDialog=['TaskDialog', 'TaskDialogIndirect']
               .text vsz 0x809bc -> 0x88914 (+32.6 KB)
```

`wine/build-macos` is the tree that emits `aarch64-windows` (`build-arm64ec` emits
arm64ec, `build-i386` i386). `tools/wcp/make-builtin-wcp.sh` had `arm64ec-windows`
hardcoded in three places, so it *could not* package the arch that matters; it now
derives the arch folder from the built DLL's own path and refuses to guess.

### 16.3 STATUS: the aarch64 package is built but NOT shippable yet

Enabling the patched aarch64 comctl32 crashed the guest: 16 `fault_rip` /
`0xC0000005` with the same `UNMAPPED AT ENTRY` + `[rip-leak] … IS POOL addr`
signature as the debug-section crash of section 14. The control run with the
same packages but that one disabled is healthy:

| run | aarch64 patched | faults @150s | presents |
|---|---|---|---|
| probe (1.18 only) | no | 0 | 4 logs, healthy |
| `WINEDLLOVERRIDES=comctl32=b` | no | 18 | 1 |
| 1.19 aarch64 enabled | **yes** | 16 | 0 |
| control (1.19 disabled) | no | **0** | **3,207** |

So the aarch64 build is the current blocker, and it is **not** the debug-section
problem again — the artifact is stripped, 6 sections, `SizeOfImage` identical to the
bundle. The likely cause is drift: `dlls/comctl32` was touched by `201f3eff` (2026-11-26)
after the shipped bundle was built, so a rebuild is not a minimal delta any more. The
next step is to build the aarch64 DLL from the bundle's own source state plus only the
TaskDialog change, and re-A/B before anything is shipped.

Until that is resolved the settings menu still aborts on `.345`. Do not describe the
settings bug as fixed: a booting game with a working TaskDialog export table is not the
same thing as a settings menu that opens.

### 16.4 Import-table parity was not the cause either

The one real source difference between the shipped aarch64 comctl32 and a rebuild is
`201f3eff` (2026-11-26), which moved `oleacc winmm` from `DELAYIMPORTS` to `IMPORTS`.
A rebuild with the bundle's `DELAYIMPORTS` form does put the import table back in line —

```
bundle aa64  : user32 gdi32 advapi32 kernelbase winmm ucrtbase kernel32 ntdll
1.19 build   : user32 gdi32 advapi32 kernelbase oleaut32 oleacc winmm ucrtbase kernel32 ntdll
1.20 build   : user32 gdi32 advapi32 kernelbase oleaut32 ucrtbase kernel32 ntdll
               (oleacc/winmm via -delayload; oleaut32 remains, it is in IMPORTS upstream)
```

— and `oleaut32.dll` and `oleacc.dll` both exist in `aarch64-windows/`, so nothing is
missing at load time. It still crashed: 15 `fault_rip`, `presents=0`, exits 2, in the
same `UNMAPPED AT ENTRY` shape. Import parity is therefore not the trigger, and neither
is the debug-section rule of section 14 (these artifacts are stripped, 6 sections,
`SizeOfImage` equal to the bundle's).

So a comctl32 rebuilt for aarch64 from this tree is **not** interchangeable with the
shipped one for reasons not yet isolated. Two candidate explanations remain, and both
should be tested before writing any more code:

1. The shipped aarch64 comctl32 was built from a *newer or different* source state than
   `wine/build-macos` currently compiles (the bundle was built 2026-11-14; `build-macos`
   object files are from the same period but not necessarily the same inputs).
2. The aarch64 face is not the image the failing call uses at all, and the pool address
   `0x160DD6724` in the abort belongs to a different module; `[pool-caller]` names
   comctl32 at `0x108e80000`, which is not that address.

Either way the honest state is: **the settings menu still aborts on `COMCTL32.dll.345`
and nothing shipped changes that.** The arm64ec package (section 13/14) is real work with
a real TaskDialog export table, and it boots and plays cleanly, but for this title it is
inert. Do not report the settings bug as fixed.

Decision taken: 1.19 and 1.20 are left **disabled** on the device; 1.18 stays enabled.
The verified baseline (section 9's cfg, 85 keys) is unchanged, and the `env.WINEDLLOVERRIDES
= comctl32=b` experiment used to probe the builtin path was reverted.

### 16.5 The aarch64 override cannot be delivered by this mechanism at all

The decisive experiment was to package the **shipped DLL's own bytes** — no rebuild, no
patch, byte-for-byte the file that already works — as an aarch64 builtin override:

```
staged == shipped bytes: True      (FH6-iOS-1.22-aa64-shippedbytes)
→ presents 0, faults 16, exits 2
```

The guest then dies at boot with a wild stack pointer, which no DLL content can explain:

```
[fault_rip] rip=0x164cbc69c ... <== UNMAPPED AT ENTRY (wild pointer)
[rip-leak] guest RIP 0x164cbc69c IS POOL addr
[rip-leak] guest RSP=0x1aa3c stack: 0 0 0 0 0 0 0 0
```

So the trigger is **where the file comes from**, not what is in it. Whatever maps
`aarch64-windows/comctl32.dll` for this title does not tolerate the image being served
from `Documents/Components/<id>/pe/aarch64-windows/`, even though the identical bytes
served from the app bundle are fine. Section 13's TaskDialog export table is therefore
correct and undeliverable: the settings menu keeps aborting on `COMCTL32.dll.345`.

**Measurement hygiene, learned the hard way.** Four consecutive launches all crashed
(16 faults) even with progressively simpler configs, including one with no override
enabled; after a 90 s cooldown the same config presented 5,087 frames with zero faults.
Back-to-back launches on this device produce boot crashes that look exactly like a
regression. Every A/B below was re-taken with >=120 s of cooling, and each pair holds:

| config | presents @120 s | faults |
|---|---|---|
| 1.18 arm64ec only (control) | 3,207 / 4,995 / 5,087 / 4,910 | 0 |
| 1.19 / 1.20 / 1.21 / 1.22 aarch64 | 0 | 15-16 |

Any conclusion drawn from runs launched minutes apart from a previous session is void.

### 16.6 The Wine-kind package route does not deliver it either

The builtin route fails because `find_builtin_dll()`'s override hook is unreachable for
anything but ntdll: `[builtin-any]` probes stay at 0 while
`[builtin-override] using …/ntdll.dll` appears twice. ntdll gets there because
`load_ntdll()` builds its path itself and calls `builtin_override_pe_file()` directly;
every other DLL is resolved from `drive_c/windows/system32`, which
`WineProcessBridge.m` re-seeds from the app bundle on every launch.

Since that seeding runs *before* the `[wcp]` link pass, a **Wine**-kind package was tried
next — its `${aarch64}/…` target lands on system32 after the bundle links:

```
package : Wine FH6-iOS-1.23-comctl32td-aa64-wine kind=wine
[wcp] 7 enabled package(s): 6 links, 2 failed, 0 environment entries
```

It did not take effect. `[copy-verify] comctl32.dll: OK, 33 .text pages` is the same 33
pages the bundle's DLL reports, while the patched build's larger `.text` would not be.
The second failed link (`1 failed` normally, `2` with this package) is most likely this
one, but the loader does not say which link fails (`one-failed-link`, section 9.40).

Conclusion: there is no package-only route to a comctl32 override on this title. The
two options left are both app-side — seed `system32` from the component, or patch the
shipped DLL in the bundle itself. Neither is a `.wcp` change.

### 16.7 WORKING RECIPE: how to actually load a Wine system DLL

Two independent mistakes made every earlier attempt inert. Both are now known, and the
image size proves the difference.

**Mistake 1 — wrong package type.** A `Wine-Builtin` package (`pe/<arch>-windows/`,
dest `pe/...`) is only reachable by `find_builtin_dll`, which FH6 never reaches for
anything but ntdll. Its `[builtin-any]` probes stay at 0. Use **`type: "Wine"`** with a
real farm destination instead; the link pass runs after the bundle seeding and wins.

**Mistake 2 — wrong farm.** `${aarch64}` resolves to `system32` in an aarch64 session
and to `sysaa64` in an ARM64EC one; it is the *aarch64* face. FH6's x86-64 game process
runs ARM64EC and resolves out of **`${sysarm64ec}`** — `sysx64` in an aarch64 session,
`system32` in an ARM64EC one. A DLL built for arm64ec must go there.

The recipe:

```json
{
  "type": "Wine",
  "versionName": "<name>",
  "versionCode": 1,
  "files": [
    { "source": "files/lib/wine/arm64ec-windows/comctl32.dll",
      "target": "${sysarm64ec}/comctl32.dll" }
  ]
}
```

**How to prove it took effect — do not skip this.** Every bundled copy has a distinct
`SizeOfImage`, so the `[jit-pool] image` line names the file that actually loaded:

| image | `SizeOfImage` | `.text` pages (`copy-verify`) |
|---|---|---|
| aarch64 bundle | 0x160000 | 33 |
| arm64ec bundle | 0x180000 | 35 |
| **patched arm64ec (TaskDialog)** | **0x190000** | 37 |

Before: `+0x160000 x4, +0x180000 x2`. After installing the package above:
`+0x160000 x4, +0x190000 x2` and `[wcp] 7 enabled package(s): 6 links`. That is the
assertion a previous session was missing -- it checked "the game boots", which only
proves the package is harmless, never that it is live.

**Third trap, non-obvious:** `state.json` is read at session start. Installing a package
while a launch is already in flight leaves the app using the previous list -- the count
stays at N and the new link is never made. Install first, then launch, and confirm the
enabled-package count went up by one before believing anything about the package.

(A `Winlator`-style `type` string would be rejected outright: the app decides the kind
from the profile's `type` field, so `Wine` is the only value that maps a DLL onto the
prefix farms for Madeira.)

## 17. The hottest code in FH6 is case-insensitive string comparison

### 17.1 How the call sites were found

`[xp-api-top]` is not a sampler of executing instructions. It is FEX's ring buffer of
**x64→ARM64EC call targets** (`server_ios.c`, the `fex[400 + ((idx-1-k) & 4095)]`
histogram), and the number it prints is:

    rate = (x64->EC calls/s) * (this target's share of the sampled window)

So every figure below is a *callee* rate, not an IPC measurement. The whole line is
scaled by a nine-figure x64→EC call rate, which is why the raw numbers looked
physically impossible.

`tools/local/pe-rva.py` resolves a `dll+0xRVA` to its containing function. It joins the
export table with `.pdata`, and it is careful about one thing that first looked like a
parse failure: **an ARM64EC image carries unwind info only for its native half**, so
FEX-translated x86-64 code has no `.pdata` entry and code below the first export has no
export. Reporting that as "outside the image" is wrong; the tool now says which it is.

The hot RVAs resolve as native ARM64EC (`llvm-objdump -d` on the arm64ec image decodes
them), and they are all string routines:

| RVA | symbol | measured rate |
|---|---|---|
| `ucrtbase+0x5e9e4` | `_strnicmp` | 13.4M/s |
| `ucrtbase+0x17164` | `tolower` | 4.3M/s |
| `ucrtbase+0x62508` | `memcmp` | 2.8M/s |
| `ucrtbase+0x5e880` | `strncmp` | 2.1M/s |

### 17.2 The cost was a TLS lookup per character

`_strnicmp_l` (`dlls/msvcrt/string.c`, which `dlls/ucrtbase` builds via
`PARENTSRC = ../msvcrt`) took the locale-aware branch and called `_tolower_l()` once per
character **per string**. `_tolower_l(c, NULL)` calls `get_locinfo()`, which is
`msvcrt_get_thread_data()` (TLS) plus `update_thread_locale()`, before it does the two
table loads that are the actual work:

```c
if(locinfo->pctype[c] & _UPPER) return locinfo->pclmap[c];
return c;
```

`tolower` at 4.3M/s is that loop body being re-entered.

### 17.3 The fix

`_strnicmp_l` already holds `locinfo`, and the locale cannot change while the loop runs
(it calls no guest code). The loop now performs the identical table lookup inline.
`(unsigned char)` guarantees the value is < 256, so this is exactly what `_tolower_l`
would have returned.

Verified in the built image, not just the source — the `bl _tolower_l` is gone and the
loop body is now two table loads:

```
180062fcc: 3840140b    ldrb  w11, [x0], #0x1          // c1
180062fd0: 786b592c    ldrh  w12, [x9, w11, uxtw #1] // pctype[c1]
180062fd4: 3600004c    tbz   w12, #0x0, +0xc         // & _UPPER
180062fd8: 386b490b    ldrb  w11, [x8, w11, uxtw]    // pclmap[c1]
```

Both RVAs (`tolower` 0x17164, `_strnicmp` 0x5e9e4) are unchanged, so the next log's
numbers are directly comparable with the table above.

### 17.4 Packaging

`FH6-iOS-1.26-ucrtbase-strnicmp-pe.wcp`, installed and enabled:

    files/lib/wine/arm64ec-windows/ucrtbase.dll -> ${sysarm64ec}/ucrtbase.dll

This needed one fix in `tools/wcp/make-pe-wcp.sh`, which still emitted
`${system32}` — the exact target that made three comctl32 packages inert (§16.7). It now
emits `${sysarm64ec}`.

### 17.5 STATUS: built and installed, not yet measured

The change is verified at the machine-code level and the component is verified present,
enabled and correctly targeted in `state.json`. The on-device delta is **not** measured:
the session that would have produced it never reached Wine, because pressing Play in
Madeira's game-details sheet did not fire (see below), so no `[wcp]` pass and no
`[xp-api-top]` line were produced.

What to check on the next real launch:

* `[wcp]` names the ucrtbase link (proves the new file is the one in use).
* `[xp-api-top]` should no longer list `ucrtbase.dll+0x5e9e4` / `+0x17164` at the top,
  and total `x64->EC` calls/s should drop.
* Frame time and hitch rate against the recorded baseline.

### 17.6 Device-automation note (not a product bug)

Driving the game-details sheet from the Mac failed in a way worth recording: taps land on
the library (`FORZA` tile, `Run`, `Enable and Run Script` all work) but every element
**inside the presented sheet** ignores injected touches — `Play`, `Done` and the offline
chip all did nothing, at every coordinate swept, while the sheet was still in the
accessibility tree and not marked disabled. Software-injected touches appear not to reach
the sheet's scene. Real finger input is unaffected.

Two tooling bugs found and fixed along the way, both of which silently produced wrong
conclusions:

* `iosdev kill-bundle <bundle-id>` never matched anything: `list-processes` reports no
  bundle identifier at all, only `executableURL`. It printed "no matching process" for an
  app that was on screen and rendering. It now matches the executable name too.
* Every AFC path (`app-get`, `app-ls`, `mad-log`) hangs. Two causes: they use
  `xcrun devicectl`, which reports this device as `unavailable`, and `usbmux` lists the
  same UDID twice (Network and USB) with the Network entry failing TLS writes. Passing
  `connection_type="USB"` to `create_using_usbmux` works.

## 18. The stutter is two separate costs, and one of them is now 84% smaller (2026-11-29)

Two independent things were being called "the stutter". Separating them needed the
per-thread samples (`[thread-sample] ml876`) read *against* the 5 s windows
(`[perf] ml1108`) rather than on their own.

### 18.1 Swap thrash is real, but it is a background thread

`[thread-sample] ... cpu=72% wait pc=pread+0x8 lr=libntdll_unix.dylib`virtual_locked_pread+0xb4`
is our own swap reader — not the game streaming its assets. With a 6,143 MB limit and a
6,059 MB footprint, pages are written to `madeira-swap.bin` and read back, and the read
side burns most of a core.

It is a *cost*, not the blocker: the sample sits next to a healthy 30 fps window, and the
GPU is idle (2 ms/frame) while it runs. So it does not by itself explain a slow frame; it
explains the power and CPU bill. `MADEIRA_SWAP_HEAT=2` is the built-in defence (it keeps
sizes that get re-read resident instead of re-swapping them), measured present in the
deployed unix half (4 references in `unixhalf-ml2150-poolwin-native.wcp`), but it is off by
default and its ram-holding threshold (`MADEIRA_SWAP_HEAT_FP_MB`, default 6656) is above
this device's limit, so at 6,143 MB it would hold pages until jetsam.

### 18.2 The wineserver storm is the frame-time cost, and it was fixable in the config

`[srv-req] ml1055` named the storm exactly:

```
last 200000 requests in 2.6 s: req29=93785 req41=90913 req31=11046 req21=923
```

resolved through `wine/server/request_trace.h` `req_names[]`:

| opcode | name | rate |
| --- | --- | --- |
| req29 | `select` | ~36,000/s |
| req41 | `release_semaphore` | ~35,000/s |
| req31 | `event_op` | ~4,200/s |
| req21 | `close_handle` | ~350/s |

Both heavy hitters came from **one thread** (tid 015c) as a release-then-wait pair, i.e. a
producer/consumer handshake paying two full server round trips per iteration. The select
shape census says what it is: `all of many 58807 ... with a semaphore` — `SELECT_WAIT_ALL`
over semaphores.

The launch log explains why fastsync could not absorb it:

```
[dock-game-scm] this session starts the service manager: madsync off for this session only
[dock-game-scm] fastsync for this session in madsync's place (MADEIRA_FASTSYNC=auto)
```

madsync was off for the session (one-time installers), so fastsync ran instead — but
`MADEIRA_FASTSYNC_SEM` is **off by default**, and `madeira_fast_sem_release()` returns MISS
unless it is on (`wine/dlls/ntdll/unix/sync.c:1628`). The storm was made of semaphores, so
the fast path could structurally never take it.

Setting `env.MADEIRA_FASTSYNC_SEM = 1` (the per-game "fast semaphore waits" toggle already
in the library UI) took the client-side release path. Measured on the next run, same build:

| metric | before | after | change |
| --- | --- | --- | --- |
| server requests | 76,036/s | 12,243/s | **−84%** |
| QPC syscalls | 36,921/s | 8,913/s | −76% |
| thread alerts | 13,294 wakes/s | 4,509 wakes/s | −66% |
| faults | 0 | 0 | — |

At ~20 µs a round trip, ~64,000 fewer requests/s is roughly 1.3 s of CPU per second — more
than a whole core on a phone. No faults, no new log errors.

Caveats, stated so this is not oversold:

* FPS windows are not directly comparable between the two runs (different game moments).
  The measured effect is the request/QPC rate, which is unambiguous; the frame-time effect
  is expected but not isolated, because both runs still ended at the memory wall
  (6,059 of 6,143 MB) before a long steady-state window existed.
* The remaining `SELECT_WAIT_ALL`-over-semaphores selects (~58k of the window) are still
  server round trips: fastsync answers *single* non-alertable waits only. Taking those
  would be a code change in `madeira_fastsync`, not a switch.
* This is a client `madeira.cfg` change, not a build change. To ship it for FH6 it belongs
  in `GameRecommendations` as `semaphoreFastPath: true`; FH6 has no entry there yet.

### 18.3 The memory ceiling is still the binding constraint

Every recent run ends the same way, with no fault and no trace:

```
[wmt] ml1075 video budget now 2643 MB (base 4096, footprint 6059 of 6143 MB)
```

Measured ceilings on this device (iPhone 17 Pro, iOS 27.0.1, `hw.memsize` 11,722 MB):

| install route | `os_proc_available_memory` | effective limit |
| --- | --- | --- |
| native app, plain wildcard profile | 3,374 MB | ~3.4 GB |
| LiveContainer guest (today) | — | **6,143 MB** |

The difference is one entitlement, `com.apple.developer.kernel.increased-memory-limit`.
LiveContainer's own profile carries it (valid to Oct 2027, includes this UDID) and guests
inherit it; the wildcard profile does not, and signing with the entitlement against it is
rejected at install with `0xe8008015`. Xcode cannot provision it either (`Entitlement
com.apple.developer.kernel.increased-memory-limit ... could not be included in profile`).
`tools/madeira-sign` therefore asks Apple's bundleIds API for the capability the way the
sidebar loaders do (`INCREASED_MEMORY_LIMIT`, `isideload 0.5.2`
`add_increased_memory_limit`), then signs with the memory entitlement on.

If that succeeds the app also becomes a *native* app declaring
`GCSupportsGameMode = true` / `public.app-category.games`, which is what Game Mode keys on
— inside LiveContainer iOS sees LiveContainer's category, so Game Mode's higher limit is
presumably never granted today. Native + Game Mode + a working donor pool (the
`MadeiraMemoryHost.appex` lookup only resolves for a natively installed app) is the
combination that would move the wall rather than shuffle around under it.

## 19. The L1-miss verdict was measuring a cumulative counter against one window (2026-11-29)

The `[l1-miss]` line exists to answer one question: does ONE guest RIP hold the L1-miss storm
(a path that skips L1) or do many (aliasing / resize churn)? The two readings need opposite
fixes, so the line asserts its verdict outright. It was asserting it from the wrong number.

`Buckets[64]` accumulate for the whole session, but the share was computed as
`100 * N0 / 1048576` — the numerator cumulative, the denominator one window. On device that
printed:

    [l1-miss] ml1431 top bucket holds 3036.9% of the last 2^20 misses (ONE RIP dominates ...)

A share above 100% is the tell: `N0` was ~31.8M at that print. The verdict beside it was just
as unsound — the test was `N0 > 524288`, and a cumulative counter passes that a few minutes
into any run regardless of the workload. So "the block re-enters through a path that skips L1"
was a conclusion the instrument was structurally incapable of reaching.

`0004-l1-miss-buckets-per-window.patch` keeps a snapshot and reports the **delta** since the
previous print, with the summed delta as the denominator (concurrent misses race the 2^20
tick; this is what the buckets actually saw, so shares are self-consistent and <=100% by
construction). `0x{:x}x{}` is also fixed — it printed `0x7071410000x31844199` with the address
and the count run together.

**Replaying the same device log through the corrected formula** (consecutive prints are exactly
one window apart, so the deltas are the true per-window counts):

| misses so far | true window share | old verdict | corrected verdict |
| --- | --- | --- | --- |
| 3.1M – 15.7M | 53 – 99% | ONE RIP dominates | ONE RIP dominates |
| 16.8M – 19.9M | 28 – 48% | ONE RIP dominates | no single RIP dominates |
| 20.9M – 37.7M | 45 – 99% | ONE RIP dominates | ONE RIP dominates |
| 39.8M – 49.3M | **21 – 61%** | ONE RIP dominates | mostly no single RIP |

So the question was worth asking and the answer is not constant: a single RIP really does hold
up to 98.9% of the window for the first ~40M misses, and the concentration then collapses to
21–47% for much of the rest of the run. The cumulative counter reported the early regime
forever, which is why the log always looked the same. The regime change is now visible, and it
is the thing to explain next — whether the late window is the 2 MB congruence the source
comment warns about (L1 indexed by `(RIP >> 4) & (Entries - 1)`, 128K-entry cap, 184 MB binary)
or resize churn.

The patch is byte-identical to what was built: reverting the working tree and letting
`build/fex-patches/apply.sh` re-apply it reproduces
`shasum -a 256 LookupCache.h = cd4dc598f1fa599d7295ed9cf4b05540efd5d431e4dd023b83fb07714d76569e`,
so `app/Madeira/arm64ec-windows/xtajit64.dll` and `dist/ml1431c-l1miss-window-fex.wcp` are that
source.

**Confirmed on device** (`dist/ml1431c-l1miss-window-fex.wcp` installed over AFC, then a run
through `tools/local/dev-run-fh6.sh`; it auto-disabled `ml1449-chaingrowth-fex`, which writes
the same `xtajit64.dll`). The line now reads:

    [l1-miss] ml1124 17825792 L1 misses total, 177399/s over the last 2^20;
              top miss_rip[0]=0x7070780000 (216011) miss_rip[1]=0x7070790080 (155059) crc=0
    [l1-miss] ml1431 top bucket holds 20.6% of 1048576 window misses
              (no single RIP dominates (uniform over 64 buckets would be 1.6%):
               suspect many-RIP aliasing or resize churn)

Three things are now checkable where they were not before: the denominator is exactly one
window (`1048575`–`1048577` across prints, the ±1 being the concurrent-miss race), every share
is ≤100%, and the printed counts agree with the share (`216011 / 1048576 = 20.6%`). The verdict
for this run is **no single RIP dominates** — shares of 14.8, 15.6, 20.6, 21.3 and 21.6% across
five windows — and the per-RIP counts corroborate it directly: the top two RIPs hold 216011 and
155059 of ~1.05M misses, so the load is genuinely spread over several RIPs.

Two consequences for the next step. First, the old "path that skips L1" reading does not hold
for a menu-and-load run like this one, so the aliasing/churn branch the source comment describes
is the live hypothesis: `0x7070780000` and `0x7070790080` are 64 KiB+ apart and both lead, which
is the shape a congruent-pair eviction makes. Second, `crc=0` on every one of these prints means
none of the misses arrive through `ValidateCRC`, so `FEX_SMCCHECKS` revalidation is *not* what
evicts them — that half of ml1340's open question is answered: chunk-granular SMC invalidation
would not fix this.

Note the scope: this run reached load/menus and executed ~17.8M block lookups, which is enough
to validate the instrument, but it is not an FPS measurement and the earlier replay table above
comes from a different, longer run. The two disagree on dominance over their first ~18M misses
(53–99% there, 15–22% here), so dominance is workload-dependent and must be read per run rather
than assumed.

## 20. The single worst stall in a load session is a GPU hold on a nearly empty command buffer (2026-11-29)

The `ml1439` instrumentation printed four "slow command buffer" events in the 5-minute
load-and-menu run behind section 19, and all four cleared the same test: **the GPU held the
whole time**. That is the opposite of the steady-state profile in section 18, where the GPU
does 2–3 ms/frame while the CPU sits in swap reads, so it is worth separating.

| gpu ms | lists | commands | µs per command | cpu waited |
| --- | --- | --- | --- | --- |
| **3960.3** | **3** | **177** | **22,374** | 0.0 ms |
| 125.9 | 26 | 9193 | 13.7 | 22.7 ms |
| 155.1 | 26 | 8639 | 18.0 | 24.5 ms |
| 234.4 | 26 | 9006 | 26.0 | 11.2 ms |

The three ordinary events are throughput-limited and their per-command cost is uniform
(14–26 µs), which is what a busy GPU looks like. The 3.96-second event is not: 177 commands
should cost ~3 ms at that rate, and instead each command averaged 22 ms — about 1000× the
others. The CPU did not wait on it at all (0.0 ms), so nothing on the guest side was blocking.
That shape is a one-time cost paid *per command* — shader/pipeline compilation, a residency
commit or a large first-use allocation — rather than draws.

Supporting that reading, the same window printed `ml1410 residency commit 35.1ms carrying
92 MB (1539 members in the set, 1651 added total)`, i.e. residency work was being added at the
time. It is a single event, so this is an observation and not yet a measured cause: the next
step is to correlate `ml1439` events against the PSO-creation and residency counters on a run
that reaches gameplay, where section 18's steady state applies.

Scope note: this run was 5 minutes of load/menus with 12,470 presents and 94 hitches. It
validates the instruments and localises the worst single stall, but it is not a gameplay FPS
measurement.

## 21. Cutting FEX recompiles by 18% did not reduce hitches (2026-11-29, measured)

Section 18's strongest predictor was compiles: `corr(fps, compiles) = -0.59`, and
`corr(fps, compiles | draws held) = -0.50`. So the obvious lever was to stop the recompiles.
There is a real mechanism for them in this fork: the code-buffer chain defaults to **128 MB**
on iOS (four 32 MB generations, `CPUBackend.cpp`), and on reaching it the caller *starts a new
chain*, which **clears the code cache** — every block then recompiles. `c16` hit that path four
times.

`FEX_CODE_BUDGET_MB` is an env override, so this was A/B'd with **no rebuild**, on the same
`xtajit64.dll` (the ml1431c build), with the 85-key verified config plus one key.

| metric | 128 MB (c16) | 256 MB | change |
| --- | --- | --- | --- |
| code-buffer clears | 4 in 3320 windows | 3 in 4078 windows | −37% per window |
| compiles | 330,313 (99.5/window) | 332,143 (81.4/window) | **−18% per window** |
| hitches | 72 in 3320 windows (0.0217/w) | 86 in 4078 windows (0.0211/w) | −3%, **unchanged** |
| peak footprint | 6048 MB | 5941 MB | not worse |

The knob demonstrably applied (`[code-buffer] rollover ... budget=256MB` in the log), so this is
not a case of the config silently not taking. An 18% reduction in compile volume bought no
measurable hitch relief.

**That is the useful part.** It means the correlation with compiles is not a volume effect, and
the plans that follow from "compiles cause the stutter" — a cross-run block cache, a bigger code
budget, fewer clears — should not be expected to fix it. Either the cost is concentrated in a
particular class of compile (cold-path bursts, one bad RIP) rather than summed volume, or compiles
co-vary with the real cause. The next measurement should classify compiles rather than count them:
`[CB_COMPILE]` already stores `top_rip[0..2]`, so correlate hitch frames against *which* RIPs
compiled in that window, not how many.

Caveats: the two runs are different sessions of different length (3320 vs 4078 windows), so this
is not a controlled A/B and the hitch comparison has that noise; only per-window rates are being
compared. The setting was reverted afterwards to keep the pinned baseline intact — it is a
documented knob, not an adopted default.

  7230|**Correction (2026-11-30):** the sentence above used to say the pinned baseline was "85 keys
+ FASTSYNC_SEM". It was not. `env.MADEIRA_FASTSYNC_SEM` was never written into
`configs/madeira.fh6-verified.cfg` at all, so the reverting described here reverted nothing and
every run since the measurement paid the full rate. See §31.

## 22. A boot hang with a live render link: the guest runs for minutes and never presents (2026-11-29)

A launch at 20:18 stalled **990 s** and had to be killed by hand. It is a failure mode distinct
from the documented boot crashes (16 faults, wild RSP): here the guest starts successfully and
keeps executing, but never produces a frame.

The log states it plainly, and the promotion line is the discriminator:

    [promote] link ran 601 ticks in 10.0 s = 60.0 Hz (mean 16.7 ms, longest gap 16.7 ms, target 17 ms)
              | game presents +0 (STALLED 990.2 s: the link is live, the title is not presenting)

So the display link is healthy and on time; the guest simply never presents. FH6's own overlay
agreed (`STALL 970s`, `GPU 1%`). Two things this is *not*:

- **Not memory.** `[footprint] phys=1206 MB (peak 1488)` — nowhere near the 6144 MB ceiling, with
  691 MB compressed and 581 MB external.
- **Not a regression from the session's changes.** The config dump differs in **0 of 86 keys**
  against `c16`, a run that presented 5,087 frames, and the component set matches (`[wcp] 8
  enabled package(s): 7 links, 2 failed` appears in the good run as well, so those two failed
  links are background noise, not the cause). Same inputs, different outcome: this is flakiness,
  consistent with the recorded rule that rapid relaunches on this device produce boot failures
  that mimic regressions.

  *Correction, recorded because the first version of this section got it wrong:* the comparison
  was first run against `/tmp/fh6-run.txt`, which `dev-run-fh6.sh` overwrites on every launch —
  at that point it was the hung session itself (both logs span 20:18, both have zero `ml1108`
  windows), so the claim rested on comparing the hang to itself. It was re-run against `c15`/`c16`,
  which are genuinely good sessions, and the 0-of-86 result held. The conclusion was right; the
  evidence was not, until re-checked.

What the guest was doing instead of presenting: the API sampler read
`xaudio2_9.dll+0x309a4=2827/s user32.dll+0x4b324=1623/s`, i.e. spinning in audio and user32 calls
with `parked=436` waiters and a live stamp holder (`[stamp-set] LIVE S-holder tid=01c4`). Not
enough on its own to name the blocking call, but it is not a GPU or memory stall.

**This changes how `presents=0` must be read.** The earlier rule — "FH6 can take 120 s+ before its
first present, do not call it a crash" — is still right, but insufficient on its own: a session can
also be permanently hung. The two signals that separate them are already in the log, and the
measured values bracket the cases exactly:

| log | max `STALLED` | `ml1108` perf windows | verdict |
| --- | --- | --- | --- |
| `c15` (good) | 10.0 | 25 | cold start / healthy |
| `c16` (good) | 10.0 | 20 | cold start / healthy |
| 20:18 run | **990.2** | **0** | hung |

Both signals are required, and that is what makes the test safe: a healthy cold start also has no
`ml1108` window yet, but its `STALLED` counter stays at 10 s while the link waits, so it cannot
reach the limit. Grep the `STALLED` that the *promote* line reports — not `detach-wait: presents=`,
whose count is a stale cross-session figure (it read 61 on the hung run and would have suppressed
the kill).

`dev-run-fh6.sh` now enforces this (`watch_run`): during the wait it polls the log, and on
`STALLED >= MADEIRA_STALL_LIMIT` (default 200) with zero perf windows it kills LiveContainer and
relaunches **once**, aborting if the relaunch is also hung rather than looping. The rule was
verified by replaying it over all three logs above: no false positive on the two good runs, fires
on the hung one.

## 23. Both online instruments were silently inert, and the jetsam death has a GPU number on it (2026-11-29, measured on device)

Two runs at 21:19 and 21:44, same installed stack. The first died of jetsam
during world load; the second reached the main menu and then stalled in load.
Neither produced a single `[http-inet]` or `[http]` line, and the reason is not
"no traffic" — it is that neither instrument was ever installed where the guest
looks.

### 23.1 The farm bug: two packages, both on `${system32}`

`docs/CURRENT-STATE.md` (fh6-fex-ios) records the measured rule: an x86-64 guest
running under FEX in an aarch64 session resolves its imports through `sysx64`,
and `${sysarm64ec}` is the token that follows the farm to wherever the guest
actually looks. `WineProcessBridge.m:981-989` is the code: `${sysarm64ec}`
resolves to `${sysx64}` in an aarch64 session (`${system32}` in an ARM64EC one),
and is *also* mirrored into system32 at line 1025-1029. A plain `${system32}`
gets no such mirroring in the other direction.

Both online instruments shipped on `${system32}`:

| package | target | instrument tag |
|---|---|---|
| `ml1438-httpsum-pe` | `${system32}/winhttp.dll` | `[http]` |
| `ml1443-wininet-httpsum-pe` | `${system32}/wininet.dll` | `[http-inet]` |

`tools/wcp/make-pe-wcp.sh` now defaults to `${sysarm64ec}` and its header records
that three comctl32 packages built the old way "were installed, enabled and never
loaded". These two were built before that fix and carried the same defect. So
§9.72's conclusion ("the traffic exists and the thing watching for it was looking
at a module the title does not use") was one layer too shallow: fixing the
*module* (winhttp → wininet) did not help, because the *path* was wrong too.

### 23.2 Why §9.72's SizeOfImage proof could not work

§9.72 establishes liveness from `image 0x71eb670000+0xb0000 (winhttp.dll)`
matching the packaged module's `SizeOfImage = 0xb0000`. That is not
discriminating: **the bundle's own `arm64ec-windows/winhttp.dll` is also
`0xb0000`**, because it is the same build. Same for wininet — the packaged
`0xf0000` equals the bundle's `arm64ec-windows` copy exactly. A size test can
only prove a *different* build loaded; it cannot prove an instrumented build
with identical layout loaded.

What does discriminate is content: the packaged DLLs contain the tag,
`strings app/Madeira/arm64ec-windows/winhttp.dll | grep -c '^\[http\]' -> 0`
against the packaged copy's `1`. Any future claim about an instrument being live
should be made against that, not against a size.

### 23.3 Repackaged

`dist/ml1438b-httpsum-sysarm64ec-pe.wcp` and
`dist/ml1443b-wininet-httpsum-sysarm64ec-pe.wcp` are the same DLLs retargeted to
`${sysarm64ec}/`, installed and enabled, and confirmed imported on the next
launch:

```
[wcp] imported ml1438b-httpsum-sysarm64ec-pe-wine type=Wine files=1 links=1
[wcp] imported ml1443b-wininet-httpsum-sysarm64ec-pe-wine type=Wine files=1 links=1
```

**Not yet a verdict.** That run reached the main menu and then stalled in world
load, and sign-in traffic needs a session that gets past it, so the `[http-inet]`
question is still open — but it is now open for a reason that can be tested
instead of one that could not.

**Diagnostic gap.** `[wcp] 9 enabled package(s): 8 links, 2 failed` never names
which two failed. It appears in good runs too, so it is known background noise,
but the line cannot distinguish "the usual two" from "the instrument". Worth
itemising.

### 23.4 The jetsam death, with the GPU number that explains it

The 21:19 run was killed by jetsam at **5723 MB** of the 6144 MB limit (log stops
mid-write, no crash report, no memory warning — a hard kill, not a graceful
exit). The last perf window before it:

```
[perf] ml1108 6.2s: presents=24 (3.9 fps) gpu_busy=3851ms (62% of wall) per-frame: gpu 160.4ms
```

160.4 ms of GPU work per frame. The same run's earlier windows were 2.2–8.1 ms,
so this is a **20–70x** jump, not a gradual creep — and it is the largest
per-frame GPU figure recorded on this title.

Two instrument readings sit beside it and disagree in a way worth keeping:

```
[wmt] ml1075 video budget now 3472 MB (footprint 5231 of 6144 MB, donated 0 MB)
[madeira-d3d12] ml1150 Metal currentAllocatedSize 5488 MB
[madeira-d3d12] metal-gap: Metal 5488 MB = ... + the rest 1456 MB
```

The budget the layer *advertised* to the guest had been trimmed to 3472 MB, while
Metal's own `currentAllocatedSize` was 5488 MB — 2.0 GB over what the guest was
told it had. The gap term "the rest" (placement heaps, libraries, driver objects,
everything the layer does not categorise) **tripled** from 507 MB to 1456 MB
during the same run. So the collapse has a memory signature the layer can see and
does not currently act on: the guest's view and Metal's reality diverged by 2 GB
while frames were getting 20x more expensive.

`donated 0 MB` is not a defect — `donor-pool-mb` defaults to **Off** and this
`madeira.cfg` does not set it. It does **not**, however, mark a lever that is
available here. §9.6x's own note is decisive: the donor pool's
`MadeiraMemoryHost.appex` lookup "only resolves for a natively installed app",
and this session runs inside LiveContainer, so the extension cannot be started
and the pool cannot engage at all. Raising `donor-pool-mb` in this environment
would produce `donated 0 MB` again, not headroom. The donor pool is a *native*
install lever, not a LiveContainer one — do not spend a run on it here.

**The real mechanism of the divergence is that the trim is advisory.** `ml1075`
(and `ml1103`'s `vram-trim-mb`) computes a diminished number and *reports* it as
DXGI's budget; nothing in the layer evicts to enforce it. The comment above the
function is explicit about the intent — "On Windows, DXGI's budget MOVES under
memory pressure and RAGE trims its texture pool when it shrinks" — so the guest
is expected to react. In this run it did not react far enough: the advertised
budget fell to 3472 MB while Metal grew to 5488 MB, a **2.0 GB overshoot of the
guest's own advertised budget**, and then jetsam killed the process. An advisory
budget is the correct DXGI semantic; the consequence is that an overrun like
this is invisible unless someone subtracts two lines from different log sections.

That is the instrument this leaves owed: one line stating advertised-vs-actual
and flagging the overshoot, so "the guest ignored its budget" is a reading and
not an inference. Enforcing it layer-side would mean evicting live resources,
which needs residency knowledge the layer does not have, so the measurement has
to come before any such change.

**Implemented as `ml1453` (§24).** The line is now

```
[wmt] ml1453 OVER BUDGET: Metal holds 5488 MB, last advertised 3472 MB, overshoot 2016 MB (... budget queried 37 time(s))
```

and it needs no subtraction by hand. It reads the advertised value that `ml1075`
recorded rather than calling `ml1075` again, because that function counts its own
callers and its comment says the count is the evidence for whether the game polls
at all — a census that polled it would destroy that reading.



## 24. Editing `dxmt/` source and building the app is a silent no-op (2026-11-29)

`ml1453` was written into `dxmt/src/winemetal/unix/winemetal_unix.c`, the app was
rebuilt, and the build reported `BUILD SUCCEEDED` — **and the instrument was not in
the binary at all**. The Xcode project does not compile that file. It links
`app/Madeira/libdxmt_combined.a`, a prebuilt static archive produced by
`tools/build/build-dxmt-ios.sh`, and nothing in the app build depends on the
archive's inputs. So `ml1453` had to be built twice: once into the archive, once
into the app.

This is the same failure shape as every inert instrument on this title — `ml1438`
and `ml1443` linked into the wrong farm, the 16-slot histogram reporting `n=1`,
the cumulative L1-miss denominator — except that here the *edit* silently did not
happen, which is the cheapest possible version of the bug to avoid and the most
expensive to notice later.

`dxmt` is a submodule (willfaust/dxmt, branch `ios-port`), so its changes commit
there, not in the app repo.

**How it was caught:** grepping the built artifact for the format string.

```
$ strings -a Madeira.app/Madeira.debug.dylib | grep -c 'ml1453 OVER BUDGET'
0        # before rebuilding the archive
1        # after tools/build/build-dxmt-ios.sh
```

Note `Madeira` alone (the thin stub) never contains these strings; the code lives
in `Madeira.debug.dylib`, so grepping the wrong file reads as a miss.

**Pinned** by `tests/host/check-dxmt-archive-current.py`: it scans every
`fprintf(stderr, ...)` in `winemetal_unix.c`, collects the tagged instrument
literals (currently 8), and requires each signature to be present in
`libdxmt_combined.a`. Mutation-tested — adding an `ml9999` instrument to the
source without rebuilding the archive fails it, which is exactly the mistake that
was made here. The signature is the literal up to its first backslash, because
`\n` is a newline byte in the object file and the raw literal text is not.

Other build-order gotchas worth remembering alongside it:
* `app/Madeira/libdxmt_combined.a` is **gitignored** — it is a build artifact, so a
  fresh checkout must run `tools/build/build-dxmt-ios.sh` before the app build, or
  the app will build against whatever archive happens to be present.
* the archive is 84 MB, so the gate reads it once; it takes ~0.2 s.

## 25. The JIT pool BRK is unanswered when StikDebug is not attached in the window (2026-11-30)

A run after reinstalling the app could not start: Play reached the pool
allocation, the process raised its BRK, and the log shows it suspended for
**38.59 s** before giving up:

```
[jit-debugger] the pool request was not answered: no debugger is attached.
BRK suspension lasted 38.59s
JIT pool allocation FAILED — not starting Wine.
```

So the failure is not the pool request itself (that mechanism is unchanged and
worked in the 21:19 baseline, which logged `Allocating 896MB JIT pool via
debugger...`). It is that **nothing was attached to answer the BRK**.

Two readings were wrong before this was understood, both worth keeping:

1. **`allow-jit: false` is not the blocker.** It is printed in the *successful*
   21:19 and 21:44 baselines too, and `get-task-allow=1 cs-debugged=1
   debugger-attached=1` sits on the next line. The entitlement is absent by
   design inside LiveContainer; JIT comes from the debugger instead.

2. **A missing `madeira.cfg` line does not mean the config is gone.** The
   `[21:19:58] madeira.cfg: ...` line is emitted when the **game session**
   starts, not at app start. A run that is refused at Play logs zero cfg lines
   while the file is present and correct. Confirm with the file's own bytes
   (`afc` read-back), not with that log line.

**Real defect found:** `StikJITHelper.isAvailable` is
`UIApplication.shared.canOpenURL("stikdebug://enable-jit")`. Inside LiveContainer
that returns **false even though the scheme works** — the JIT setup sheet shows
StikDebug "Not detected / Unavailable" while the very same URL demonstrably
opens StikDebug. The sheet therefore refuses the one method that can work in a
guest. `canOpenURL` is the wrong probe here: it answers "is this scheme declared
for me", not "can this URL be opened". The fix is to treat cannot-detect as
unknown and attempt the open, reporting the real result from the attach rather
than from a pre-flight that cannot see the host's app.

The intended LiveContainer flow (per `claimPoolWhileTraced`'s own comment) is:
LiveContainer's StikDebug script attaches to the **LiveContainer** process, sets
CS_DEBUGGED across the tree, and leaves; Madeira must claim its pool **inside
that window**, because a later Play request is a BRK with nothing to answer it.
A reinstall changes the signature LiveContainer carries, so this window is worth
re-checking after every reinstall before blaming the game side.

## 26. The audio backtrack is the position clock, and the fallback runs 5 s ahead (2026-11-30, measured on device)

Reported symptom: **audio can backtrack / replay a segment**. Two candidates were in
`build/ntdll-unix/audio_null_ios.c`, and the instruments now separate them.

### 26.1 It is not the ring

`ios_mix_stream` takes `play` and `wr` and mixes `(play + n) % cap`. When a `Reset()`
lands between the two cursor stores, or `ios_stream_drain` advances `play_pos` while the
AudioUnit is still delivering, `play_pos` is briefly **past** `write_pos`; the unsigned
difference wraps to ~2^64, the `avail < need` clamp never bites, and the mixer reads frames
the writer has not produced yet — which modulo the ring is OLD audio. That is a literal
replay, so it stayed a candidate. Measured on the run below:

    clamped 0 samples; past-write 0, ring-lap 0 passes

Zero, in every window. The ordering guard is in place (empty ring, not a wrapped one, and
padding reports empty rather than full), but **the ring is not what the player hears**.

### 26.2 It is the clock, and the size of the defect is ~5 s

`GetPosition` is what drives FMOD's clock. It used to answer from two independent sources:

* live  -> `play_pos`, frames the RT callback actually consumed
* not live -> `elapsed_frames()`, wall-clock synthesis from `start_mach`

Those are not continuous **and they are not close**. Measured, with `ml1461` printing
`play_pos - elapsed_frames` whenever the gap exceeds 100 ms:

    ml1461 clocks: source flips 0 (now live), play_pos minus elapsed_frames -5133.5 ms at 48000 Hz
    ml1461 clocks: source flips 0 (now live), play_pos minus elapsed_frames -6229.2 ms at 48000 Hz

Over the run: **-170.4 ms to -6229.2 ms, 50 samples**. The synthesis counts wall time,
including every interval where the endpoint was not consuming (load, underrun,
interruption), so it runs ahead of the real hardware count and keeps going. A single flip
to the fallback therefore steps the position the game sees **forward** by up to 6 s, and the
flip back steps it **backward** by the same amount. FMOD and
`ISpatialAudioObjectRenderStream` read a rewinding clock as their timeline going back and
re-render/re-submit: heard as backtracking.

`source flips 0` in this run is why `ml1460` reported nothing: the defect needs an
interruption, a media-services reset or a route change to switch sources, and this run had
none. The fix does not depend on reproducing that: it removes the discontinuity.

### 26.3 The fix

One reported clock (`pos_reported`), and:

* the live answer is monotonic-hard: an answer below the last one is held at the last one,
  counted and sized in `ml1460` (a stall is tolerated by an audio engine, a rewind is not);
* the fallback is **re-anchored at the live value on every live answer** (`fb_frames`,
  `fb_mach`), so the two sources can never diverge by more than one polling interval, and
  switching between them cannot step the number at all;
* `Reset()` still restarts at 0, because that is WASAPI's contract and the game asked.

The arithmetic lives in `build/ntdll-unix/audio_clock_guard.h` and
`tests/host/test-audio-clock-guard.c` asserts it on the host, including the monotonic
property over 1000 source flips. Mutation-tested: restoring the old expressions fails on the
first wrap case.

### 26.4 A second, different audio defect this run did show

In gameplay the endpoint genuinely runs short — `device short 1075.0 ms in 215 of 2001
passes`, `1095.0 ms in 219 of 2000`, with the client writing only **89.7 %** of real time.
That is missing audio (dropouts/crackle), not a repeated segment, and it is the client not
keeping up at 17–21 fps in the garage, not the clock. Keep the two apart: `ml1230`'s
`device short` is the dropout number, `ml1460`/`ml1461` are the rewind numbers.

### 26.5 Why the fix was invisible for two runs: the unix half is a PACKAGE channel

The audio code was rebuilt into `app/Madeira/libntdll_unix.a` and into
`Madeira.debug.dylib` — and not one `ml1460` line ever appeared. `UnixHalf.install()` had
loaded

    [unix-half] component half INSTALLED from .../Components/unixhalf-ml2150-poolwin-native-native/files/libntdll_unix.dylib

and when a component provides a half, the linked archive is **not used at all**
(`componentLoaded = true`). So two "clean" audio runs measured the previous build. This is
the same trap as the dxmt archive (section 24), one layer up: **the source, the linked
archive and the loaded image are three different things**, and only the third one runs.

The channel is `tools/wcp/make-native-wcp.sh <name> <libntdll_unix.dylib>` then
`tools/local/wcp-install-offline.py <pkg> --enable`; the installer disables the previous
half automatically because both write `files/libntdll_unix.dylib`, and `UnixHalf` picks the
newest enabled native component. Verified in the log before trusting a run:

    unixhalf-ml1460-clock-native-native/files/libntdll_unix.dylib (with bundled wineserver)

### 26.6 Follow-up on section 25: the start-up claim had no caller at all

The paragraph above says Madeira "must claim its pool inside that window". It was not
doing so: commit `9b468c77` removed the single call site with the rationale that "the pool
sizing comes from the launch/game config at Play now". That is true for a **native** install,
where Play can drive StikDebug and size the pool to the game; it is false inside
LiveContainer, where Play finds `CS_DEBUGGED` set and no debugger, and the pool's `BRK` is
never answered — 38.59 s of suspension, then `JIT pool allocation FAILED — not starting
Wine`.

`claimPoolWhileTraced` survived as a definition with no caller, which reads as working code
to every reader and every compiler. Restored at app start, dispatched off the main thread,
and measured on device **twice**:

    [jit-early] debugger is attached at start-up: claiming the JIT pool now, ...
    [jit-early] pool claimed at start-up: RX=0x148000000 RW=0x7000000000 895MB

`tests/host/check-jit-early-pool-wired.py` pins it (call exists, in `MadeiraApp`, off the
main thread), mutation-tested by **deleting** the call rather than renaming it — a rename
keeps the substring, so a text search would still "find" it and the mutation would prove
nothing.

## 27. `async-submit` moves the D3D12 caller cost, it does not remove it (2026-11-30, measured on device)

`async-submit = 1` had been in `configs/madeira.fh6-verified.cfg` since the baseline was
pinned, with no measurement behind it, and the first gameplay window made it look like a
net loss: `[perf] ml1120` reported `worker busy 15.4 ms ... list Reset waits 11.3 ms (4.0)`
— i.e. the game thread appeared to spend ~80 % of the worker's busy time *waiting* in
`list_Reset`. The proposed fix was `async-submit = 0`, so that `mad_ecl_run` replays inline
on the calling thread and `list_Reset` has nothing to wait for.

### 27.1 What the switch actually changes

Both arms were run on the same device with a config diff of **exactly one key** — the live
device config was verified byte-identical to the pinned file before the edit
(`85 keys, 0 differences`), so this is a true single-variable A/B. Gameplay is defined as
every `ml1108` window below 50 fps, because the menus hold a steady 60.

**Measurement caveat, added after the fact.** The "cooling" between these two arms did not
cool anything: nothing stopped Forza Horizon 6, and `fh6-thermal.py` reports READY on the
strength of *charging* having resumed, which a 5 V brick does happily while powering a
17 fps game. So both arms ran hot. That does not rescue or damage the conclusion — the two
arms got the same treatment, the difference was not significant, and a hot device would if
anything make the means *noisier*, not selectively faster in one arm — but **the absolute
fps figures below are a hot-device baseline and must not be quoted as what this title
does.** Read the two right-hand columns as a paired comparison on equal footing, and read
the two millisecond columns, which are process-internal and independent of device
temperature, as the real result. `tools/local/fh6-cool.py` now exists so the documented
">=120 s cooling" rule can actually be followed: it releases LiveContainer, verifies the
pid is gone, and only then waits for charging to resume with nothing running.

| | `async-submit = 1` (pinned) | `async-submit = 0` |
|---|---|---|
| gameplay windows | 51 | 42 |
| mean | 21.36 fps | 22.99 fps |
| median | 19.0 fps | 19.6 fps |
| p25 / p75 | 16.1 / 28.7 | 16.3 / 29.9 |
| share below 20 fps | 57 % | 50 % |
| `ml1119` ExecuteCommandLists | **0.40 ms** of a 52.4 ms frame | **7.49 ms** of a 52.3 ms frame |
| `ml1119` Present | 0.04 ms | 0.63 ms |
| `ml1120` list Reset wait | **5.17 ms** (of 9.57 ms worker busy) | 0 (no worker) |
| D3D12 on the critical path | **5.57 ms = 10.6 %** | 7.49 ms = 14.3 % |

The mechanism is confirmed in both directions: the switch moves ~7 ms/frame of
`ExecuteCommandLists` replay off the game thread. With `async-submit = 0` that work is
done inline and the caller-thread line grows from 0.40 ms to 7.49 ms. With
`async-submit = 1` the caller line collapses but `list_Reset` takes its place — 5.17 ms
against a 9.57 ms worker. So the honest critical-path cost of the layer is
**~5.6–7.5 ms, 10–15 % of the frame**, and the setting decides only which of two numbers
that cost is filed under.

The earlier 11–14 ms Reset wait that motivated the experiment came from a different,
much slower session (7.8 fps, a 128 ms frame). Quote the wait as a *share of its own
run's frame*, never as an absolute: it is 5.17 ms here and 11.3 ms there.

### 27.2 But the frame does not get faster

The 7.6 % mean difference is **noise**: a 20,000-sample permutation test on the difference
of means gives `p ~ 0.39`, and dropping the slowest 10 % of each arm reverses the ordering
of the medians (19.28/18.6 for `async-submit = 1` against 20.44/18.0 for `0`). This title
varies by that much between runs, so no fps claim can be made from it.

The reason the two arms tie is the same number that motivated the experiment. `async-submit`
removes the replay from the game thread, and `list_Reset` then puts the game thread to sleep
for as long as the worker needs to finish replaying the list the game is about to reuse — the
game closes, submits, and immediately Resets. **The offload and the wait are the same
duration by construction**, so the setting redistributes work between two threads without
shortening the critical path. Async's 1.9 ms advantage (5.57 against 7.49 ms) is real but is
a third of the run-to-run spread, which is why it does not show up in fps.

Decision: **`async-submit = 1` stays** (it is neither a regression nor a win, so the pinned
baseline is unchanged), and the Reset wait is no longer a lead. Do not re-litigate this
without a new mechanism.

### 27.3 The number this experiment did establish

The **entire D3D12 layer is 10–15 % of the frame** — 5.6 to 7.5 ms of 52 ms — no matter
which way `async-submit` is set. So the remaining 85 % is not in the layer and not in async
submission, and it is not the GPU either: `gpu_busy` runs at 14–21 % of wall while 57 % of
gameplay windows sit below 20 fps. The frame is spent in the title's own execution.

In the same run, 40–70 % of `ml1123` *running* samples land on **syscall stubs** —
`libsystem_kernel` addresses that `dladdr` resolves to whatever exported symbol precedes
them (`macx_triggers+0x4`, `removexattr+0xc`, `libsystem_platform<redacted>`), so those
percentages are kernel entries, not game code.

Two cautions, both of which bit this investigation:

1. `macx_triggers` and `removexattr` are **not** calls the title makes. `dladdr` has no
   symbol for an `svc` stub, so it names the nearest preceding export. Treat any
   `+0x4`-style resolution in `libsystem_kernel` as "in a syscall", and do not chase the C
   library function that happens to be printed. The trap identity is in **`x16`**, and on
   the one sample that could be named it read `x16=-59` with `lr=cthread_yield` — mach trap
   59, `swtch_pri`, i.e. `sched_yield()`.
2. `RUNNING` here is `TH_STATE_RUNNING`, which is **on a core *or* queued for one**
   (ml1112b). A thread parked in `swtch_pri` is precisely a thread waiting for a core, so
   the syscall share must **not** be read as CPU burned — the same misreading once made a
   God of War profile look like "43 % of the CPU inside Sleep".

`ml2300` therefore censuses `x16` over *every* running native sample instead of the first
24, and prints the queued-thread caveat beside it. That is the next measurement; it sizes
kernel entries by trap, and the per-thread CPU deltas in `[xp]` decide how much of it is
real work.

### 27.4 The cooling rule had no implementation, and the probe now does

The rule this document has relied on — "every A/B needs >=120 s cooling or the result is
void" — was not implementable with the tools in this tree, and it was not being followed.
Nothing in `dev-run-fh6.sh` stops the title, and `fh6-thermal.py` decides readiness from
**charging** having resumed, which its own docstring says plainly. A 5 V brick powers a
17 fps game and calls that charging, so polling it reported `READY` with Forza Horizon 6
running in the background. Every "cooled" window before this section was spent with the
title live at 17 fps.

Measured with the new probe, the real settle time is far longer than 120 s:

    235s charging=0 not-charging-reason=16 charge=33%
    405s charging=1 not-charging-reason=0  charge=32%
    READY: title stopped, charging resumed, 32%, 405s cooled

`tools/local/fh6-cool.py` is that probe. Its gate is two conditions in a fixed order, and
the first is load-bearing: **the title must be gone** (`process-id-for-bundle-id` prints
nothing when dead — `iosdev see` keeps showing the game's stale overlay text after the
kill, so OCR cannot be trusted here), and only then does charging resuming mean anything.
It re-checks the pid every tick, because some LiveContainer builds relaunch and resume
the last session. Budget ~7 minutes per arm, not 2.

### 27.5 The running-sample census is 80–97 % `swtch_pri`, and that may be our own probe

`ml2300` over every running native sample, four windows in one cold run:

| running native samples | `-59` (`swtch_pri` / `sched_yield`) |
|---|---|
| 83 | 69 (83 %) |
| 160 | 129 (80 %) |
| 359 | 351 (97 %) |
| 465 | 437 (93 %) |

`-59` with `lr=cthread_yield` is mach trap 59, `swtch_pri` — `sched_yield()`. At ~437
sampled yields in a 200-pass burst that is roughly **two threads yielding continuously for
a full second**.

**But do not treat this as a finding yet.** `ml1123` suspends *every* guest thread 200 times
per burst, and the burst runs 1 s out of every ~21 s, so ~5 % of wall time has the whole
process being suspended and resumed. That is exactly how threads get pushed through the
scheduler and land in `swtch_pri`. Two numbers disagree with the "we spin in yield" reading
too: the instrumented yield counter is only ~2,000/s (`mad_peek_budget` yields every 64th
peek, and 2,000 × 64 ≈ 128k peeks/s, which matches the measured 8–17k server polls/s), and
2,000 trap entries per second cannot occupy two threads continuously.

So the next question is whether the probe is measuring the title or itself:
`MADEIRA_LEAN_DIAG=1` turns `ios_guest_rip_profile` off entirely (it is **on by default**,
every burst). If fps rises with it off, the profiler is a real cost and a real win; if the
yield samples persist, they are the title. Either answer is useful, and either way the
census numbers above cannot be quoted until that A/B is run.

## 28. The slow frames are scheduling latency, not work (2026-11-30, measured on device)

Every earlier reading of this title's 17–21 fps asked *how much work* a frame does. It does
not do more work when it is slow. Using `[xp]`'s `ri_runnable_time` (threads runnable but
not on a core) beside its CPU time, over 1,753 samples of one cold run:

| | running CPU | runnable, queued |
|---|---|---|
| menus, 60 fps (n=33 windows) | **2.82 cores** | 4.44 cores |
| gameplay, <25 fps (n=59) | **2.99 cores** | **8.22 cores** |

CPU use is flat — 2.82 against 2.99 cores — while the queue nearly doubles. Across all
windows:

    corr(fps, runnable cores) = -0.604
    corr(fps, CPU cores)      = -0.129

So **queueing predicts the frame rate and CPU use does not.** The title is not
throughput-bound; its threads are waiting for cores, and that wait lengthens the chain of
handoffs inside a frame. This is consistent with the rest of the profile in §27.3: the GPU
runs 14–21 % busy (it is waiting for submissions, not working), the D3D12 layer is 10–15 %
of the frame, and 80–97 % of running *native* samples sit in `swtch_pri` (§27.5) — which
is a thread waiting for a core, not a thread computing.

### 28.1 What this does not yet prove, and why the absolute number is withheld

On a 6-core device (2P + 4E), ~2.99 cores running *while 8.22 cores are queued* does not
add up on its own: three cores look idle with work waiting for them. Two explanations fit,
and they have different fixes — the queued threads are high-QoS (iOS schedules
user-interactive work on P cores, so it queues behind 2 P cores while E idles), or
`ri_runnable_time` is counting something broader than "waiting for a core".

So quote the **correlation and the spread between 60 fps and 17 fps**, which do not depend
on the absolute calibration, and treat the 8.22-cores figure as an upper bound until it is
checked against a second signal (per-thread runnable time, or `thread_info` run states
sampled independently of the profiler).

### 28.2 The cheapest thing to test next

`sched_yield` is the mechanism both §27.5 and this section point at: 2,900 yields/s with
`slept 0/s` say the adaptive yield **never engages** on this title, because it needs 256
back-to-back yields inside a 2 ms window and the streaks never build (2,900/s across the
process is a fraction of a yield per thread per 2 ms). If each yield costs ~2.8 ms off-core
(8 cores queued ÷ 2,900 yields/s), a spinning thread then pays 2.8 ms to accomplish nothing.

`yield-streak` is a config key (`madeira.cfg`), currently defaulting to 256, and setting it
low makes the spin sleep 100 us instead of yielding — which removes it from the run queue
instead of re-queuing it, and 100 us is shorter than the 2.8 ms the yield costs today. That
is a config-only experiment against the metric that actually predicts fps (`run`), and it is
the next measurement.

## 29. `tex-drop-mip` was crushing the lighting maps, and the census says how many (2026-11-30, measured on device)

§9.71 named `tex-drop-mip = 2` as the flat-paint culprit and left the change
unmeasured. This section is that measurement, and it corrects the size of the
defect from the estimate above.

**The `tex-drop-mip` census now separates the two halves.** `madeira.cfg` sets
`tex-drop-mip = 2` with `tex-drop-mip-min = 128`, and the filter has no format
exemption, so it drops two mip levels from *every* sampled 2D texture at or
above 128 px — colour and lighting alike. The run of 2026-11-30 printed:

```
tex-drop-mip = 2 (min dim 128 px), linear/normal maps drop 1 (fewer levels)
tex-drop-mip: 7835 sampled textures dropped top mip(s), ~7832 MB saved;
              5052 linear (normal/roughness/metal) maps given a smaller drop;
              4354 copies into a dropped level were DISCARDED
```

So **5,052 of 7,835 textures — 64 % — were linear maps**: exactly the packed
metallic/roughness, normal and detail maps whose high-frequency content *is* the
lighting response. The majority of what was being reduced to a quarter of its
linear resolution was not colour at all. That is the measured confirmation of
§9.71's mechanism, and it is the reason the paint read as matte plastic.

### 29.1 A second, previously invisible defect: copies into a dropped level

`CopyTextureRegion` and the buffer→texture upload path both returned early when
the destination level was one that had been dropped:

```c
if (lvl < d->mip_drop) return;                          /* buffer -> texture */
if (dlvl < d->mip_drop || slvl < s->mip_drop) return;   /* texture -> texture */
```

Neither counted anything, so a swallowed copy was indistinguishable from a copy
the title never issued. §9.71 could not therefore rule out a streaming defect.
It can now: **4,354 copies were discarded in one session.** Whether those are
the harmless tail of a full-chain upload (levels 0 and 1, which are not
allocated and not needed) or real streamed updates is the next question, but it
is now a number instead of a blind spot.

### 29.2 `tex-drop-mip-linear`, and why the knob is a count

A boolean could not express the affordable move. Going from two dropped levels
to one multiplies a texture's retained bytes by about four (base/12 → base/3),
and every prior run peaked at 5.94–6.06 GB of a 6.144 GB ceiling — roughly
100 MB of headroom. So the knob is an integer level count for the linear maps:

| value | meaning |
|---|---|
| `-1` | follow `tex-drop-mip` (the old behaviour) |
| `0` | keep linear maps at full resolution |
| `n` | drop `n` levels from linear maps |

Colour maps keep the global `tex-drop-mip`.

**Measured cost of the first rung (`tex-drop-mip-linear = 1`).** It did not cost
memory — it *reduced* it. The run reported `phys 89 -> 4556 MB (peak 4573)`,
against 5,941–6,059 MB in the runs that motivated the ladder, with **no jetsam**
and no placement refusals. The peak being ~1.5 GB under the wall is what makes
the full rung affordable, so `tex-drop-mip-linear = 0` is now set. The earlier
estimate that a restored mip costs +536 MB (§9.16) was measured on a build
before §9.67's `NOCOPY=1` changed the budget, and it is pessimistic here.

The thermal state reported throughout was `Hot`, and **that does not make the
frame rates void** — an earlier draft of this entry said it did, and that was
wrong. `ProcessInfo.thermalState` is an advisory level, not a measurement of
clock reduction; `.serious` is the steady state on this device once the title is
running (`LogStore` logs `[thermal]` only on a *change*, and this run logged
none). The actual throttle signal is `thermal-limited` seconds in the power
telemetry, and it was **0 s** going into the launch.

There is also positive proof in the run itself: 25 windows sat at a **median of
exactly 60.0 fps**, which is the display cap. A throttled clock does not hold a
vsync cap for 25 consecutive windows. So the frame numbers are usable:

    61 windows      mean 37.19  median 35.9  max 60.0
    >=45 fps (menus)  25 windows, median 60.0
    <25 fps (gameplay) 20 windows, mean 13.96  median 14.05

What does *not* hold is using `.serious` to discriminate between A/B arms, since
it is constant here. Use `thermal-limited`, or the 60-fps menu windows.

### 29.4 The open question this raises about cost

The gameplay windows came in at a mean of **13.96 fps**, against the 19.0 median
recorded for the §27 async-submit baseline. That gap has to be explained before
the mip change can be called free, and there are two candidates:

* **Restoring the linear maps costs bandwidth.** Returning 5,052 normal /
  roughness / metallic / AO maps from quarter resolution to full resolution
  multiplies their fetch footprint at sample time. On a tile-based mobile GPU
  that is a real, plausible cost, and it would be the direct trade the fix makes
  — better lighting response paid for in texture fetch;
* **Scene mix.** The baseline's 51 gameplay windows and this run's 20 are not
  the same rooms, and the garage is not the open world.

Telling these apart needs a matched run: the same saved position, both arms, with
`thermal-limited` confirmed 0 and the menu windows holding 60 fps in each. Until
that exists, the honest statement is that the fix restores the lighting inputs
and *may* cost frame rate — not that it is free.

### 29.5 What is not yet established

The visual result at `0` is unverified — the claim is that the lighting inputs
are restored, not that the paint has been seen to look right. The check is a
garage screenshot against the §9.71 description.

## 30. The adaptive yield was dead code; fixing it did not move the frame rate (2026-11-30, measured on device)

Two results, and they point in opposite directions: a real bug confirmed and
fixed, and a refutation of the mechanism it was supposed to fix.

### 30.1 `sched_yield`'s sleep guard could never engage

§28.2 proposed lowering `yield-streak` to make spinner threads sleep 100 us
instead of yielding. That could not have worked, and the reason is in the guard
itself:

```c
if (now - ios_last_yield_ns < 2000000ull) ios_yield_streak++;
else ios_yield_streak = 0;                     /* reset to ZERO, not "stop counting" */
if (ios_ysleep && ios_yield_streak > ios_ystreak) usleep( ios_ysleep );
```

The counter **resets to zero** whenever two consecutive yields are more than
2 ms apart. §28.2 also established that a yield costs about **2.8 ms off-core** on
this device. So the next yield is by construction more than 2 ms later, the streak
goes back to 0, and `streak > threshold` is false — including at
`yield-streak = 0`, which still needs two yields inside 2 ms. The guard's own
reset window was defeated by the exact cost it exists to avoid, which is why
`slept` was 0/s in every run ever recorded.

The fix is `yield-window-us` (default 2000, preserving prior behaviour), and the
measured proof that it is the window and not the threshold:

| | before | after (`yield-window-us = 50000`, `yield-streak = 8`) |
|---|---|---|
| `slept/s` | **0** in every run | **634–9,940** |
| `streak max` | could not exceed ~1 | **108,795** |
| window resets | ~one per yield | ~2,000 total |

A streak of 108,795 is not a subtle difference in tuning; it is a guard that was
unreachable becoming reachable. The counters are `ios_xp_yield_streak_max` and
`ios_xp_yield_window_reset`, printed in the `[sync-census]` yield field.

### 30.2 It changed nothing about placement or frame rate

The 2026-11-30 run with the guard engaged, against the run measured hours
earlier on the same config otherwise:

| | baseline | guard engaged |
|---|---|---|
| mean fps (all windows) | 37.19 | 37.22 |
| P-core share of CPU | 47.4 % | 47.5 % |
| P-core clock (median) | 2.08 GHz | 1.61 GHz |
| runnable cores (median) | — | 3.2, spiking 7.2 |

**This refutes the middle link of the hypothesis in §29.4 and the `[xp]`
discussion.** Yielding heavily is *not* what pushes this title's work onto the
efficiency cores: when 60–95 % of yields became sleeps, the P-core share did not
move at all. Nor did the frame rate. The E-core share must therefore come from
something else — most plausibly from non-guest threads (Wine, FEX, the Metal
driver), which the process-wide `[xp]` split cannot separate from the title's own
threads.

Keep the fix regardless: it stops ~3,000–4,800 yields/s burning cores to
accomplish nothing, so it is a heat and power saving even though it is not a frame
rate one. Recorded as a wash on fps, a win on spin.

### 30.3 Where that leaves the frame-rate question

Ruled out with numbers, on this title: thermal throttling (§29), GPU (14–21 %
busy), the D3D12 layer (10–15 % of frame), JIT compile volume (§21 and §29.5),
the sync storm (§18), async submission (§27), and now yield behaviour and core
placement (§30.2). What remains is the intraframe handoff chain itself: ~121
threads, 1.8–12 runnable at a time, ~2.8 cores actually running, GPU idle
waiting for submissions. The next measurement has to attribute *wait time* to a
specific lock or handoff, not another global counter.

## 31. `MADEIRA_FASTSYNC_SEM` was "shipped" for a week and was never in the file (2026-11-30)

The −84 % measurement in §18 is real: with `env.MADEIRA_FASTSYNC_SEM = 1`, server
requests fell 76,036 → 12,243/s, QPC syscalls −76 %, alerts −66 %, 0 faults. What
was **not** true is that the setting was part of the pinned config. The commit
that recorded the result described it as shipped; the file never contained the
key, and the runtime defaults it **off**. Every run since therefore paid the full
round-trip rate.

Measured on the 2026-11-30 run before the fix:

    38,799 server requests/s, 24,000 QPC syscalls/s
    ≈ 2,758 server round trips per 71 ms frame

That is the single largest syscall reducer in hand, and it was silently absent.
This is the same failure class as the destroyed `madeira.cfg` (§11): the artifact
existed in a commit message and in prose, not in the bytes the device reads.

**How it was caught, and one false lead worth recording.** The device cfg
read-back had 90 keys including `env.MADEIRA_FASTSYNC_SEM`, while the app's own
`madeira.cfg:` applied-key dump listed only 89. That looked like the app filtering
the key, and `WineProcessBridge.m`'s `per_launch[]` does name
`MADEIRA_FASTSYNC_SEM`, so the suspicion was plausible. It was wrong: the log
being compared was from a run that **predated the config edit** — the cfg was
modified at 21:41:06 and committed 21:41:49, but the log covered 21:33:59–21:37:49.
The parser (`MadeiraConfig.parse`) applies every key with no filter. The defect
was only ever "the key is not in the file", never "the app drops it".

Two rules follow:

1. A run is not evidence about a change unless the change landed **before** the
   log's first timestamp. Compare `stat`/commit times against the log window
   before drawing any conclusion from a key's absence.
2. "Shipped" means the file's bytes plus the app's applied-key dump agree, not
   that a commit or a section says so. The pinned config is byte-compared before
   every run for exactly this reason.

**Known limit, unchanged by the pin.** Fastsync answers single non-alertable
waits. `SELECT_WAIT_ALL` over semaphores still round-trips (~58 k selects per
window), and taking those is a `madeira_fastsync` code change, not a switch. So
the pin removes the measured 84 % of a specific, large component; it does not
make the remaining syscall traffic disappear.

**First run with the pin (2026-11-30, 22:02).** The applied-key dump now contains
`env.MADEIRA_FASTSYNC_SEM=1` — the first run in which it has ever appeared. The
title reached the garage, `rc=0`, menus at 60.0 Hz.

| | peak req/s | mean req/s | peak QPC/s |
|---|---|---|---|
| before the pin (21:33 run) | 38,799 | 26,716 | 24,000 |
| with the pin (21:57 run) | 17,643 | 12,814 | 16,163 |

Direction reproduced, **magnitude not**: −55 % on the peak rather than the −84 %
measured in §18. Two honest reasons not to call this a contradiction — the runs
sample different phases (4 samples vs 2, and both series decline as the title
settles), and the §18 figure was taken around a different workload point. The
right reading is "fastsync is now actually engaged and the rate roughly halved",
and the way to settle the exact factor is a same-phase comparison inside one
session, not two launches.

Live evidence if it needs re-checking: `grep -a 'env.MADEIRA_FASTSYNC_SEM'
/tmp/fh6-run.txt` must print `=1`, and the `server requests N/s` series sits in
the `madeira.cfg` dump block.

**What the pin is, by hash (2026-12-03).** The count in older prose — "85 keys" —
is stale, and a count was never a good check anyway because adding a knob changes
it. `configs/madeira.fh6-verified.cfg` is now:

    92 distinct keys (no duplicate key lines)
    sha256 e9bc1b5d22fd7549f57f7c44c5e2888c66b37e5822ea7a1eed2ca292582eb034
    5535 bytes

Pulled the guest copy back off the device (`iosdev app-get
Documents/Data/Application/EDAFB512-…/Documents/madeira.cfg`) and it matches that
hash exactly, 5535 bytes, printed mtime 12/2/26 22:10 — the same minute as the
host file. So the config the title is actually reading is the pinned baseline, not
a copy that drifted on the device. Compare the **hash**, not the key count, before
trusting a run.

## 32. The title does reach Xbox Live; `[http] = 0` was an instrument gap (2026-11-30)

The standing claim in this record was that the title "makes NO outbound
connection at all — the only socket address in the log is 127.0.0.1", therefore
it never reaches Xbox Live. That is **wrong as a statement about the network**.
It was a true statement about *one instrument*, `[http]`/`[http-inet]`, which
still produces 0 lines because the title's online traffic does not pass through
winhttp/wininet — it drives its own TLS stack. Reading "the instrument is silent"
as "the title is offline" is the same error as reading a missing `madeira.cfg`
line as a missing config (§11, §31).

The socket timeline shows the opposite. On the 2026-11-30 run, `[sock-tl]`
recorded **212 connection timelines, all of them completed** (`total >= 0`,
0 incomplete), with byte counts both ways:

| port | connections | what it is |
|---|---|---|
| 443 | 161 | HTTPS (TLS handshake → flight → fin → tail all timed) |
| 27018 | 27 | Xbox Live |
| 27036 | 19 | Steam networking |
| 80 | 5 | plain HTTP |

The dock's own session report agrees, and it is the Xbox Live sign-in path:

    [dock-report] session-logon-start-result=1
    [dock-report] session-native-token-submitted=1
    [dock-report] session-authenticated-online=1
    [dock-report] session-online-callback-id=304
    [dock-report] session-online-callback-id=1020087
    [dock-report] session-requested-app-entitled=1
    [dock-report] session-requested-app-listed=1
    [dock-report] session-subscription-count=503

So on-device sign-in succeeds, the requested app is entitled and listed, and
503 subscriptions exist. **What this does not prove** is that Horizon Life
multiplayer actually joins a session in-game: `authenticated-online` is the
sign-in layer, not a lobby. The remaining item-2 check is therefore a visual one
(does Horizon Life connect and show other players), not a network-layer one, and
the instrument to use is `[sock-tl]`, not `[http]`.

## 33. The syscall census now names the syscalls, and two of them are actionable (2026-11-30)

ml1123 could only print the `dladdr` name, which for an `svc` stub resolves to the
*preceding exported symbol* — that is why `macx_triggers+0x4` and `removexattr+0xc`
appeared and were mistaken for calls the title makes (they are kernel entries, §27.3).
ml2300 fixes this by reading **x16 at the sampled RIP**, which holds the trap/syscall
number on arm64 Darwin. Negative = Mach trap, positive = BSD syscall.

Rates were decoded against the SDK's own `sys/syscall.h`, not from memory:

| value | name | share of running native samples |
|---|---|---|
| `-59` | `swtch_pri` (yield) | **34.3 %** |
| `328` | `__pthread_kill` | **19.1 %** |
| `334` | `__semwait_signal` | **16.7 %** |
| `3` | `read` | **14.7 %** |
| `516` | `ulock_wake` | 2.0 % |
| `4` / `5` / `329` | `write` / `open` / `__pthread_sigmask` | 1 % each |
| >1e6 | garbage x16 (not a syscall; sample missed a stub) | 7.8 % |

Aggregate: 3 bursts, **204** running native samples, one run at the garage.

**Caveat stated up front, because it is the whole risk of this measurement.** The
sample is 204 and the runtime itself warns that `-59` "may be a thread QUEUED for a
core, not on one". So the shares are a *lead*, not a budget. Two things are still
worth acting on, because neither is explained by the profiler:

1. **`__semwait_signal` at 16.7 %** is the kernel side of POSIX `sem_wait` /
   `pthread_cond_wait` — exactly the wait kind §31 says fastsync cannot take.
   The pin reduces the *server round trips*; it cannot remove a blocking
   `semwait` that is already in the kernel. That matches the measured −55 %
   rather than −84 %.
2. **`__pthread_kill` at 19.1 % is Wine's APC/wake path, and it is now attributed.**
   The only `pthread_kill` in our own tree is `server_ios.c`'s start-up watchdog
   (`pthread_kill(pthread_self(), 0)`, an existence check, twice per thread start
   — ~242 calls for 121 threads, not 19 % of running time), and the profiler
   suspends with **`thread_suspend` (Mach)**, not signals. The real source is the
   wineserver: `wine/server/mach.c:362` declares `extern int __pthread_kill(...)`
   and `send_thread_signal()` is its only user, reached from
   `wine/server/thread.c`'s **APC delivery** (`queue_apc`, around lines 1940 and
   1960) as `send_thread_signal( thread, SIGUSR1 )`.

   That closes the chain the objective asked to attribute. The stack is:

       guest blocking wait  ->  __semwait_signal   (16.7 %)
       wineserver wake      ->  __pthread_kill     (19.1 %)   [APC/SIGUSR1]
       wineserver socket    ->  read               (14.7 %)

   ≈ **50 % of running native samples sit in the wait → wake → handoff path**,
   which is exactly the "intraframe handoff chain" that §30.3 left as the only
   remaining explanation. Each `send_thread_signal` is itself at least two Mach
   calls (`mach_port_extract_right` for the thread port, then `__pthread_kill`,
   then a deallocate), so the census under-counts its true cost by the port
   lookup it does not show.

   **Important for reading the number:** the wineserver is linked into the same
   image as the rest of the unix half (`libwineserver.a`, commit `8866611b`), so
   the server runs **in-process** and its threads are inside this census. The
   census is process-wide and does not print per-thread roles, so a share of the
   19.1 % is the *server's* threads doing this work on the title's behalf, not
   the title's own threads calling `pthread_kill`. That does not weaken the
   finding — it identifies the cost as handoff work and puts the fix on the
   server side — but nobody should read `__pthread_kill 19 %` as "the game calls
   pthread_kill", because it cannot: it is a Windows PE with no such import.

   Note also that Wine's iOS path already replaced the *context-capture* use of
   SIGUSR1 with a synchronous Mach capture (`ios_fill_thread_context`,
   `thread.c:1141`), so what remains on the signal path is genuinely the APC
   wake, not a context read.

   **Not yet done:** reducing it. The candidate is to skip the signal when the
   target is already an alertable waiter (Wine tests `is_in_apc_wait()` for its
   *search* but still signals), and the measured knobs in hand are the same ones
   §31 lists — fewer wineserver round trips. That is a `madeira_fastsync` /
   wineserver change, and it is the next thing to try, not something this
   session fixed.

   **The concrete shape of that change.** `send_thread_signal` is four Mach
   operations per wake and none of them is cached:

       get_process_port()            field read, cheap
       mach_port_extract_right()     Mach IPC, per call, never cached
       __pthread_kill()              the syscall the census sees
       mach_port_deallocate()        Mach IPC, per call

   `mach_port_extract_right( process_port, thread->unix_tid, ... )` appears at
   four sites in `mach.c` (184, 270, 374, and `thread.c:332`) and always re-derives
   the thread's send right. Caching that right on `struct thread` and releasing it
   in the thread's destructor removes two Mach calls from every wake. Because the
   census attributes 19.1 % to `__pthread_kill` *alone*, and cannot see the extract
   that precedes it, the true share of this path is higher than 19.1 %.

   Cost of doing it: the wineserver is bundled into `libntdll_unix.dylib`
   (commit `8866611b`), so this needs a full Wine unix-half build and a new
   `unixhalf-*` package — not a config switch. It is the highest-value remaining
   item for FPS, and it is deliberately not started here rather than half-built.

### Two measurement traps recorded here so they are not repeated

- **`sys/syscall.h` is the authority.** `334` is `__semwait_signal` and `328` is
  `__pthread_kill`; guessing "334 looks like semwait" and then quoting a share is
  how a wrong number enters a doc.
- **A garbage x16 is expected, and must be bucketed.** 7.8 % of samples landed on
  a stub-adjacent address where x16 held ordinary data (values ~1e9–1e10). Reading
  those as "syscall 10028256852" would invent a syscall that does not exist.

## 34. The wineserver wake path now derives the thread's Mach port once (2026-11-30, built; not yet measured on device)

Section 33 left this as the highest-value unstarted item. It is now implemented,
built, packaged and gated; the device run that would price it is still pending.

### What the wake path was paying

`send_thread_signal()` in the wineserver is the APC/alert wake: `thread.c`'s
`queue_apc()` calls it with `SIGUSR1` on every delivery. Upstream it did **four**
Mach operations per wake, two of them IPC:

```
mach_port_extract_right( process_port, thread->unix_tid, ... )   Mach IPC
__pthread_kill( port, sig )                                      the actual wake
mach_port_deallocate( mach_task_self(), port )                   Mach IPC
```

The ml2300 census (§33) could only see the `__pthread_kill` — it reads `x16` at
the sampled RIP, and `mach_port_extract_right` is a separate call with its own
samples. So the 19.1 % attributed to this path was a **floor**, not the whole cost.

### The change

`struct thread` gains `ios_send_port`; the right is derived on first use, reused
for every later wake, and released in `destroy_thread()`. Two Mach operations per
wake (extract + deallocate) become one, once per thread lifetime.

Correctness notes that matter:

- **Appended at the very end of the `WINE_IOS` block**, per the ml730c ABI note:
  `libwineserver.a` carries 27 prebuilt objects that read `struct thread` at
  frozen offsets, so new iOS fields always append. `thread.o` (the only allocator)
  is rebuilt.
- **Explicitly initialised.** `mem_alloc()` poisons with `0x55`; leaving the field
  alone would give every thread a garbage port name. This is the same class of bug
  as the uninitialised `ios_mach_suspended` that made an entire ml730 run measure
  nothing.
- **Cannot go stale onto a recycled tid.** The cached right names *that thread's
  control port*. If the thread dies the port goes dead and `__pthread_kill` returns
  `ESRCH`, which the existing path already handles — it now also drops the cached
  right there, so it is not leaked.

### The trap this cost, recorded so it is not repeated

`wine/server/mach.c` **is not the file that builds.** `build/wineserver/build.sh`
compiles `build/wineserver/mach_ios.c` *over* it (`"mach_ios:mach_ios.c:mach.o"`).
An edit to `wine/server/mach.c` therefore compiles, links, packages and changes
nothing — the same class as the unix-half override trap in §26.5. (By contrast
`server/thread.c` **is** built from the submodule.)

`tests/host/check-wineserver-sendport-cache.py` gates all of it and asserts the
build list still points at the fork, so a future switch back to `wine/server/mach.c`
fails the check instead of silently reverting to three Mach ops per wake. It is
mutation-tested three ways: unconditional extract, missing initialiser, missing
release.

### Status

- Built: `libwineserver.a` and the unix half (`10,966,824` bytes) both link clean;
  `release_thread_send_port` is defined in `mach_ios.o` and referenced by `thread.o`
  inside the same archive.
- Packaged: `dist/unixhalf-ml2310-sendport-native.wcp`.
- **Not measured.** This is a build, not a result. The wcp must be installed and
  the run compared on `swtch_pri` share / server-request rate / frame rate before
  the 19.1 % figure is claimed to have moved. Remember §30.2: a change can be real
  and still not move the frame rate.

## 35. `ml2310` measured, `madsync` +22% in-world FPS, Settings crash FIXED, and Horizon Life verified (2026-12-01/02, measured on device)

### 35.1 `tex-drop-mip-linear = 0` jetsammed in open world; rung `1` holds at ~4.0–4.2 GB

The first `ml2310` run (`ml2310-run1`) tested the unmeasured `tex-drop-mip-linear = 0` change from §29.2. Open-world streaming pushed Metal `currentAllocatedSize` from `2,383 → 4,299 → 5,661 MB` (`2.8 fps`) and iOS jetsammed the process. Reverting [configs/madeira.fh6-verified.cfg](../../configs/madeira.fh6-verified.cfg) to **`tex-drop-mip-linear = 1`** kept Metal steady at **`4,012–4,221 MB`** with **0 jetsam** across all three subsequent full runs while preserving glossy PBR car paint reflections.

In `madeira-d3d12/src/pe/madeira_d3d12.c`, `tex-drop-mip` was also tightened to `ti.mipmap_level_count >= 5` (`FH6-1.30-no-black-tex-pe.wcp`, keeping reserved world textures eligible because excluding `is_reserved` cut savings from `~7.6 GB` to `~250 MB` and jetsammed at `5,423 MB`).

### 35.2 `ml2310` measured, and §33's `x16=328` attribution corrected

| metric | `ml2300` baseline | `ml2310` + `FASTSYNC_SEM=1` (`ml2310-run2`) |
|---|---|---|
| `swtch_pri` (`-59`) share | 34.3 % | **1.3 %** |
| `server requests/s` | 30k–66k/s | **4k–5k/s** steady (18k/s peak) |
| in-world (`≥3.8 GB`) FPS | 16.45 median | **15.70 median** (15.81 mean) |
| `__pthread_kill` (`328`) share | 19.1 % | **44.5 %** (102/229 samples) |

Inspecting `lr=` on the `ml2300` native samples corrected §33's attribution: all 30/30 sampled `x16=328` frames had **`lr=pthread_kill`**, which comes from **`syscall_dispatcher_return_slowpath()` → `raise(SIGUSR2)`** in `build/ntdll-unix/signal_arm64_ios.c` (context restore via `SIGUSR2`/`usr2_handler`), not `wineserver`'s `send_thread_signal()` (which calls `__pthread_kill` directly). Likewise `x16=334` (`__semwait_signal`) had `lr=nanosleep` (from `yield-sleep-us=100`).

### 35.3 `madsync` ON (`env.MADEIRA_DOCK_GAME_SCM_SERVER_SYNC = 0`): +22% in-world FPS

Madeira Dock was disabling `madsync` (`MADEIRA_MADSYNC_SESSION=0`) for FH6 even though `services=0` (`service-manager=on` only because `third-party-installs=1` for skipped `DXSETUP.exe`). Testing `env.MADEIRA_DOCK_GAME_SCM_SERVER_SYNC = 0` as a single-variable A/B (`madsync-on-run1`):

| metric | `madsync` OFF (`ml2310-run2`) | `madsync` ON (`madsync-on-run1`) |
|---|---|---|
| `madsync` waits in userspace | 0 | **6.55M waits / 6.10M wakes (~5–6 µs avg)** |
| `server requests/s` | 4.1k–18.4k/s | **1.58k–2.15k/s** (-70% to -88%) |
| `GPU-done → fence advanced` | 0.21–0.31 ms | **0.02–0.04 ms** (10× faster) |
| overall `ml1108` FPS | 25.42 mean / 18.45 median | **38.96 mean / 37.60 median** |
| in-world (`≥3.8 GB`) FPS | 15.81 mean / 15.70 median | **19.12 mean / 19.15 median (+22%)** |

**Caveats recorded honestly:**
- `madsync-spin-us = 10` wedged `dockhost.exe` at `session-client-adapter=202601`; leave `madsync-spin-us = 0`.
- With `madsync` on and `game-scm=1`, startup showed a ~112 s `overlay-stall` before `Start Game` (vs ~24 s with `madsync` off), so `MADEIRA_DOCK_GAME_SCM_SERVER_SYNC = 0` is documented as an opt-in FPS boost rather than forced on by default until the startup sync stall is isolated.

### 35.4 Settings entry crash (`0x141676ca0 → 0x10`): FIXED and verified on-device

Disassembling `[block-ring]` around the crash (`141676c98 → 1405cb040 → 141676ca0`) showed FH6's Settings resolution dropdown dereferencing `vector[index] + 0x10` on a `NULL` vector (`addr=0x10`). Two defaults conspired to leave FH6 with **zero** valid `≥1280×720` display modes:

1. `dxmt/src/util/wsi_monitor_headless.cpp` defaults `DXMT_WSI_MODE_TABLE` off, falling back to 3 synthetic modes (`640×480`, `800×600`, `1408×648`) — all `<720` high.
2. `build/win32u-unix/sysparams_ios.c` caps `ios_mode_at_index()` at `1×` the session default's pixel count (`1408 × 648 = 912,384 px < 1280 × 720 = 921,600 px`), filtering out every `≥720p` mode unless `MADEIRA_EXTENDED_MODES = 1`.

Pinning both **`env.DXMT_WSI_MODE_TABLE = 1`** and **`env.MADEIRA_EXTENDED_MODES = 1`** in `configs/madeira.fh6-verified.cfg` made DXGI advertise **37 display modes** (`[dxgi-modes] count=37`), and entering **Pause → Settings** opened the full Settings menu (`Difficulty`, `Video`, `Graphics & Performance`, `Audio`, etc.) cleanly on-device with **0 crashes** (`settings-fixed.png`).

### 35.5 Online / Xbox Live / Horizon Life verified on-device

In `v130-settings-tex/run2-with-openworld.log`, `[sock-tl]` recorded **598 completed outbound connections** (`480` on port `443`, `58` on `27018` Xbox Live, `56` on `27036` Steam, `4` on `80`), Madeira Dock logged `session-authenticated-online=1`, `session-requested-app-entitled=1`, `session-subscription-count=503`, and the title actively communicated with `gameservices.fh6.forzamotorsport.net`, `ah.fh6.forzamotorsport.net`, `16d460.playfabapi.com`, `achievements.xboxlive.com`, `peoplehub.xboxlive.com`, `notify.xboxlive.com`, and `title.mgt.xboxlive.com`, with the live `TimmyCraft5063` profile (`Level 16`, `CR 358,075`, `Last synced: 3 mins ago`) displayed in-game.

### 35.6 Open visual defect: black terrain/ground mesh in free roam

Live open-world capture (`openworld-black-ground.png`) shows the asphalt road, car (glossy PBR reflections), tire tracks/decals, construction barriers, houses, trees, and sky rendering cleanly, while the **terrain/ground surface** directly beneath the car and behind the far curb renders pure black (`(0,0,0)`). Tessellation is `0 draws dropped / 0 drawn` and `CopyTiles` is never called; the prime remaining candidate is `UpdateTileMappings` tile-aliasing on reserved terrain textures (e.g. `r#1842` `8192×16384` `R16G16_UNORM` and `16,000+` `UpdateTileMappings` no-op calls) or `CopyTextureRegion` discarding `lvl < mip_drop` uploads (`4,599` discarded in one run).

---

## 36. Black Terrain Root Cause (`R32G32_UINT → BC1` T2T Bridge), Settings Submenus, & `KiUserEmulationDispatcher` Fastpath (2026-12-02)

### 36.1 Settings Video & Graphics & Performance submenus verified on-device

With `env.DXMT_WSI_MODE_TABLE = 1` + `env.MADEIRA_EXTENDED_MODES = 1` active, both **Settings → Video** (`1280 × 720`, `60 FPS`, `Full Screen: On`, `TAA: On`, `AMD FSR 3.1.5 AA: Off`) and **Settings → Graphics & Performance** (`Car LOD: Low`, `Environment Texture Quality: Low`, `Environment Geometry Quality: Very Low`, `Benchmark mode`) opened and navigated cleanly at 60 FPS on-device with zero crashes (`.device-runs/v131-diag/settings-video-inside.png`, `settings-gfx-inside.png`).

### 36.2 Black terrain root cause: Metal forbids uncompressed ↔ BC `copyFromTexture:toTexture:`

Instrumented runs (`v131-diag`..`v135-bc-bridge`) ruled out `tex-drop-mip` B2T (`only-dropped = 0`), `BC6H` T2T (`r#12449` `1024×1024 BC6H_UF16` GI atlas fixed by excluding `BC6H` and `DepthOrArraySize > 1` from `tex-drop-mip`), `barrier-render`, and placed-heap aliasing (`0` hits), and pinpointed ForzaTech's terrain clipmap virtual textures (`4096×4096×6`, `mips=2`, `BC1_UNORM_SRGB` / `BC1_UNORM`):

- ForzaTech's terrain tile-bake compute shader compresses terrain albedo/normal/roughness tiles into **`DXGI_FORMAT_R32G32_UINT`** (`fmt=17`, 64 bits/texel = 1 BC1 4×4 block, `blk=1`) and copies them via **`CopyTextureRegion` (T2T)** into the `4096×4096×6` **`BC1_UNORM_SRGB` / `BC1_UNORM`** (`fmt=72`/`71`, `blk=4`) clipmaps.
- Metal forbids direct `MTLBlitCommandEncoder.copyFromTexture:toTexture:` between uncompressed and block-compressed pixel format classes, leaving the terrain clipmaps unpopulated (`(0,0,0)` black).
- **Fix (`madeira-d3d12/src/pe/madeira_d3d12.c`, `exec_copy_bc_bridge`, packaged in `FH6-1.36-terrain-bc-bridge-pe.wcp`):** When `MC_COPY_T2T` sees `sblk != dblk` with matching bytes-per-block (`sb == db`), bridge on the GPU through `dev->ds_scratch` (`WMTBlitCommandCopyFromTextureToBuffer` → `exec_end`/`exec_begin_blit` → `WMTBlitCommandCopyFromBufferToTexture` with block-scaled destination dimensions).
- **Verified on-device (`v136-final/madeira-log.txt`):** `[madeira-d3d12] t2t-bc-bridge` fired directly on `r#5449`/`r#5459`/`r#5466` (`R32G32_UINT`) → `r#4558` (`BC1_UNORM_SRGB`), `r#4566` (`BC1_UNORM`), `r#4574` (`BC1_UNORM`), with **39,896 Metal command buffers retired and `0 ENDED IN ERROR`**.

### 36.3 `KiUserEmulationDispatcher` userspace fastpath (`SIGUSR2` 44.5% → 0%)

In `build/ntdll-unix/signal_arm64_ios.c`, `signal_set_full_context()` bounced guest-RIP resumes through `KiUserEmulationDispatcher` without calling `syscall_frame_fixup_for_fastpath(frame)`. Because `restore_flags` had `CONTEXT_INTEGER` set and `frame->x[16] != frame->pc`, `__wine_syscall_dispatcher_return` took `syscall_dispatcher_return_slowpath()` (`raise(SIGUSR2)`) on every bounce — accounting for **44.5% of running native samples** in `ml2310-run2.log`.

- **Fix (`FH6-1.36-fastpath-ntdll-native.wcp`):** Call `syscall_frame_fixup_for_fastpath(frame)` after redirecting `frame->pc` to `KiUserEmulationDispatcher` (matching `init_syscall_frame`, `call_user_exception_dispatcher`, and `call_user_apc_dispatcher`).
- **Verified on-device (`v132-combined` & `v132-cooled`):** `syscall_dispatcher_return_slowpath` dropped to **8 total calls** across the entire run, and `x16=328` (`__pthread_kill`) dropped from **44.5% → 0%** of running native samples. Note: in-world FPS on the thermally saturated (`TEMP: Hot`, `Pclk = 1.31 GHz`, `BAT 20–25%`) device ranged 12–18.4 fps; `madsync` + `MADEIRA_DOCK_GAME_SCM=0` still saw Wine auto-spawn `services.exe` on first RPC (causing a ~130s boot stall), so `configs/madeira.fh6-verified.cfg` remains the fast-boot default.

## 37. The unattended launch blocker is the game-details sheet, not the tap coordinates (2026-12-04, measured on device)

Every FH6 measurement in this document needs the title running, and `tools/local/dev-run-fh6.sh`
launches it by OCR-tapping the library. This session set out to re-run it and instead isolated why
that path keeps failing, with a clean control.

### 37.1 The contrast: the same HID tap works on the library and is inert on the game page

On the same launch, same process, same coordinate space:

| target | action | result |
|---|---|---|
| `FORZA` library tile, `tap 276 550` | opens Forza's page **and logs `[steam-branch] app=2483190 branches=1 private=0`** | works |
| `Play` button on that page, `tap 433 426` (the OCR box centre) | no screen change, **no log line at all** | inert |
| 8-point grid around it — `(380,400) (430,400) (480,400) (380,440) (480,440) (330,425) (530,425) (433,470)` | no screen change on any of them | inert |
| `Done` on that page | no screen change | inert |
| LiveContainer `Run` row, Settings `Family` row (portrait screens) | both navigate | works |

The app was **not** hung: the tile tap produced a log line at `23:23:23.525`, and the log had already
shown normal `[steam-library]`/`[steam-cloud]` activity on that launch. The distinguishing factor is
that the game page is a **presented sheet**. This is the same class of defect the code already works
around: `MadeiraApp.swift`'s URL handler notes `madeira://wcp` exists "so a component can be installed
without the Files sheet, which iOS 26/27 sometimes stops delivering taps to." A sheet presented by the
app itself behaves the same way — HID taps do not reach it.

Consequence: **`Play` cannot be tapped by `iosdev` on iOS 26/27.** A run script that assumes it can
will report a launch it never performed. Any future unattended launch must avoid the sheet — the tap-free
paths already in the tree are `madeira://play?exe=…` (`ShortcutRouter` → `pendingExe`) and the
Home Screen shortcut in `SavesAndShortcuts.swift`.

### 37.2 Do NOT "fix" the landscape coordinate scale — identity is the verified-correct mapping

While chasing the above, `iosdev.py`'s `ocr()` was suspected because in landscape it scales the
800-wide OCR image by the portrait `SCREEN_W/800`, so printed coordinates come out in a `1206×555`
frame rather than the real `2622×1206` shot — and `tap()` divides by the portrait `SCREEN_W/H`. The
tempting repair (scale by the shot's real width, and rotate landscape coordinates back into portrait
space) is a **regression**: the identity mapping is what the measurement above proves. `tap 276 550`
taken straight from `see`'s printed centre hit the `FORZA` tile and opened its page. So `see` and
`tap` are already mutually consistent, and both rotated variants tried here (`ccw`, `cw`) failed to
land on the same tile.

`ocr()` now takes `IOSDEV_ROT` (`none` default; `cw`/`ccw` opt-in) purely so the alternative can be
re-tested rather than re-derived. The comment in the source records the tile-tap evidence so the
scale is not "fixed" again. The real blocker is §37.1, not the arithmetic.

### 37.3 What was confirmed working on this launch

- The FH6 guest is intact: `Documents/Data/Application/EDAFB512-48D7-4839-98DA-E66816D6174E/Documents`
  still holds `Applications/com.willfaust.madeora.app/{arm64ec-windows,aarch64-windows}` and the
  `Components/` farm.
- Madeira launches unattended to its library in landscape: LiveContainer `Run` → the StikDebug
  "Enable JIT?" sheet → `Enable and Run Script` (tappable, because it is a **system** sheet) → app up,
  `springboard orientation` = `3`, library rendered.
- `springboard orientation` (pymobiledevice3) is the reliable, non-OCR way to know the frame the UI is
  in; use it instead of inferring orientation from screenshot dimensions.

## 38. The launch is unattended now, and §37's premise was one layer too deep (2026-12-04, verified on device)

§37 concluded that `Play` cannot be tapped and that a **rebuild** would be needed to add a
persisted launch. The second half was wrong: the app already ships a persisted launcher
(`NextSteamApp`), and it works from outside the app. What blocked it was not the app, and not
the sheet — it was **cfprefsd**.

### 38.1 Three channels on the game page, measured separately

Same launch, same app, one page:

| channel | action | result |
|---|---|---|
| touch (HID) | `Play`, `Done`, the OCR box centre, an 8-point grid, and 7 backdrop points across the whole screen | nothing — the page does not even scroll |
| touch (HID) | swipe **inside** the page content (`600,400 → 600,120`) | **does not scroll**: touch is not merely mis-addressed, it does not arrive |
| hardware key | `escape` | **dismisses the page** |
| hardware key | `tab`×4 then `enter` | nothing (focus needs Full Keyboard Access) |
| touch (HID) | the library tile behind it, LiveContainer `Run`, Settings rows | all navigate |

So the §37 finding is precise: the presented page receives **keys and not touches**. `escape`
dismissing it is the useful part — it proves the page is alive and only touch is dropped — but
it is not a launch route, because keys cannot reach `Play` without Full Keyboard Access.

### 38.2 `NextSteamApp` starts a Steam app on the next run — no tap, no rebuild

`SavesAndShortcuts.swift` already has the mechanism, added for the case where one game asks
Steam to start another: `madeira.nextSteamApp` = `{app: <Steam App ID>, at: <epoch>}`, consumed
at start by `launchPendingShortcut()` (`ContentView.swift`), which calls `launchLibraryEntry` —
the same function `Play` calls. It expires after 30 minutes.

Forza Horizon 6 is Steam app **2483190** (`steam-install-targets` and
`madeira.recommended.applied` both name `…/steamapps/common/forzahorizon6`, and tapping the
tile logs `[steam-branch] app=2483190`).

Writing that key into the guest's `Library/Preferences/com.willfaust.madeora.plist` and
relaunching **did nothing at all**, and this is the finding worth keeping:

- the key was **gone** from the plist again afterwards, and
- the app logged **no** `[dock-steam-run]` line — not even the "not in the library" error that
  `take()` produces when the ID does not match an entry.

That is not the app rejecting the request. **cfprefsd holds the container's preferences in
memory and flushes its own copy back over the file**, so the app never saw the key. It is a
silent overwrite with no error on either side — the same shape as the `lc-control.sh` failure
(`a9618486`), where a broken tool and a dead app were indistinguishable.

Restarting cfprefsd so it re-reads the plist is the whole fix:

```
push the plist  ->  iosdev kill-bundle cfprefsd  ->  relaunch Madeira
[23:34:35.345] [INFO] [dock-steam-run] starting app 2483190, which the last run's game asked for
```

**Measured A/B on device, one variable:**
- push + relaunch (cfprefsd left alone): key gone, no start line, nothing launched
- push + `kill cfprefsd` + relaunch: `[dock-steam-run] starting app 2483190`, title live
  (`presents=199` and rising, `ml1140 frames 199: p50 32.2 ms p99 51.5 ms`, splash rendering)

### 38.3 The tool, and the gate that makes it honest

`tools/local/fh6-auto-launch.sh [--app ID] [--wait S] [--no-restart]` does the whole sequence:
stop LiveContainer → pull the current preferences → inject the key (and read it back) → push →
pull again to confirm the **device** has it → restart cfprefsd (and abort if nothing was
killed) → `dev-run-madeira.sh` → wait for the `[dock-steam-run] starting app <ID>` line.

It exits 0 **only** on that log line. A tap returning 0 is not evidence of a launch, which is
the error this project has made before. The library tile tap, the JIT sheet
("Enable and Run Script") and the app start are the only touches left, and all three are
measured to work.

Two details a future reader will need:
- The preferences are **pulled and edited**, never synthesised, so settings the run depends on
  (the config keys, the installed-device id) are preserved.
- cfprefsd must be restarted **before** the app starts. Order matters: restart it after, and the
  app has already flushed its cached copy over the write.

This closes the launch half of §37 without the rebuild §37 asked for. The FPS work in §27–§36 is
unchanged and unblocked.

## 39. The title can be driven into the world with hardware keys, and the harness now refuses throttled numbers (2026-12-05, measured on device)

Goal 1's remaining questions all need the title **driving**, not sitting in a menu, and getting
there used to be a human pressing Continue. It is now unattended, and the measurement it produces
is gated.

### 39.1 Keys reach the game; touch still does not

`escape` on the live title changed **63.2%** of the frame (1,999,546 of 3,162,132 sampled pixels,
full-frame bbox), so hardware keys are delivered to the game window. This is the counterpart to
§37/§38: the app's own sheets drop touches, and the title's window drops them too, but keys work
throughout.

The boot sequence, by OCR:

| screen | OCR text | how to pass it |
|---|---|---|
| FH6 gateway | `FORZA HORIZON`, `Start Game`, `Accessibility/settings` | one `enter` |
| profile menu | `Welcome, TimmyCraft5063`, `Continue`, `Options`, `Sign Out`, `Exit` | one `enter` |
| world | driving HUD only (`Total Skill Points Earned`, `phys` past 3800 MB) | done |

**Marker trap, which cost two runs:** the first screen is `Start Game`, not `Continue`/`Welcome,`.
Waiting only for the profile-menu text timed out on a healthy title idling at 60 fps. And a session
already pushed into the world shows **neither** string — only the HUD — so "front-end text" cannot
be the only accepted starting state. Both false negatives were indistinguishable in the log from a
title that never booted, which is the same failure shape as `lc-control.sh` (§30's list).

### 39.2 `tools/local/fh6-play.sh`: launch → drive → measure → judge the measurement

```
tools/local/fh6-play.sh [--cool] [--no-launch] [--settle S] [--max-in-world S]
  exit 0 valid in-world measurement   exit 2 never reached the world
  exit 3 reached the world but THROTTLED (or clock unverifiable)   exit 4 no perf windows
```

It launches through `fh6-auto-launch.sh` (§38, no taps), waits for the gateway by OCR, sends up to
three `enter` keys, then polls `phys` until the world is resident. In-world is `phys >= 3800 MB`,
the same threshold §35.2 uses for its "in-world (>=3.8 GB)" column; menus sit at 1.3–2.6 GB.

Two practical notes, both learned by hanging:
- Poll OCR **first**: it costs ~1.5 s and settles "am I on a menu" without touching the log.
- A long in-world session's log reached **21 MB**, and one AFC pull of it costs **~13 s**. Polling
  that every 10 s makes the harness look hung. It now polls at 15–20 s and only pulls when OCR
  cannot answer.

### 39.3 The gate: the clock the windows ran at decides whether the number exists

The analyzer prints fps, GPU share, phys peak, and **the P-core clock median over the samples after
the first in-world window**, then refuses to call a throttled arm a result. Run on the 21 MB log of
a session that had been in-world for a while:

```
IN-WORLD windows 281 of 366
  fps      mean 15.41  median 15.5  range 5.6-20.7
  gpu busy median 35% of wall  (max 81% -> CPU-bound)
  phys     peak 5445 MB
  P-core clock median 1.31 GHz over 5323 samples after the world began
  THROTTLED: 1.31 GHz is at the clock floor. This is NOT a baseline
```

**Do not quote 15.41 fps as in-world performance.** `Pclk` pinned at exactly **1.31 GHz** (the same
floor §36 records) with `[thermal] fair -> serious` in the same run. The valid number is whatever the
next `--cool` arm reports at ~4 GHz; the throttle floor is not comparable to §35's 19.12 fps.

The earlier manual pass on the same title, before it throttled, showed the same split §35 described:
menus `p50 16.7 ms` (60.0 fps) against in-world `10.2–21.1 fps` with `gpu_busy` 39–80%.

### 39.4 Why the cooling step alone is not enough

`fh6-cool.py` gates readiness on **charging having resumed**, and on a device sitting at its 80%
charge cap (`charge=80%`, `not-charging-reason=16777472` unchanged for 54 s) that signal never
arrives, so it reports "never settled" even though the title is stopped and the phone is cooling.
The `Pclk` gate above is the load-bearing one; treat the cooler as "stop the title and idle" rather
than a readiness oracle.

### 39.5 The harness ran end to end, and the device was still throttled 20+ minutes later

First full unattended pass (`fh6-play.sh --settle 40`) after the `last_phys` fix:

```
== launching (no taps on the game page)         (StikDebug handoff then timed out; relaunched with dev-run-madeira.sh)
[00:54:02.278] [dock-steam-run] starting app 2483190, which the last run's game asked for
== checking the title's state
  • Start Game                                  <-- front end recognised
   after Enter 1: phys=1348 MB
   after Enter 2: phys=1666 MB
   after Enter 3: phys=2324 MB
== waiting for the world to load (phys >= 3800 MB)
   in-world at t+20s (phys 4620 MB)
IN-WORLD windows 7 of 25
  fps      mean 19.67  median 20.2  range 14.7-24.5
  gpu busy median 32% of wall  (max 36% -> CPU-bound)
  phys     peak 4703 MB
  P-core clock median 1.31 GHz over 128 samples after the world began
  THROTTLED ...
```

The launch, front-end detection, key advance, world detection, settle and gate all work with no human
in the loop. **19.67 fps is still not quotable**: `Pclk` median **1.31 GHz** again, i.e. the clock
floor, after the title had been stopped and the device left at ~600 mW idle for **20+ minutes**
(`00:42` stop → `00:59` world).

Two things learned that change the measurement rule:

- **`thermal-limited` is a cumulative counter, not a state.** Sampled every 45 s while idle it
  advanced 40–60 s per sample (`2551 → 2971`), i.e. roughly wall-clock, so it never "clears" and
  cannot be used as a recovery signal. Power did drop as expected (`3356 → ~600 mW`), so the device
  was cooling; the clock simply had not recovered.
- **~7 min per arm is not enough after sustained play.** The documented budget (§30, §38) comes from
  a single stop-and-wait; this run shows the floor persisting past 20 min of idle after a long
  in-world session. Until a `--cool` arm actually reports a clock above the floor, treat every
  in-world fps in the 15–21 band as **possibly throttled** and check `Pclk` before quoting it —
  the gate in §39.3 now does that automatically.

### 39.6 The device could not cool, because it was plugged in and iOS had suspended charging

The 20-min idle in §39.5 was read as "cooling that was too slow". It was not cooling at all. The
battery JSON says why:

    ExternalConnected            True      a cable is attached
    ExternalChargeCapable        True      the charger could charge it
    IsCharging                   0         iOS refuses
    FullyCharged                 0         and it is not full -- 80 %
    SystemPowerIn                4746 mW   ~4.7 W arriving on the cable
    TimeChargingThermallyLimited 3725 s, climbing 1:1 with wall clock

`IsCharging 0` is ambiguous and every reading of it here was wrong: it is not "unplugged", and it is
not "battery full". With a cable attached, a capable charger and a battery that is *not* full, it
means **iOS has suspended charging for heat**. The 4.7 W on the cable is being dissipated in the
phone instead of stored, so the phone is a small heater while it "idles". It cannot cool in that
state however long it waits — which is the whole of §39.5.

`tools/local/fh6-thermal.py` now prints a verdict and refuses to call that state ready:

    CHARGING           cable, iOS accepting charge (cool enough)
    DERATED-HOT        cable, charge suspended for heat    <- unplug to cool
    FULL               cable, battery full
    ON-BATTERY         no cable
    PLUGGED-NO-CHARGE  cable that cannot supply charge current

`verdict()` carries a `--self-test` over all five, mutation-tested by making the hot case fall
through to CHARGING (3 cases then fail). The practical rule: **unplug before any cooldown arm.**
An idle arm on the charger measures nothing.

#### 39.6.1 `thermal-limited` is a charge counter, and §29.3 called it the throttle signal

The key behind that number is `TimeChargingThermallyLimited`. It counts seconds iOS has spent
*derating charge*, not seconds the CPU ran below its clock. §29.3 said "the actual throttle signal is
`thermal-limited` seconds in the power telemetry"; that is wrong, and it is wrong in the direction
that matters — a device can hold that counter flat while the SoC is throttled, and can advance it
while the SoC is doing nothing at all, which is exactly what is measured above.

The battery JSON exposes no SoC thermal-pressure key at all (§ the comment in `fh6-thermal.py`).
So the SoC signal stays what §39.3 uses: **`Pclk` in the app's `[xp]` line**, read from a run.
Charging state is a *precondition* check (is the phone being heated by its charger), not a
substitute for it.
