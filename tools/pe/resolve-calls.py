#!/usr/bin/env python3
"""Find an imported API's call sites and the string arguments set up for them.

This exists because of a specific FH6 result: VirtualAlloc, VirtualProtect and
VirtualQuery are imported but never called through their IAT slots, while
GetProcAddress is called. So the protector resolves its own memory APIs by name at
run time and calls the returned pointer -- which is why IAT-based instrumentation of
VirtualAlloc could never have fired.

The follow-on question is "which names does it resolve?", and that is answerable
statically: walk back from each call site for the register setup, resolve any
rip-relative lea to its string, and print it.

Linear disassembly is not usable (it desyncs on padding), so the backward walk is a
byte scan for the lea encodings and then a bounds check on the target string.

Usage:
  tools/pe/resolve-calls.py GetProcAddress
  tools/pe/resolve-calls.py --arg 2 GetProcAddress     # only the rdx (name) argument
"""
import argparse
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PE = ROOT / "Reference/forzahorizon6.exe"

# lea r64, [rip+disp32]: 48/4c 8d modrm(05,0d,15,1d,25,2d,35,3d|45,4d,55,5d)
LEA_MODRM = {0x05: "rax", 0x0D: "rcx", 0x15: "rdx", 0x1D: "rbx",
             0x25: None, 0x2D: "rbp", 0x35: "rsi", 0x3D: "rdi",
             0x45: "r8", 0x4D: "r9"}
# mov r64, r/m64 forms are not needed here; the name is always lea'd.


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


def read_cstr(data, secs, rva, limit=120):
    off = rva_to_off(secs, rva)
    if off is None:
        return None
    end = data.find(b"\0", off, off + limit)
    if end < 0:
        return None
    raw = data[off:end]
    if not raw or any(c < 0x20 or c > 0x7E for c in raw):
        return None
    return raw.decode("latin-1")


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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("api")
    ap.add_argument("--pe", default=str(DEFAULT_PE))
    ap.add_argument("--back", type=int, default=48, help="bytes of setup to walk back")
    ap.add_argument("--arg", type=str, default=None,
                    help="only report this register's setup (e.g. rdx for the name)")
    args = ap.parse_args()

    data, image_base, secs, dd = parse_pe(args.pe)
    iat = build_iat(data, secs, dd)
    text = [s for s in secs if s["name"] == ".text"][0]
    blob = data[text["rptr"]:text["rptr"] + text["rsize"]]
    tva = text["va"]

    slots = {slot for slot, name in iat.items()
             if name.split("!", 1)[1].lower() == args.api.lower()}
    if not slots:
        print("%s is not imported" % args.api)
        return 1

    # thunks anywhere in .text that jump to one of those slots
    thunks = {}
    for i in range(len(blob) - 6):
        if blob[i] == 0xFF and blob[i + 1] == 0x25:
            dst = tva + i + 6 + struct.unpack_from("<i", blob, i + 2)[0]
            if dst in slots:
                thunks[tva + i] = dst
    # also allow a direct `ff 15` call
    directs = {}
    for i in range(len(blob) - 6):
        if blob[i] == 0xFF and blob[i + 1] == 0x15:
            dst = tva + i + 6 + struct.unpack_from("<i", blob, i + 2)[0]
            if dst in slots:
                directs[tva + i] = dst

    sites = []
    for i in range(len(blob) - 5):
        if blob[i] != 0xE8:
            continue
        dst = tva + i + 5 + struct.unpack_from("<i", blob, i + 1)[0]
        if dst in thunks or dst in directs:
            sites.append(tva + i)
    # The direct form is itself a call site (many APIs here are called this way
    # without any thunk), so it must be counted or the list comes back empty.
    sites.extend(sorted(directs))
    sites = sorted(set(sites))

    print("%s: %d thunk(s), %d direct call(s), %d call site(s)"
          % (args.api, len(thunks), len(directs), len(sites)))

    for site in sites:
        print("\n  call at 0x%08x" % site)
        lo = max(0, site - tva - args.back)
        hi = site - tva
        found = 0
        for i in range(lo, hi - 6):
            b0 = blob[i]
            if b0 not in (0x48, 0x4C) or blob[i + 1] != 0x8D:
                continue
            modrm = blob[i + 2]
            if modrm not in LEA_MODRM or LEA_MODRM[modrm] is None:
                continue
            reg = LEA_MODRM[modrm]
            if args.arg and reg != args.arg:
                continue
            disp = struct.unpack_from("<i", blob, i + 3)[0]
            tgt = tva + i + 7 + disp
            s = read_cstr(data, secs, tgt)
            if s is None:
                continue
            print("     -%3d  0x%08x  lea %-3s -> 0x%x  \"%s\""
                  % (hi - i, tva + i, reg, tgt, s))
            found += 1
        if not found:
            print("     (no lea'd string in the %d bytes before the call)" % args.back)
    return 0


if __name__ == "__main__":
    sys.exit(main())
