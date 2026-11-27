#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright 2026 ft7t8drgwf-wq
# Madeira Converter Exception: see LICENSE-EXCEPTION.md
#
# Applies Madeira's own FEX changes (build/fex-patches/*.patch, in order) to the
# FEX checkout before build/fex-arm64ec/build.sh and build/fex-wow64/build.sh
# build it. The FEX submodule and its repository are not changed: the patches
# only touch the working tree, and a patch already applied is skipped, so both
# build scripts can call this. `apply.sh --revert` takes them out again.
# These patches are Madeira's, not FEX-Emu's: see build/fex-patches/README.md.
set -eu
R="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
F="$R/FEX"
shopt -s nullglob
patches=("$R"/build/fex-patches/*.patch)
# Nothing to do without patches (and bash 3.2 under set -u rejects "${patches[@]}" when empty).
[ ${#patches[@]} -gt 0 ] || exit 0

# True when the patch's own target files already contain everything it
# introduces: identifiers of 12+ characters on added lines that no removed line
# uses -- long enough to be specific to the change, so a random match cannot
# fake one. Measured on 0002-arm64ec-x64-debug-registers: 22 of 22 present in
# the hand-ported tree.
patch_superseded() {
    local p="$1" id target missing=0 any=0
    local added removed targets
    added=$(grep '^+' "$p" | grep -v '^+++' | sed 's/^+//' \
            | grep -oE '[A-Za-z_][A-Za-z0-9_]{11,}' | sort -u)
    removed=$(grep '^-' "$p" | grep -v '^---' | sed 's/^-//' \
              | grep -oE '[A-Za-z_][A-Za-z0-9_]{11,}' | sort -u)
    targets=$(grep '^+++ ' "$p" | sed 's|^+++ b/||')
    [ -n "$added" ] && [ -n "$targets" ] || return 1
    for id in $added; do
        printf '%s\n' "$removed" | grep -qxF "$id" && continue
        any=1
        local found=0
        for target in $targets; do
            if [ -f "$F/$target" ] && grep -qF "$id" "$F/$target"; then found=1; break; fi
        done
        [ "$found" = 1 ] || { missing=1; break; }
    done
    [ "$any" = 1 ] && [ "$missing" = 0 ]
}
if [ "${1:-}" = --revert ]; then
    for ((i = ${#patches[@]} - 1; i >= 0; i--)); do
        p="${patches[$i]}"
        if git -C "$F" apply --reverse --check "$p" 2>/dev/null; then
            git -C "$F" apply --reverse "$p"
            echo "fex-patches: reverted $(basename "$p")"
        fi
    done
    exit 0
fi
for p in "${patches[@]}"; do
    if git -C "$F" apply --reverse --check "$p" 2>/dev/null; then
        echo "fex-patches: $(basename "$p") already applied"
    elif git -C "$F" apply --check "$p" 2>/dev/null; then
        git -C "$F" apply "$p"
        echo "fex-patches: applied $(basename "$p")"
    elif patch_superseded "$p"; then
        # The working tree can supersede a patch: madeira's own FEX work lives
        # in the checkout (the fh6-fex wcp source) and has hand-ported, extended
        # versions of some patches in it, which makes the patch file unappliable
        # while containing everything the patch introduces. When every long
        # identifier the patch adds is already in the patch's own target files,
        # skipping changes nothing. Anything else stays fatal: a patch that does
        # not apply and is not present would silently drop a change.
        echo "fex-patches: $(basename "$p") already present (the working tree supersedes it)"
    else
        echo "fex-patches: $(basename "$p") does not apply on FEX $(git -C "$F" rev-parse --short HEAD)" >&2
        exit 1
    fi
done
