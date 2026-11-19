#!/usr/bin/env python3
"""ml1215: the fault report must compare BOTH views of the guest's code page.

Why this exists. On iOS a PE image page cannot be granted W+X, so FEX does not
decode guest code from the PE mapping. It decodes through a fetch alias that
`ml1270` calls the pool copy: an x64 store to such a page is Mach-emulated into
that copy, and `IosJitSMCFetch` hands the decoder the copy's address. Guest code
that a program rewrites in place is therefore only visible to FEX if the store
reached the copy.

FH6 dies at `image+0x537099c` on `ea e9 6b e6 ...`, which is not a decodable
x86 instruction (`ea` is a far jump, invalid in long mode). Two readings fit:
the protector has not written the plaintext yet, or it wrote the PE view and the
pool copy kept the ciphertext. The `ml333` diagnostic could not tell them apart
because it printed the pool copy alone -- identical bytes on both sides look the
same as "the PE view was decrypted and the copy was not".

So the fault report must read the guest address AND the fetch alias and say
whether they agree. These checks are textual: the value is in the diagnostic
being present, dual-sourced, and explicit about which answer it gives.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "build/ntdll-unix/signal_arm64_ios.c"

failures: list[str] = []


def check(condition: bool, message: str) -> None:
    if not condition:
        failures.append(message)


def main() -> int:
    if not SOURCE.exists():
        print(f"FAIL: {SOURCE} is missing")
        return 1
    text = SOURCE.read_text()

    start = text.find("[code-split]")
    check(start >= 0, "the [code-split] diagnostic is gone")
    if start < 0:
        print(f"FAIL: {len(failures)} check(s)")
        for failure in failures:
            print(f"  - {failure}")
        return 1

    # The block that emits it: back up to the enclosing brace scope.
    block_start = text.rfind("{", 0, text.rfind("{", 0, start))
    block = text[block_start:text.find("[guest-code] rev=ml333 pool_rip", start)]

    # 1. Both sources are read.
    check("ios_jit_translate_addr( (void *)cs[0] )" in block,
          "the diagnostic must resolve the fetch alias for the guest RIP")
    check(re.search(r"\(mach_vm_address_t\)cs\[0\],\s*sizeof\(pe_code\)", block) is not None,
          "the diagnostic must read the GUEST (PE) address, not only the alias")
    check(re.search(r"\(mach_vm_address_t\)pool_rip,\s*sizeof\(pool_code\)", block) is not None,
          "the diagnostic must read the fetch alias (pool copy)")

    # 2. It states a verdict rather than leaving two dumps to be eyeballed.
    check("memcmp( pe_code, pool_code" in block,
          "the diagnostic must compare the two readings")
    check(re.search(r'agree=%s', block) is not None,
          "the diagnostic must print an agree= verdict")

    # 3. Both readings are printed, so a split can be read off the log.
    check(re.search(r'"\[code-split\]\s+PE\s+:', block) is not None,
          "the PE bytes must be printed")
    check(re.search(r'"\[code-split\]\s+POOL:', block) is not None,
          "the pool bytes must be printed")

    # 4. A fault path must not flood: the block is capped.
    check(re.search(r"SplitCount\s*<\s*\d+", block) is not None,
          "the diagnostic must be rate-capped; this runs on a fatal path")

    # 5. The unreadable case is named, not silently skipped -- an absent line is
    #    otherwise indistinguishable from a matching one.
    check("unreadable" in block, "each unreadable source must be named")
    check("identity" in block, "an identity translate must be named")

    # 6. ml333's line still exists for continuity with every earlier log.
    check("[guest-code] rev=ml333 pool_rip=" in text,
          "the ml333 [guest-code] line must survive so older logs stay comparable")

    if failures:
        print(f"FAIL: {len(failures)} check(s)")
        for failure in failures:
            print(f"  - {failure}")
        return 1
    print("ok: the fault report compares the PE view with the pool copy")
    return 0


if __name__ == "__main__":
    sys.exit(main())
