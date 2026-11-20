# Editing the code, not the capability against a live iPhone

Written for an agent driving the device without a human at the keyboard. Every step
below was verified on 2026-11-19 against `Austin's iPhone` (iPhone 17 Pro,
`FF8A07FC-C3F5-5B9F-9EA6-B2CB521E6B25`), with Madeira installed inside LiveContainer
3.8.11.

## Pick the right channel first

The only decision that matters is **which half of the tree the fix lives in**. Getting
this wrong wastes a whole cycle, because a `.wcp` silently carries no unix code.

| Change touches | Channel | Reinstall? |
|---|---|---|
| `wine/dlls/**` (any PE: `ntdll`, `kernel32`, `kernelbase`, `win32u`, `d3d9`, `dxgi`…) | `tools/wcp/push-wine-to-device.sh` | no |
| FEX (`libarm64ecfex.dll`, `libwow64fex.dll`) | `tools/wcp/push-fex-to-device.sh` | no |
| A dylib a component publishes (Mesa/MoltenVK, MetalIRConverter) | `tools/wcp/make-library-wcp.sh` + `Kind.library` | no |
| `build/ntdll-unix/**` (`signal_arm64_ios.c`, `virtual_ios.c`, `server_ios.c`, `loader_ios.c`) | `tools/deploy-app-dylib.sh` | **no** — swaps `Madeira.debug.dylib` in place |
| `app/**` Swift/ObjC | `tools/deploy-app-dylib.sh` | no |
| `Info.plist`, bundle layout, entitlements, new files in the bundle | `tools/build-ipa.sh` | yes |

Rule of thumb, quoted from `push-wine-to-device.sh`: *if the crash names a `.dll` and
the fix is in `wine/dlls/<lib>`, it belongs in a component; if it names a pool address
or the JIT, it does not.*

**Consequence worth stating plainly:** the `[veh-chain]` diagnostics live in
`wine/dlls/ntdll/exception.c`, which is PE code. So the vectored-exception
investigation — the main thread of the FH6-on-iOS work — iterates through a `.wcp`
with no rebuild, no re-sign, no reinstall.

## Channel A — a PE change, no taps at all

```sh
# 1. rebuild only what changed
cd wine/build-arm64ec && make dlls/ntdll/ntdll.dll   # or the relevant subdir

# 2. push it (Madeira must be QUIT; see the warning below)
tools/wcp/push-wine-to-device.sh \
    wine/build-arm64ec/dlls/ntdll/arm64ec-windows/ntdll.dll --name ml1252
```

What it actually does: reads
`Documents/Data/Application/EDAFB512-48D7-4839-98DA-E66816D6174E/Documents/Components/state.json`,
finds the enabled `kind == "wine"` component, and writes the DLL under
`Components/<id>/files/arm64ec-windows/`. It rewrites the `state.json` entry in place
and **carries the component's existing `environment` over untouched**.

It writes `ntdll` and `xtajit64` twice — once into the component and once into the app
bundle — because Wine resolves those two out of the bundle. Verify which copy actually
loaded by reading the `[ntdll-src]` line in the session log rather than assuming.

**Quit Madeira before pushing.** It keeps `state.json` in memory and will write its
copy back over yours the moment a component is toggled in the UI.

## Channel B — a unix/linked-in change

```sh
xcodebuild -project app/Madeira.xcodeproj -scheme Madeira -configuration Debug \
           -destination 'id=FF8A07FC-C3F5-5B9F-9EA6-B2CB521E6B25' build
tools/deploy-app-dylib.sh          # swaps Madeira.debug.dylib
tools/deploy-app-dylib.sh --restore  # puts the newest backup back
```

LiveContainer launches the guest with a debugger attached (`cs-debugged=1`,
`get-task-allow=1`), which is why an ad-hoc-signed replacement loads. A Debug build
keeps nearly all code in `Madeira.debug.dylib` (94.9 MB); the `Madeira` executable is
a 91 KB stub. This deliberately does **not** touch any `*-windows/*.dll`, so a unix
question is never confounded by PE drift.

## Channel C — a new IPA (last resort)

`tools/build-ipa.sh` produces the IPA; installing it into LiveContainer is the one
step with no command-line path. Push the file to
`/var/mobile/Media` with `iosdev push`, then drive LiveContainer's install UI with
`iosdev see` + `iosdev tap-text`. Expect several taps and a confirmation.

Prefer A or B: a reinstall replaces **every** PE DLL in the bundle at once, which makes
a one-line change impossible to isolate.

## Launching and reading back

```sh
iosdev launch com.kdt.livecontainer.4CDWTGR84Z   # then tap the Madeira tile
iosdev see                          # OCR, coordinates are device px 1206x2622
iosdev tap-text "Madeira"
iosdev mad-log                      # the session log
iosdev ps | grep -i madeira         # is it actually alive
iosdev logs 20 'veh-chain'          # syslog fallback
```

`iosdev` reaches LiveContainer's sandbox over AFC, so no Screen Recording or
Accessibility grant is involved — it uses Apple's CoreDevice tunnel plus the RSD HID
and DVT services.

## Health-check before trusting any result

Cheap and worth doing every cycle, because a stale push produced a byte-identical
crash on 2026-11-15 that cost a day:

```sh
iosdev app-get Documents/Applications/com.willfaust.madeora.app/arm64ec-windows/ntdll.dll /tmp/d.dll
shasum -a 256 /tmp/d.dll app/Madeira/arm64ec-windows/ntdll.dll
```

If those two disagree, the device is not running what the tree says. On 2026-11-19
they matched (`eaa6dfa1ab5506c883c2`), and the 4.2 MB
`wine/build-arm64ec/.../ntdll.dll` is just the unstripped artifact of the same source
— size differences there are expected and are not drift.

A running Madeira also reports `0.0%` CPU in `iosdev ps` when it is merely idle;
`[bg-run]` and `[xp]` lines in the log are the reliable liveness signal.

## What is on the device as of 2026-11-19

```
kind   name                        enabled  environment
fex    FH6-noFEXenv                True     PROTON_NO_ESYNC, PROTON_NO_NTSYNC,
                                            VKD3D_FEATURE_LEVEL, VKD3D_SHADER_MODEL,
                                            WINE_FAST_YIELD
wine   ml1265-wine-export-hide     True     (none)
```

So the current FH6 runs are already under an experimental Wine component
(`ml1265-wine-export-hide`). Any new push replaces the DLLs inside that same component
and inherits its environment, which is usually what you want — but note that a change
in results could be the interaction with `FH6-noFEXenv`'s five variables rather than
the patch itself. Toggle one variable at a time when attributing a cause.
