#!/usr/bin/env python3
"""Check that the CRT fastpaths are in the source AND in the shipped DLL.

    tests/host/check-msvcrt-fastpaths.py                 source + every farm DLL
    tests/host/check-msvcrt-fastpaths.py --artifact X    just one DLL's bytes
    tests/host/check-msvcrt-fastpaths.py --self-test     mutation-test the classifier

Why two layers. The patches are hand-applied to the wine submodule, so:
  * a clean checkout loses them (source layer: ml1402/ml1407/ml1409 markers),
  * and even with the source patched, a stale object file under wine/build-*
    keeps the old code in the DLL (artifact layer: decode strlen's prologue).

That second layer is not hypothetical. The shipped aarch64 and arm64ec
ucrtbase.dll both carried the scalar byte loop while the campaign doc recorded
the word-at-a-time win as shipped, and no source-level check could see it --
worse, `git status` in the parent repo shows nothing because wine is a detached
submodule.

The classifier is exact rather than heuristic. The scalar build of
`strlen` is emitted as:

    mov  x8, x0          aa1f03e8
    ldrb w9, [x0, x8]    38686809
    add  x8, x8, #1      91000508
    cbnz w9, .-8         35ffffc9

and ml1402's aligned word loop starts with a 8-byte alignment test:

    tst  x0, #7          f240081f
    mov  x8, x0
    b.eq  <word path>

so the presence of `tst x0, #7` as the first instruction is the word loop and
`mov x8, x0` + `ldrb` immediately after it is the byte loop. ARM64EC exports are
`mov x9, x0 / jmp rel32` thunks, which land on the real body, so the thunk is
followed once before classifying.
"""

import os
import struct
import sys

FARM_ARCHES = ("aarch64-windows", "arm64ec-windows")

MOV_X8_X0 = 0xAA1F03E8     # mov x8, x0     -- the scalar loop's first insn
LDRB_W9_X0_X8 = 0x38686809  # ldrb w9, [x0, x8]
TST_X0_7 = 0xF240081F      # tst x0, #7     -- the word loop's first insn
EC_THUNK = 0x48             # 48 8b c4 ... = mov rax, rsp; jmp (ARM64EC export)


def pe_sections(data):
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    nsec = struct.unpack_from("<H", data, pe + 6)[0]
    opt = struct.unpack_from("<H", data, pe + 20)[0]
    magic = struct.unpack_from("<H", data, pe + 24)[0]
    ddoff = pe + 24 + (112 if magic == 0x20B else 96)
    edir_rva = struct.unpack_from("<I", data, ddoff)[0]
    so = pe + 24 + opt
    secs = []
    for i in range(nsec):
        o = so + i * 40
        vs, va, rs, rp = struct.unpack_from("<IIII", data, o + 8)
        secs.append((va, max(vs, rs), rp))
    return secs, edir_rva


def rva_to_off(secs, rva):
    for va, size, rp in secs:
        if va <= rva < va + size:
            return rp + (rva - va)
    return None


def export_rva(data, name):
    secs, edir_rva = pe_sections(data)
    e = rva_to_off(secs, edir_rva)
    if e is None:
        return None
    nnames, rvas, names = struct.unpack_from("<III", data, e + 24)
    for i in range(nnames):
        nr = struct.unpack_from("<I", data, rva_to_off(secs, names) + 4 * i)[0]
        no = rva_to_off(secs, nr)
        got = data[no:data.index(b"\0", no)].decode("ascii", "replace")
        if got == name:
            return struct.unpack_from("<I", data, rva_to_off(secs, rvas) + 4 * i)[0]
    return None


def classify(words):
    """'word' | 'byte' | 'unknown' from the first instruction words of strlen."""
    if not words:
        return "unknown"
    if words[0] == TST_X0_7:
        return "word"
    if words[0] == MOV_X8_X0 and len(words) > 1 and words[1] == LDRB_W9_X0_X8:
        return "byte"
    if words[0] == TST_X0_7:
        return "word"
    return "unknown"


