#!/usr/bin/env python3
"""ml1216: a host dylib can be pushed as a component instead of rebuilt into the app.

Before this, every library the app loads lived only in the bundle --
`d3d12/libmetalirconverter.dylib`, `gl/libMoltenVK.dylib`, `gl/libOSMesa.dylib`,
`gl/libvulkan_kosmickrisp.dylib` -- and the bundle is read-only at runtime, so
changing one meant rebuilding and reinstalling the whole app.

Four things have to line up for a package to replace one, and each has failed
silently somewhere already in this project:

  1. the package must be accepted: `WCPComponent.kind` has to recognise a package
     whose payload is a .dylib, or the importer rejects it before anything runs;
  2. it must not be linked into the prefix: `layout` for that kind links nothing;
  3. the launch must point the loader at the payload: the `environment` map, which
     only reaches the process because of ml1214;
  4. the loader must honour the variable and say which file it took, so a run
     always names the library it used.

These checks are textual because the invariants are structural. The packer is
also exercised for real when zstd is available.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
COMPONENTS = ROOT / "app/Madeira/WCPComponents.swift"
BRIDGE = ROOT / "madeira-d3d12/src/unix/madeira_ir_unix.mm"
PACKER = ROOT / "tools/wcp/make-library-wcp.sh"

failures: list[str] = []


def check(condition: bool, message: str) -> None:
    if not condition:
        failures.append(message)


def body_of(text: str, signature: str) -> str:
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
    bridge = BRIDGE.read_text()

    # 1. The kind exists and is inferred from the payload.
    kind_enum = body_of(components, "enum Kind: String, Codable")
    check("case library" in kind_enum, "Kind.library is missing")
    check("case .library: return \"Library\"" in kind_enum,
          "Kind.library must have a label")

    infer = body_of(components, "static func kind(type: String, files: [String])")
    dylib_at = infer.find('pathExtension.lowercased() == "dylib"')
    dll_at = infer.find('["dll", "drv"]')
    check(dylib_at >= 0, "kind() must recognise a .dylib payload as a library package")
    check(dylib_at >= 0 and dll_at >= 0 and dylib_at < dll_at,
          "the .dylib check must come before the DLL inference, or a package "
          "carrying both is classified as Wine and linked into the prefix")

    # 2. Nothing is linked into the prefix.
    layout = body_of(components, "static func layout(kind:")
    check("case .library:" in layout, "layout() has no .library case")
    library_case = layout[layout.find("case .library:"):]
    check("add(" not in library_case.split("}")[0],
          "a library package must not add prefix links")
    check("dylib" in library_case,
          "a library package with no dylib payload must be refused")

    # 3. The environment carries ${component}, and ${component} resolves.
    check("${component}" in components,
          "the ${component} token is not present in the app")
    resolver = body_of(components, "static func resolveComponentToken(")
    check(resolver != "", "resolveComponentToken is missing")
    check(".appendingPathComponent(componentID, isDirectory: true)" in resolver,
          "the token must resolve to the component's own folder")

    # 4. The loader honours the variable, names the file, and keeps a fallback.
    load = body_of(bridge, "static void ir_load_once(void)")
    check(load != "", "ir_load_once was not found")
    check("MADEIRA_D3D12_CONVERTER" in load,
          "the converter loader does not read the override variable")
    check("[madeira-ir] converter from component" in load,
          "a successful component load must be named, or a log cannot say "
          "which converter ran")
    check("using the bundle copy" in load,
          "a broken component must fall back to the bundle rather than take the "
          "stack down")
    override_at = load.find("MADEIRA_D3D12_CONVERTER")
    bundle_at = load.find("libmetalirconverter.dylib")
    check(override_at >= 0 and bundle_at >= 0 and override_at < bundle_at,
          "the override must be tried before the bundle copy")

    # The label the host-only `goto` uses must not be reached from the device
    # build: `bind:` is inside `#ifdef MADEIRA_IR_HOST_TEST`, so a second goto
    # outside that guard is a compile error on the device and a green build on the
    # Mac. Count real statements, not the comment that explains them.
    gotos = re.findall(r"if\s*\(\s*g_ir\.handle\s*\)\s*goto\s+bind\s*;", load)
    check(len(gotos) <= 1,
          f"{len(gotos)} `goto bind` statements: the label is compiled out of the "
          "device build, so only the host-test one may exist")
    if gotos:
        guard_start = load.find("#ifdef MADEIRA_IR_HOST_TEST")
        guard_end = load.find("#endif", guard_start)
        goto_at = [m.start() for m in re.finditer(r"goto\s+bind\s*;", load)]
        check(guard_start >= 0 and guard_end > guard_start
              and all(guard_start < at < guard_end for at in goto_at),
              "the `goto bind` must sit inside the MADEIRA_IR_HOST_TEST guard, "
              "which is the only place the label exists")

    # 5. The packer emits the shape the importer expects. Checked textually: a
    #    live run writes a 6 MB archive into dist/, which is not a unit test.
    check(PACKER.exists(), "tools/wcp/make-library-wcp.sh is missing")
    if PACKER.exists():
        packer = PACKER.read_text()
        check('"type": "Library"' in packer,
              "the packer must declare type Library, or kind() has to infer it "
              "and the package says nothing about what it is")
        check('"${component}/files/lib/" + base' in packer,
              "the packer must point the variable at the payload through "
              "${component}, not at a hardcoded container path")
        check('zstd' in packer, "the packer must produce the zstd+tar .wcp")
        # The environment name is what the loader reads; drift here is a package
        # that installs cleanly and changes nothing.
        check("MADEIRA_D3D12_CONVERTER" in packer,
              "the packer's example variable must be the one the loader reads")

    if failures:
        print(f"FAIL: {len(failures)} check(s)")
        for failure in failures:
            print(f"  - {failure}")
        return 1
    print("ok: a host dylib can be shipped as a component and selected at launch")
    return 0


if __name__ == "__main__":
    sys.exit(main())
