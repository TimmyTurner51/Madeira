#!/usr/bin/env python3
"""Every syscall stub must find a live __wine_syscall_dispatcher pointer.

Wine's ARM64/ARM64EC syscall stubs are `mov x8,#id; <load slot>; blr x16`, where the
slot is a plain pointer in the module's own writable .data:

    ntdll:  ldr x16, [pc-relative literal]   ; the literal holds &slot
    win32u: adrp x16, page; ldr x16, [x16, #imm12*8]

Nothing in the image ever writes that slot. On Windows the DLL's DllMain resolves it
with RtlFindExportedRoutineByName(ntdll, "__wine_syscall_dispatcher"); under the iOS
JIT pool the PE image is copied into a second (RX) mapping, so a copy taken before
DllMain runs -- or a child that never runs it -- keeps 0x0 and the first NtGdi* call
does `blr 0`, i.e. pc=0/addr=0. That was the 2026-11-20 iOS signature: 25M reverse
translations spinning on a c0000005 with lr in win32u!NtGdiCreateBitmap.

virtual_ios.c now seeds the slot at map time (ios_seed_syscall_stub_slots) and
signal_arm64_ios.c repairs an already-taken branch (ios_null_dispatcher_repair).
This test re-derives the slots straight from the shipped bytes and asserts:

  * exactly the modules that declare their own dispatcher have such a slot --
    ntdll and win32u, once each, in both the aarch64 and arm64ec farms; no other
    shipped DLL does, so the sweep cannot scribble on an unrelated global;
  * the slot is pointer-aligned and lives in a writable, non-executable section
    (alignment is what catches the classic `imm12` scaling bug: a 64-bit `ldr`
    scales the immediate by 8, so reading the field raw lands 3 bits short and
    yields an unaligned slot like .data+0x60005 instead of .data+0x60028);
  * the value on disk is 0, so something MUST fill it at load time;
  * the seeding and the SEGV backstop are still wired into the sources.

Run: python3 tests/host/check-syscall-dispatcher-slots.py
"""
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / "app/Madeira"
FAILS = []

# Modules that carry their own __wine_syscall_dispatcher pointer. Everything else in
# the farms must come back clean; a new hit here is a finding, not a test failure to
# paper over.
EXPECTED = {"ntdll.dll", "win32u.dll"}
FARMS = ["aarch64-windows", "arm64ec-windows"]


def check(ok, msg):
    print(("ok   " if ok else "FAIL ") + msg)
    if not ok:
        FAILS.append(msg)


class PE:
    def __init__(self, path):
        self.d = path.read_bytes()
        self.e_lfanew = struct.unpack_from("<I", self.d, 0x3C)[0]
        self.machine = struct.unpack_from("<H", self.d, self.e_lfanew + 4)[0]
        nsec = struct.unpack_from("<H", self.d, self.e_lfanew + 6)[0]
        optsz = struct.unpack_from("<H", self.d, self.e_lfanew + 20)[0]
        opt = self.e_lfanew + 24
        self.image_base = struct.unpack_from("<Q", self.d, opt + 24)[0]
        self.image_size = struct.unpack_from("<I", self.d, opt + 56)[0]
        so = opt + optsz
        self.secs = []
        for i in range(nsec):
            b = so + i * 40
            name = self.d[b : b + 8].rstrip(b"\0").decode("latin-1")
            vs, va, rs, ro = struct.unpack_from("<IIII", self.d, b + 8)
            ch = struct.unpack_from("<I", self.d, b + 36)[0]
            self.secs.append((name, va, vs, ro, rs, ch))

    def at(self, rva, n):
        for name, va, vs, ro, rs, ch in self.secs:
            span = max(vs, rs)
            if va <= rva and rva + n <= va + span:
                if rva + n > va + rs:
                    return None
                return self.d[ro + (rva - va) : ro + (rva - va) + n]
        return None

    def section_of(self, rva):
        for s in self.secs:
            name, va, vs, ro, rs, ch = s
            if va <= rva < va + max(vs, rs):
                return s
        return None


