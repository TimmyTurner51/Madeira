# Madeira's FEX patches

Changes to FEX that Madeira needs and that live in this repository, not in
the FEX submodule's repository. `apply.sh` applies them, in file-name order,
to the FEX working tree before `build/fex-arm64ec/build.sh` and
`build/fex-wow64/build.sh` build `xtajit64.dll` and `xtajit.dll`; it skips a
patch that is already applied, and `apply.sh --revert` takes them out. The
FEX submodule pin does not change.

These patches are for Madeira only and are not to be sent to FEX-Emu.

| Patch | What it fixes |
|---|---|
| `0001-windows-ios-smc-traps-per-16k-host-page.patch` | Self-modifying-code write traps per 16 KB iOS host page, both modules (The Escapists 2, Project Zomboid) |
| `0004-l1-miss-buckets-per-window.patch` | The `ml1431` L1-miss share divided a cumulative counter by one window, so it printed >1000% and its dominance test could not fail. Reports the per-window delta instead |
| `0005-cbcompile-rip-histogram-exact.patch` | `[CB_COMPILE]`'s top-RIP histogram was 16 slots filled in order then overwritten pseudo-randomly, so after 16 compiles every entry was n=1 and the hot RIP was whichever compiled most recently -- the thrash-vs-new-code question it exists for could not be answered. Direct-maps 1024 slots by RIP and adds repeat/new counters |

A patch must apply on the current FEX pin. When the pin moves, rebase the
patches onto it (or drop a patch the new pin already covers).
