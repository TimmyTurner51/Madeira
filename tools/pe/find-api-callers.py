#!/usr/bin/env python3
"""Find every call site of a named imported API in forzahorizon6.exe.

The question this answers for FH6: the fault entry is still ciphertext when it is
called, so either something decrypts .text in place (and therefore has to make it
writable first) or the decrypted bodies live somewhere else entirely. Finding the
call sites of VirtualProtect / NtProtectVirtualMemory decides which, and a caller
that switches a code page to RWX and then writes it is the decryptor.

Resolution goes through the real chain rather than guessing:
  call rel32 -> thunk in .text (rva < 0x10000) -> jmp qword [rip+disp] -> IAT slot
                                                 -> name from the import directory

Usage:
  tools/pe/find-api-callers.py VirtualProtect
  tools/pe/find-api-callers.py --list | head        # every name that has a thunk
"""
import argparse
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PE = ROOT / "Reference/forzahorizon6.exe"


def parse_pe(path):
    data = Path(path).read_bytes()
    e = struct.unpack_from("<I", data, 0x3C)[0]
    nsec = struct.unpack_from("<H", data, e + 6)[0]
    optsz = struct.unpack_from("<H", data, e + 20)[0]
    opt = e + 24
    magic = struct.unpack_from("<H", data, opt)[0]
    image_base = struct.unpack_from("<Q", data, opt + 24)[0] if magic == 0x20B \
        else struct.unpack_from("<I", data, opt + 28)[0]
    dd = opt + (112 if magic == 0x20B else 96)
    secs, off = [], opt + optsz
    for i in range(nsec):
        name = data[off + i * 40:off + i * 40 + 8].rstrip(b"\0").decode("latin-1")
        vsize, va, rsize, rptr = struct.unpack_from("<IIII", data, off + i * 40 + 8)
        chars = struct.unpack_from("<I", data, off + i * 40 + 36)[0]
        secs.append(dict(name=name, va=va, vsize=vsize, rsize=rsize, rptr=rptr, chars=chars))
    return data, image_base, secs, dd


def rva_to_off(secs, rva):
    for s in secs:
        if s["va"] <= rva < s["va"] + s["rsize"]:
            return s["rptr"] + (rva - s["va"])
    return None


def build_iat(data, secs, dd):
    imp_rva = struct.unpack_from("<I", data, dd + 8)[0]
    base = rva_to_off(secs, imp_rva) if imp_rva else None
    if base is None:
        return {}
    out, i = {}, 0
    while True:
        desc = data[base + i:base + i + 20]
        if len(desc) < 20:
            break
        oft, _ts, _fc, nrva, first = struct.unpack("<IIIII", desc)
        if not any((oft, nrva, first)):
            break
        dll_off = rva_to_off(secs, nrva)
        if dll_off is None:
            break
        dll = data[dll_off:data.index(b"\0", dll_off)].decode("latin-1")
        thunk = oft or first
        j = 0
        while True:
            toff = rva_to_off(secs, thunk + j * 8)
            if toff is None:
                break
            ent = struct.unpack_from("<Q", data, toff)[0]
            if ent == 0:
                break
            if ent & (1 << 63):
                name = "ordinal#%d" % (ent & 0xFFFF)
            else:
                hoff = rva_to_off(secs, (ent & 0x7FFFFFFF) + 2)
                name = "?" if hoff is None else data[hoff:data.index(b"\0", hoff)].decode("latin-1")
            out[first + j * 8] = "%s!%s" % (dll, name)
            j += 1
        i += 20
    return out


def build_thunks(data, secs):
    """thunk rva -> iat slot rva, for every `ff 25 disp32` in .text.

    NOTE: this image's import thunks are NOT in the low page. They sit around
    rva 0x54f2xxx (the doc's `0x1454F21B9` hook thunk is one of them), so the
    scan has to cover all of .text. A low-page-only scan silently reports
    "imported but never called" for every API -- which is exactly the kind of
    false negative this file exists to avoid.
    """
    text = [s for s in secs if s["name"] == ".text"][0]
    blob = data[text["rptr"]:text["rptr"] + text["rsize"]]
    out = {}
    for i in range(len(blob) - 6):
        if blob[i] == 0xFF and blob[i + 1] == 0x25:
            disp = struct.unpack_from("<i", blob, i + 2)[0]
            src = text["va"] + i
            out[src] = src + 6 + disp
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("names", nargs="*")
    ap.add_argument("--pe", default=str(DEFAULT_PE))
    ap.add_argument("--list", action="store_true")
    args = ap.parse_args()

    data, image_base, secs, dd = parse_pe(args.pe)
    iat = build_iat(data, secs, dd)
    thunks = build_thunks(data, secs)

    if args.list:
        for slot, name in sorted(iat.items(), key=lambda kv: kv[1]):
            print("0x%08x %s" % (slot, name))
        print("\n%d slots, %d thunks" % (len(iat), len(thunks)), file=sys.stderr)
        return 0

    wanted = [n.lower() for n in args.names]
    # slot -> name for the requested functions
    interesting = {slot: name for slot, name in iat.items()
                   if any(w in name.lower().split("!", 1)[1] for w in wanted)}
    if not interesting:
        print("none of %s appear in the import table" % (", ".join(args.names)))
        return 1

    for slot, name in sorted(interesting.items(), key=lambda kv: kv[1]):
        targets = {t for t, s in thunks.items() if s == slot}
        print("== %s  iat slot 0x%x  thunk(s) %s" % (
            name, slot, ", ".join("0x%x" % t for t in sorted(targets)) or "(none)"))
        if not targets:
            print("   (imported but never called through a thunk)")
            print()
            continue
        calls = []
        for s in [x for x in secs if x["chars"] & 0x20000000]:
            blob = data[s["rptr"]:s["rptr"] + s["rsize"]]
            for i in range(len(blob) - 5):
                if blob[i] != 0xE8:
                    continue
                rel = struct.unpack_from("<i", blob, i + 1)[0]
                dst = s["va"] + i + 5 + rel
                if dst in targets:
                    calls.append(s["va"] + i)
        print("   %d call site(s)" % len(calls))
        for c in calls:
            print("     0x%08x" % c)
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
