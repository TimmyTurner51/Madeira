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
| `build/ntdll-unix/**` (`signal_arm64_ios.c`, `virtual_ios.c`, `server_ios.c`, `loader_ios.c`) | `tools/local/dev-install-ipa.sh` | **yes**, replacing in place |
| `app/**` Swift/ObjC | `tools/local/dev-install-ipa.sh` | yes, replacing in place |
| `Info.plist`, bundle layout, entitlements, new files in the bundle | `tools/local/dev-install-ipa.sh` | yes |

**A dylib swap is no longer a channel.** `tools/deploy-app-dylib.sh` used to copy
`Madeira.debug.dylib` into the installed bundle, and that is now guaranteed to break
the launch. See "Why a dylib swap cannot work" below before reaching for it.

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

Build, then reinstall an IPA that replaces the existing install in place. There is no
dylib-swap shortcut any more; the launch will fail if you try one.

```sh
tools/build/package-ipa.sh                       # xcodebuild + bundle verify + zip
tools/local/dev-install-ipa.sh --push dist/Madeira.ipa
tools/local/dev-run-madeira.sh                   # launches the verified Madeira row

# faster: ship the already-built product without re-running xcodebuild + verify
# (bundled *-windows DLLs are whatever that build carried, so a PE change still
#  needs tools/build/package-ipa.sh)
tools/local/dev-install-ipa.sh --from-app
```

**Always pass `--push dist/Madeira.ipa`.** With no argument the script installs
`Documents/Madeira.ipa` *on the phone*, which is whatever was uploaded last — not the
build you just made. That failure is invisible from the installer's own output: it
reports a build number, the dylib signature is valid, and the app launches. Confirm with
the runtime `[build] v0.2.0 (N)` line, and bump `CURRENT_PROJECT_VERSION` in
`app/Madeira.xcodeproj/project.pbxproj` before a run whose result you intend to compare
with the previous one. The script now warns when it is about to install something other
than `dist/Madeira.ipa`.

Both installs replace the existing bundle **in place**. LiveContainer is asked to
replace via the existing-application row on its duplicate prompt, so the container
(prefix, `drive_c`, installed games) survives. Choosing "Install as new" instead
creates a second container and the game suddenly looks uninstalled.

### Why a dylib swap cannot work

LiveContainer re-signs the app at install, nested code included. The installed
`Madeira.debug.dylib` therefore carries LiveContainer's own signature:

```
Identifier     = com.kdt.livecontainer.4CDWTGR84Z
TeamIdentifier = 4CDWTGR84Z
```

Copying a dylib over it with `iosdev app-put` destroys that signature, and nothing the
Mac can produce is accepted in its place. All three were measured on 2026-11-19:

| replacement | StikDebug's launch result |
|---|---|
| unsigned (raw build product) | `missing code signature in <EA90142C-...>` |
| `codesign -f -s -` (ad-hoc) | `code signature invalid in <EA90142C-...>` |
| `ldid -S` (ad-hoc) | `code signature invalid in <EA90142C-...>` |

`ldid` cannot help because `Identifier` and `TeamIdentifier` both derive from
LiveContainer's provisioning profile, and no flag overrides them (`identifier` and
`application-identifier` in an entitlements plist are ignored).

Note the `CS_DEBUGGED` flag does **not** rescue this. A running Madeira reports
`CS_DEBUGGED flag: SET (flags=0x32003005)`, and dlopen still refused the unsigned copy.
So the debugger exemption is not a substitute for a valid signature here.

Corollary for diagnosis: a `(no such file)` line in StikDebug's error is noise — Dyld
lists every search path after the first real failure. Read the
`missing code signature` / `code signature invalid` phrase and ignore the rest.

## Channel C — a new IPA

Same mechanism as Channel B; that is the point. `tools/local/dev-install-ipa.sh`
drives LiveContainer's import UI. Two picker quirks cost real time and are handled:

* Tapping a file's **label** does nothing. The file opens only by tapping its
  **icon**, which sits about 94 px above the label.
* The 215 MB unzip blocks for a while before the duplicate prompt appears, so the
  prompt must be waited for rather than probed once.

Prefer A when the change is a PE; a reinstall replaces **every** bundled PE at once,
which makes a one-line change impossible to isolate.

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

Installed: **build 37**, installed through `tools/local/dev-install-ipa.sh` (replaced
in place, single container, dylib carrying LiveContainer's signature). A successful
boot logs `[build] v0.2.0 (37)` and
`[device] signing: cs-flags=0x32003005 get-task-allow=1 cs-debugged=1
debugger-attached=1 profile=none`.

Dylib-swap backups from before this channel was retired are under
`.device-backup/`. They are only useful with `--restore` run together with a
following IPA reinstall, because restoring one also strips the signature.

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
