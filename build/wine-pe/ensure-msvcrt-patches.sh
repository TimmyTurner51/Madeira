#!/bin/bash
# Apply the CRT fastpath patches to the wine submodule before a module build.
#
#   build/wine-pe/ensure-msvcrt-patches.sh          apply whatever is missing
#   build/wine-pe/ensure-msvcrt-patches.sh --check  change nothing; exit 1 if any is missing
#
# Why this exists (ml1447): the msvcrt/ucrtbase fastpaths live as .patch files in
# the fh6-fex-ios repo and are applied by hand, so a rebuild from a clean wine
# checkout silently drops them. That happened: the shipped aarch64 and arm64ec
# ucrtbase.dll both carried the scalar strlen byte loop while the campaign doc
# recorded the word-at-a-time win as shipped. The submodule is detached, so
# `git status` in the parent repo does not show it either -- nothing pointed at
# the regression. Build scripts call this first; tests/host/check-msvcrt-fastpaths.py
# then checks the bytes in the built DLL, not just the source.
set -eu

R="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
WINE="$R/wine"
CHECK=0
[ "${1:-}" = "--check" ] && CHECK=1

# Where the patches may live, in order: an explicit list, then the sibling
# fh6-fex-ios checkout (the source of truth today), then a copy in this repo.
IFS=':' read -r -a cand <<< "${MADEIRA_WINE_PATCH_PATHS:-$R/../fh6-fex-ios/wine:$R/build/wine-pe/patches}"
DIR=""
for d in "${cand[@]}"; do
    [ -n "$d" ] || continue
    if compgen -G "$d/*.patch" >/dev/null; then DIR="$d"; break; fi
done
if [ -z "$DIR" ]; then
    echo "ensure-msvcrt-patches: no patch directory found. Looked in:" >&2
    printf '  %s\n' "${cand[@]}" >&2
    echo "  set MADEIRA_WINE_PATCH_PATHS=/path/to/patches or the build will ship unpatched CRTs" >&2
    exit 1
fi

applied=(); present=(); failed=()
for p in "$DIR"/*.patch; do
    name="$(basename "$p")"
    if git -C "$WINE" apply --reverse --check -p1 "$p" >/dev/null 2>&1; then
        present+=("$name")
    elif git -C "$WINE" apply --check -p1 "$p" >/dev/null 2>&1; then
        if [ "$CHECK" = 1 ]; then
            failed+=("$name")
        elif git -C "$WINE" apply -p1 "$p"; then
            applied+=("$name")
        else
            failed+=("$name")
        fi
    else
        # Neither reverse-applies nor applies: the tree moved under the patch.
        failed+=("$name (does not apply: rebase the patch, do not skip it)")
    fi
done

[ ${#applied[@]} -eq 0 ] || echo "ensure-msvcrt-patches: applied ${applied[*]}"
[ ${#present[@]} -eq 0 ] || echo "ensure-msvcrt-patches: already applied ${present[*]}"
if [ ${#failed[@]} -gt 0 ]; then
    printf 'ensure-msvcrt-patches: MISSING %s\n' "${failed[@]}" >&2
    exit 1
fi
echo "ensure-msvcrt-patches: all patches present (dir $DIR)"