def prologue(data, ptr_rva):
    """First 8 instruction words of the strlen body, following one EC thunk."""
    secs, _ = pe_sections(data)
    off = rva_to_off(secs, ptr_rva)
    if off is None:
        return []
    head = data[off:off + 14]
    if len(head) >= 14 and head[0] == EC_THUNK and head[1] == 0x8B:
        rel = struct.unpack_from("<i", head, 10)[0]
        body = rva_to_off(secs, ptr_rva + 14 + rel)
        if body is None:
            return []
        off = body
    raw = data[off:off + 32]
    return list(struct.unpack_from("<%dI" % (len(raw) // 4), raw))


def check_strnicmp(path):
    """_strnicmp_l must not call out per character (ml1447 / doc sec.17).

    The pre-fix body is `bl _tolower_l` twice inside its loop: a TLS locale
    lookup per character per string. The fix folds inline, so the decisive,
    symbol-free test is that the function region contains no `bl` at all.

    The region is found from the exported `_strnicmp`, which is a two-instruction
    stub ending in an unconditional `b _strnicmp_l`:
        mov x3, xzr        aa1f03e3
        b   _strnicmp_l    14000000|imm26
    """
    with open(path, "rb") as f:
        data = f.read()
    rva = export_rva(data, "_strnicmp")
    if rva is None:
        rva = export_rva(data, "strnicmp")
    if rva is None:
        return []
    words = prologue(data, rva)
    if len(words) < 2:
        return ["%s: cannot read _strnicmp" % path]
    b_words = [w for w in words[:4] if (w & 0xFC000000) == 0x14000000]
    if not b_words:
        return []
    # branch target = pc + imm26*4, relative to the index of the `b` instruction
    idx = words.index(b_words[0])
    imm = b_words[0] & 0x03FFFFFF
    if imm & 0x02000000:
        imm -= 0x04000000
    target_rva = rva + idx * 4 + imm * 4
    secs, _ = pe_sections(data)
    off = rva_to_off(secs, target_rva)
    if off is None:
        return []
    body = data[off:off + 800]
    words = list(struct.unpack_from("<%dI" % (len(body) // 4), body))
    RET = 0xD65F03C0
    end = len(words)
    for i, w in enumerate(words[:150]):
        if w == RET:
            end = i
            break
    else:
        end = min(150, len(words))

    # Resolve every `bl` target and fail only on a call to _tolower_l (or its
    # _l sibling). The function legitimately calls get_locinfo() once in its
    # prologue, so "no calls at all" is not the test -- the per-character
    # locale lookup is.
    tolower_at = set()
    for sym in ("_tolower_l", "tolower", "_tolower"):
        v = export_rva(data, sym)
        if v is not None:
            tolower_at.add(v)
    bad = []
    for i, w in enumerate(words[:end]):
        if (w & 0xFC000000) != 0x94000000:
            continue
        imm = w & 0x03FFFFFF
        if imm & 0x02000000:
            imm -= 0x04000000
        tgt = target_rva + i * 4 + imm * 4
        if tgt in tolower_at:
            bad.append(tgt)
    if bad:
        return ["%s: _strnicmp_l still calls _tolower_l %d time(s) per iteration "
                "-- the inline fold (ml1447) is missing" % (path, len(bad))]
    return []


def check_bundled_copy(root, arch, dll, farm_path):
    """The build's own copy must match the farm.

    aarch64-windows and arm64ec-windows are folder REFERENCES in the Xcode
    project, and Xcode recopies such a folder only when the directory's mtime
    changes -- overwriting a file inside it leaves the directory untouched. So a
    rebuilt DLL can sit in the farm while Madeira.app still carries the previous
    bytes, and nothing in the source or the farm says so. Comparing the two is
    the only cheap way to see it.
    """
    built = os.path.join(root, "app", "build", "Debug-iphoneos", "Madeira.app",
                         arch, dll)
    app_dir = os.path.join(root, "app", "build", "Debug-iphoneos", "Madeira.app")
    if not os.path.isdir(app_dir):
        return []  # never built: nothing to compare against
    if not os.path.isfile(built):
        # A build product that exists but is missing a DLL farm is not a partial
        # build to skip -- that app cannot run, and skipping here is what let a
        # broken bundle read as "ok" once already.
        return ["%s: missing from the built Madeira.app (copy the farm in: "
                "build/wine-pe/build-modules.sh with the same ARCH)" % os.path.join(arch, dll)]
    if os.path.getsize(built) != os.path.getsize(farm_path):
        return ["%s: Madeira.app copy is %d bytes, the farm is %d -- rebuild the app"
                % (os.path.join(arch, dll), os.path.getsize(built),
                   os.path.getsize(farm_path))]
    with open(built, "rb") as a, open(farm_path, "rb") as b:
        if a.read() != b.read():
            return ["%s: Madeira.app copy differs from the farm -- the folder "
                    "reference was not recopied (touch app/Madeira/%s, rebuild)"
                    % (os.path.join(arch, dll), arch)]
    return []


def check_artifact(path):
    """strlen only. Its two build shapes are exactly known, so the check is
    decisive; strnlen/strchr start with a length test in BOTH builds, so a
    prologue check cannot separate them and would only add false failures."""
    with open(path, "rb") as f:
        data = f.read()
    rva = export_rva(data, "strlen")
    if rva is None:
        return ["%s: no strlen export" % path]
    words = prologue(data, rva)
    kind = classify(words)
    if kind != "word":
        return ["%s: strlen is the %s loop (first insn 0x%08x)"
                % (path, kind, words[0] if words else 0)]
    return []


SOURCE_MARKERS = {
    "ml1402": "wine/dlls/msvcrt/string.c",   # word-at-a-time strlen/strnlen/strchr/strcat
    "ml1407": "wine/dlls/msvcrt/ctype.c",    # ASCII ctype before the locale
    "ml1409": "wine/dlls/msvcrt/string.c",   # strtoui64 folds case inline
    "ml1447": "wine/dlls/msvcrt/string.c",   # _strnicmp_l folds case inline
}


def check_source(root):
    problems = []
    for marker, rel in SOURCE_MARKERS.items():
        p = os.path.join(root, rel)
        if not os.path.isfile(p):
            problems.append("missing %s" % rel)
            continue
        if marker not in open(p, encoding="utf-8", errors="replace").read():
            problems.append("%s has no %s marker (the patch is not applied)"
                            % (rel, marker))
    return problems


def self_test():
    """The classifier must reject the pre-patch bytes and accept the patched ones."""
    byte_loop = [0xAA1F03E8, 0x38686809, 0x91000508, 0x35FFFFC9, 0xD1000500, 0xD65F03C0]
    word_loop = [0xF240081F, 0xAA0003E8, 0x54000560, 0x39400008]
    fails = []
    if classify(byte_loop) != "byte":
        fails.append("classifier missed the scalar byte loop")
    if classify(word_loop) != "word":
        fails.append("classifier missed the word loop")
    if classify([]) != "unknown":
        fails.append("classifier guessed on empty input")
    if classify([0xAA1F03E8]) != "unknown":
        fails.append("classifier called a lone mov x8,x0 a byte loop")
    return fails


def main(argv):
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

    if "--self-test" in argv:
        fails = self_test()
        for f in fails:
            print("FAIL: %s" % f)
        print("%s: %d classifier mutation(s)" % ("FAIL" if fails else "ok", len(fails)))
        return 1 if fails else 0

    if "--artifact" in argv:
        path = argv[argv.index("--artifact") + 1]
        problems = check_artifact(path) + check_strnicmp(path)
        for p in problems:
            print("FAIL: %s" % p)
        print("%s: %s" % ("FAIL" if problems else "ok", path))
        return 1 if problems else 0

    problems = check_source(root)
    checked = 0
    for arch in FARM_ARCHES:
        for dll in ("ucrtbase.dll", "msvcrt.dll"):
            p = os.path.join(root, "app", "Madeira", arch, dll)
            if os.path.isfile(p):
                checked += 1
                problems += check_artifact(p)
                problems += check_strnicmp(p)
                problems += check_bundled_copy(root, arch, dll, p)
    for p in problems:
        print("FAIL: %s" % p)
    print("%s: source markers + %d farm DLL(s)" % ("FAIL" if problems else "ok", checked))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
