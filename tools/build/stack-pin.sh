#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Move the wine and FEX submodules between the stock stack and the one this branch
# ships, so "does stock still do this?" is a command and a rebuild rather than an
# archaeology exercise.
#
#   tools/build/stack-pin.sh --show     the current pins beside the stock ones
#   tools/build/stack-pin.sh --stock    check wine and FEX out at the stock commits
#   tools/build/stack-pin.sh --fh6      put them back on the pins this branch records
#
# Why this exists: the Forza Horizon 6 work is committed INTO the wine and FEX forks,
# not only carried as build/*-patches/*.patch (apply.sh reports most of those as
# "already applied"). Most of those commits change the shared ARM64EC dispatcher and
# exception path that every program uses, and none of them has a runtime kill switch.
# The only honest A/B is therefore a different pin -- see
# docs/compatibility/regressions-from-stock.md.
#
# After --stock or --fh6, rebuild what you need:
#   tools/build/build-wine.sh                 (the PE DLLs and the unix ntdll)
#   build/fex-arm64ec/build.sh                (libarm64ecfex -> app/Madeira/arm64ec-windows/xtajit64.dll)
#
# The superproject records which commit each submodule is on, so either move shows up
# as a modified submodule in `git status` until it is committed. That is deliberate:
# a test run against stock must say so in the history.
set -eu

R="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

# The commit below each fork's FH6 series. Anything after these is the branch's work.
WINE_STOCK=ddf92bab
FEX_STOCK=1dc6ed493
# What this branch ships; refresh these two lines when the forks move.
WINE_FH6=44ae038f
FEX_FH6=f5b00ebaa

show_one() {
    local dir="$1" name="$2" stock="$3" fh6="$4"
    if [ ! -d "$R/$dir/.git" ] && [ ! -e "$R/$dir/.git" ]; then
        printf '%-6s %s\n' "$name" '(submodule not checked out)'
        return
    fi
    local head ahead
    head=$(git -C "$R/$dir" rev-parse --short HEAD 2>/dev/null || echo '?')
    if git -C "$R/$dir" cat-file -e "$stock^{commit}" 2>/dev/null; then
        ahead=$(git -C "$R/$dir" rev-list --count "$stock..HEAD" 2>/dev/null || echo '?')
    else
        ahead='(stock commit not fetched)'
    fi
    printf '%-6s now %-12s stock %-12s branch %-12s  %s commit(s) past stock\n' \
        "$name" "$head" "$stock" "$fh6" "$ahead"
}

pin_one() {
    local dir="$1" name="$2" target="$3" what="$4"
    if [ ! -e "$R/$dir/.git" ]; then
        echo "stack-pin: $name is not checked out; run git submodule update --init $dir" >&2
        return 1
    fi
    if [ -n "$(git -C "$R/$dir" status --porcelain)" ]; then
        echo "stack-pin: $name has local changes; commit or stash them before moving the pin" >&2
        return 1
    fi
    if ! git -C "$R/$dir" cat-file -e "$target^{commit}" 2>/dev/null; then
        echo "stack-pin: $name does not have $target; run git -C $dir fetch --all first" >&2
        return 1
    fi
    local before
    before=$(git -C "$R/$dir" rev-parse --short HEAD)
    if [ "$before" = "${target:0:8}" ]; then
        echo "stack-pin: $name already at $before ($what)"
        return 0
    fi
    git -C "$R/$dir" checkout --quiet --detach "$target"
    echo "stack-pin: $name $before -> $(git -C "$R/$dir" rev-parse --short HEAD) ($what)"
}

case "${1:-}" in
    --show|"")
        echo "Madeira stack pins (docs/compatibility/regressions-from-stock.md)"
        show_one wine  wine "$WINE_STOCK" "$WINE_FH6"
        show_one FEX   FEX  "$FEX_STOCK"  "$FEX_FH6"
        echo
        echo "A stock stack is what answers 'is this a regression from our own work?'."
        echo "Use --stock to move to it, rebuild, reproduce, then --fh6 to come back."
        ;;
    --stock)
        pin_one wine wine "$WINE_STOCK" stock
        pin_one FEX  FEX  "$FEX_STOCK"  stock
        echo "stack-pin: now rebuild before testing: tools/build/build-wine.sh && build/fex-arm64ec/build.sh"
        ;;
    --fh6)
        pin_one wine wine "$WINE_FH6" branch
        pin_one FEX  FEX  "$FEX_FH6"  branch
        echo "stack-pin: now rebuild before testing: tools/build/build-wine.sh && build/fex-arm64ec/build.sh"
        ;;
    -h|--help)
        sed -n '2,25p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
        ;;
    *)
        echo "usage: stack-pin.sh [--show|--stock|--fh6]" >&2
        exit 2
        ;;
esac