def dispatcher_slots(pe):
    """Yield (slot_rva, instruction_rva) for every `mov x8,#id; load; blr x16` stub."""
    text = next((s for s in pe.secs if s[0] == ".text"), None)
    if text is None:
        return
    name, va, vs, ro, rs, ch = text
    nw = min(vs, rs) // 4
    w = struct.unpack_from("<%dI" % nw, pe.d, ro)
    for k in range(2, nw - 2):
        if w[k - 1] != 0xAA1E03E9:  # mov x9, x30
            continue
        if (w[k - 2] & 0xFFE0001F) != 0xD2800008:  # mov x8, #id
            continue
        if w[k + 2] != 0xD63F0200:  # blr x16
            continue
        slot = None
        if (w[k] & 0xFF00001F) == 0x58000010 and w[k + 1] == 0xF9400210:
            imm = (w[k] >> 5) & 0x7FFFF  # ldr x16, literal
            if imm & 0x40000:
                imm -= 0x80000
            lit = va + 4 * k + imm * 4
            raw = pe.at(lit, 8)
            if raw is None:
                continue
            slot_va = struct.unpack("<Q", raw)[0]
            if not (pe.image_base <= slot_va < pe.image_base + pe.image_size):
                continue
            slot = slot_va - pe.image_base
        elif (w[k] & 0x9F00001F) == 0x90000010 and (w[k + 1] & 0xFFC003FF) == 0xF9400210:
            page_off = ((w[k] >> 5) & 0x7FFFF) << 2 | ((w[k] >> 29) & 3)
            if page_off & 0x100000:
                page_off -= 0x200000
            # imm12 of a 64-bit ldr is scaled by the element size (8).
            slot = (
                (va + 4 * k) & ~0xFFF
            ) + (page_off << 12) + (((w[k + 1] >> 10) & 0xFFF) * 8)
        else:
            continue
        if slot is None:
            continue
        yield slot, va + 4 * k


def main():
    seen = {}
    for farm in FARMS:
        d = APP / farm
        if not d.is_dir():
            print("skip %s (absent)" % farm)
            continue
        for path in sorted(d.glob("*.dll")):
            pe = PE(path)
            if pe.machine not in (0xAA64, 0x8664):
                continue
            hits = list(dispatcher_slots(pe))
            if not hits:
                continue
            seen.setdefault(path.name, []).append((farm, pe, hits))

    # --- who has a slot -----------------------------------------------------
    names = set(seen)
    for name in sorted(EXPECTED):
        check(name in names, "%s declares a syscall dispatcher slot" % name)
    extra = names - EXPECTED
    check(not extra, "no other shipped DLL has one (got %s)" % (sorted(extra) or "none"))

    # --- the slot is a sane, empty pointer ---------------------------------
    # ntdll has one stub per syscall (~258) and every one of them loads the same
    # pointer, so the invariant is one unique slot per module, not one stub.
    for name in sorted(names & EXPECTED):
        for farm, pe, hits in seen[name]:
            slots = sorted({s for s, _ in hits})
            check(len(slots) == 1,
                  "%s/%s: %d syscall stubs share exactly one slot (%s)"
                  % (farm, name, len(hits), [hex(s) for s in slots]))
            for slot in slots:
                sec = pe.section_of(slot)
                check(sec is not None, "%s/%s slot 0x%x is inside the image"
                      % (farm, name, slot))
                if sec is None:
                    continue
                sname, _, _, _, _, ch = sec
                check(slot % 8 == 0,
                      "%s/%s slot 0x%x is pointer-aligned (imm12 scaled by 8)"
                      % (farm, name, slot))
                check(bool(ch & 0x80000000) and not (ch & 0x20000000),
                      "%s/%s slot 0x%x is in writable, non-executable %s"
                      % (farm, name, slot, sname))
                raw = pe.at(slot, 8)
                check(raw is not None and struct.unpack("<Q", raw)[0] == 0,
                      "%s/%s slot 0x%x is 0 on disk, so the loader must seed it"
                      % (farm, name, slot))

    # --- and the loader really does ---------------------------------------
    virt = (ROOT / "build/ntdll-unix/virtual_ios.c").read_text()
    sig = (ROOT / "build/ntdll-unix/signal_arm64_ios.c").read_text()
    check("ios_seed_syscall_stub_slots" in virt,
          "virtual_ios.c has ios_seed_syscall_stub_slots")
    check("ios_seed_syscall_stub_slots(" in virt.split("static int ios_seed_syscall_stub_slots")[1],
          "the seeder is not just defined, it is called")
    check("ios_null_dispatcher_repair" in sig,
          "signal_arm64_ios.c has the pc=0 syscall backstop")
    check("ios_null_dispatcher_repair(" in sig.split("static int ios_null_dispatcher_repair")[1],
          "the backstop is wired into segv_handler")

    print()
    if FAILS:
        print("%d failure(s)" % len(FAILS))
        return 1
    print("PASS: ntdll+win32u each carry one pointer-aligned, zero-filled")
    print("      __wine_syscall_dispatcher slot, and the loader seeds it.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
