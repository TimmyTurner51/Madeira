# Running the game locally on this Mac

Assessment of the "point Madeira at the CrossOver bottle so we can iterate without the
phone" idea. Short version: **do not port Madeira to macOS — use CrossOver itself as an
oracle, and keep the phone for the stack that matters.**

## What is actually on this machine right now

| Thing | State |
|---|---|
| CrossOver | 26.3.0.39832 |
| Bottle | `~/Library/Application Support/CrossOver/Bottles/Steam` (18 GB) |
| Steam | Running, under **Rosetta 2** (`ROSETTA_ADVERTISE_AVX=1` is in its own command line) |
| Forza Horizon 6 (AppID 2483190) | **Not installed.** No `appmanifest_2483190.acf`, and `steamapps/downloading` is empty |
| Free space on the boot volume | **24 GB** |
| Free space on `/Volumes/Seagate` | 6.4 TB |

### Two things to fix before any local test is possible

1. **Space.** Forza Horizon 6 is on the order of 110 GB. The boot volume has 24 GB, so the
   download cannot finish there. Add a Steam library on `/Volumes/Seagate` (Steam →
   Settings → Storage → Add Drive) and install it there. The bottle's `drive_*` and a
   library on an external volume coexist fine.
2. The download has not started: the `downloading` folder exists and is empty, and there is
   no manifest for the app. Whatever was queued did not take.

## Why porting Madeira to macOS is the wrong move

Madeira's runtime is not portable to macOS in any cheap way, and the parts that would
survive are the parts that are not in question:

- `build/ntdll-unix/*.c` is written against iOS Mach behaviour: the JIT pool, `mach_vm_map`
  with a 16 KB page mask, the executable window, LiveContainer's `CS_DEBUGGED`. macOS has
  different entitlements and no LiveContainer.
- The app is Swift/UIKit with StikJIT and LiveContainer integration. A macOS port is a
  separate product.
- Most importantly, **Rosetta is not FEX.** The whole class of defects under investigation
  — `ExitToX64`, ARM64EC auxiliary import slots, the aux-IAT pool sync, `__os_arm64x_check_call`
  slots, EC dispatch — does not exist under Rosetta at all. Rosetta translates x86_64 to
  arm64 directly; there is no ARM64EC ABI, no emulator to ask, no hybrid module. A local
  run on this Mac cannot reproduce the failure even in principle.

## What a local install IS good for

It is the cheapest **oracle** for the one thing currently unknown. We know that on iOS the
protector allocates its arena, then calls encrypted code and never decrypts. What we do not
know is *what decrypting actually is* — which bytes it rewrites, in what order, and what it
reads first that decides whether to do it.

With the game installed locally we can:

1. Read the shipped `forzahorizon6.exe` at the version Steam actually delivers, and diff it
   against the copy in `Reference/` — the protection is versioned and the offsets moved
   between builds, so this matters.
2. Run it under CrossOver and attach `lldb` to the Wine process (or run it under `winedbg`),
   watch the decryptor run to completion, and record the exact sequence: which page, which
   length, which key schedule, which call precedes it.
3. Take that sequence back to the phone and ask a single, sharp question — "does iOS reach
   step *n*?" — instead of "why does nothing happen".

That converts an open-ended search into a bisection, and it needs no Madeira port: CrossOver's
own Wine is enough to answer it, because the protector does not care which Wine it is under
until after the decrypt.

## Recommended shape

- Keep Madeira and FEX on the phone. Do not attempt a macOS build of `ntdll-unix`.
- Install FH6 into the CrossOver bottle **on `/Volumes/Seagate`**, then use it as a
  reference implementation, not as a test target.
- Do not expect a local "it boots" to mean anything on iOS, and say so explicitly in any
  comparison, because the two stacks share no dispatcher.
