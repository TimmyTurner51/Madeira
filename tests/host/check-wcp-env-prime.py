#!/usr/bin/env python3
"""ml1214: an installed component's environment must reach the launch.

The bug this pins: `WCPLaunchEnvironmentStore` was filled only as a side effect
of `WCPComponentsModel` being created, and that model is created only by the
Components settings screen or an install. A game launched without opening that
screen exported nothing -- so a `.wcp` that set `FEX_SMCCHECKS=full` ran under
FEX's own default `SMCChecks=mtrack`, which no DroidDeck run has used.

Evidence from the device: the FH6 FEX component (installed 2026-11-17 21:24,
environment FEX_SMCCHECKS=full) and the 2026-11-18 22:44 launch log line
"[wcp-env] no enabled component exports an environment".

These checks are textual because the invariant is structural:
  1. the store loads state.json itself instead of waiting for the model;
  2. it caches the answer so a legitimately empty result does not re-read;
  3. the merge matches the model's (enabled only, ordered by id, later id wins);
  4. the path it reads is the model's state.json;
  5. the empty log line says why it was empty.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
COMPONENTS = ROOT / "app/Madeira/WCPComponents.swift"
LIBRARY = ROOT / "app/Madeira/Library.swift"

failures: list[str] = []


def check(condition: bool, message: str) -> None:
    if not condition:
        failures.append(message)


def body_of(text: str, signature: str) -> str:
    """Return the text from `signature` to the end of its brace block."""
    start = text.find(signature)
    if start < 0:
        return ""
    depth = 0
    seen = False
    for index in range(start, len(text)):
        char = text[index]
        if char == "{":
            depth += 1
            seen = True
        elif char == "}":
            depth -= 1
            if seen and depth == 0:
                return text[start:index + 1]
    return text[start:]


def main() -> int:
    components = COMPONENTS.read_text()
    library = LIBRARY.read_text()

    store = body_of(components, "final class WCPLaunchEnvironmentStore")
    check(store != "", "WCPLaunchEnvironmentStore not found")

    # 1. entries is not a bare return of a possibly-unprimed cache.
    entries = body_of(store, "var entries:")
    check(entries != "", "WCPLaunchEnvironmentStore.entries not found")
    check("mergedEnvironmentFromDisk()" in entries,
          "entries must load state.json itself when nothing primed it (ml1214)")

    # 2. a published empty value is a real answer: `set` must mark it primed.
    setter = body_of(store, "func set(")
    check("primed = true" in setter,
          "set() must mark the store primed, or an empty publish would re-read disk")

    # 3. the merge rule: enabled filter, id ordering, later id wins, and the
    #    component token resolved identically on both paths.
    disk = body_of(store, "static func mergedEnvironmentFromDisk()")
    check("components.filter(\\.enabled)" in disk,
          "disk merge must filter to enabled components")
    check("sorted(by: { $0.id < $1.id })" in disk,
          "disk merge must order by id so a later id wins")
    check("merged[name] =" in disk,
          "disk merge must let a later id overwrite an earlier one")

    model_merge = body_of(components, "var launchEnvironment:")

    def merge_rule(text: str) -> list[str]:
        """Just the merge statements, with spelling differences removed."""
        keep = []
        for line in text.splitlines():
            statement = re.sub(r"\s+", "", line)
            if (statement.startswith("varmerged:")
                    or statement.startswith("forcomponentin")
                    or statement.startswith("for(name,value)in")
                    or statement.startswith("returnmerged.")):
                # `Self.` and the type name are the same thing in a static
                # context; the nil-coalesce only exists on the Decodable side.
                keep.append(statement
                            .replace("??[:]", "")
                            .replace("WCPLaunchEnvironmentStore.resolveComponentToken", "resolveComponentToken")
                            .replace("Self.resolveComponentToken", "resolveComponentToken"))
        return keep

    check("components.filter(\\.enabled)" in model_merge,
          "model merge must still filter to enabled components")
    check("sorted(by: { $0.id < $1.id })" in model_merge,
          "model merge must still order by id")
    check(merge_rule(model_merge) == merge_rule(disk),
          "the two merges must be the same rule; they have drifted apart: "
          f"{merge_rule(model_merge)} vs {merge_rule(disk)}")

    # ml1216: both merges resolve ${component}, or a package that points at its
    # own payload works from one path and not the other.
    check("resolveComponentToken" in model_merge,
          "the model merge must resolve the ${component} token")
    check("resolveComponentToken" in disk,
          "the disk merge must resolve the ${component} token")

    token = body_of(store, "static func resolveComponentToken(")
    check(token != "", "resolveComponentToken not found")
    check('value.contains("${component}")' in token,
          "the token must be matched exactly")
    check('replacingOccurrences(of: "${component}"' in token,
          "the token must be replaced with the component folder")
    check('appendingPathComponent("Components", isDirectory: true)' in token
          and "appendingPathComponent(componentID, isDirectory: true)" in token,
          "the token must expand to Documents/Components/<id>")

    # 4. the store reads the same file the model writes.
    model_path = body_of(components, "static var root:")
    check('appendingPathComponent("Components"' in model_path,
          "model root must still be Documents/Components")
    check('appendingPathComponent("state.json")' in body_of(components, "static var stateFile:"),
          "model stateFile must still be state.json")
    check('appendingPathComponent("Components", isDirectory: true)' in disk,
          "store must read Documents/Components")
    check('appendingPathComponent("state.json")' in disk,
          "store must read state.json")

    # 5. an empty answer is explained, not just asserted.
    check("[wcp-env] no enabled component exports an environment" in library,
          "the empty [wcp-env] line disappeared")
    check("installedComponentCount()" in library and "enabledComponentCount()" in library,
          "the empty [wcp-env] line must report how many components exist and are enabled")

    # 6. The export still happens before configureLaunch(), which returns early
    #    for a Dock-launched Steam game -- exactly the FH6 case. Match the call
    #    as a statement: the comment above it names configureLaunch() too.
    apply = body_of(library, "func applyEnvironment()")
    export_at = apply.find("WCPLaunchEnvironmentStore.shared.entries")
    call = re.search(r"^\s*configureLaunch\(\)", apply, re.MULTILINE)
    check(export_at >= 0, "applyEnvironment no longer reads the component environment")
    check(call is None or (export_at >= 0 and export_at < call.start()),
          "the component environment must be exported before configureLaunch() runs")

    if failures:
        print(f"FAIL: {len(failures)} check(s)")
        for failure in failures:
            print(f"  - {failure}")
        return 1
    print("ok: component environment is primed from state.json before a launch")
    return 0


if __name__ == "__main__":
    sys.exit(main())
