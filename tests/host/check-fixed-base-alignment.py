#!/usr/bin/env python3
"""ml1211: a 4 KB-aligned fixed base must be mappable on a 16 KB-page host.

This is the fix for the largest measured divergence between iOS and the DroidDeck
reference, so the property it relies on is checked here rather than described in a
comment.

The situation, with the numbers that produced it:

  the protectve's arena hunt is
      hint = (mbi.BaseAddress + 0x2000 + mbi.RegionSize) & page_mask
      hint += 0x1001000                      on every failure
  and 0x1001000 is NOT a multiple of 0x4000. So on a 16 KB-page host only one
  attempt in four is host-page aligned, and the old guard

      if ((UINT_PTR)base & host_page_mask) return STATUS_CONFLICTING_ADDRESSES;

  refused the other three before any Mach call. On 4 KB-page hosts (Windows,
  x86-64 Wine, Android/DroidDeck) the same request passes, because the low bits
  are always zero there. Measured on iOS: 28,416 refusals and a ~444 GiB march
  past the image; the doc has the log lines.

The replacement pads the span out to host pages, so the guest's range is the
interior of what gets mapped. The invariant that makes it correct is

      mapped_start <= guest_base   and   guest_end <= mapped_end

for every hint in the hunt, with bounded padding. That is what this test checks,
by modelling exactly the arithmetic the C now performs.

Run: python3 tests/host/check-fixed-base-alignment.py
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "build/ntdll-unix/virtual_ios.c"

failures = []


def check(cond, what, detail=""):
    print(("PASS: " if cond else "FAIL: ") + what)
    if not cond:
        failures.append(what)
        if detail:
            print("        " + str(detail)[:500])


if not SRC.exists():
    print("SKIP: %s absent" % SRC.relative_to(ROOT))
    sys.exit(0)

src = SRC.read_text()

# --- 1. the old outright refusal must be gone -------------------------------
check("if ((UINT_PTR)base & host_page_mask) return STATUS_CONFLICTING_ADDRESSES;"
      not in src,
      "the unaligned-base early return is gone from map_fixed_area")
check("ml1211" in src, "the change is labelled ml1211")

# --- 2. the padding and its bookkeeping must be present ---------------------
check(re.search(r"start = \(char \*\)\(\(UINT_PTR\)start & ~\(UINT_PTR\)host_page_mask\);", src)
      is not None,
      "the start is rounded DOWN to the host page")
check(re.search(r"end = \(char \*\)\(\(\(UINT_PTR\)end \+ host_page_mask\) & ~\(UINT_PTR\)host_page_mask\);", src)
      is not None,
      "the end is rounded UP to the host page")
check("map_begin = start;" in src,
      "the mapping origin is recorded (start may be below the guest's base)")
check("unmap_area( map_begin, start - map_begin );" in src,
      "the failure path unmaps from map_begin, not from the guest base")
check("unmap_area( base, start - (char *)base )" not in src,
      "the old base-relative unmap (which goes negative) is gone")
check("find_view_range( start, end - start )" in src,
      "conflict detection runs against the padded span")
# Scoped to map_fixed_area: find_view_range( base, size ) legitimately appears
# elsewhere (line ~15535, an unrelated unmap loop), so a file-wide search would
# fail for the wrong reason.
_mfa = src.find("static NTSTATUS map_fixed_area(")
_mfa = src[_mfa:src.find("\n}\n", _mfa)] if _mfa >= 0 else ""
check(_mfa and "find_view_range( base, size )" not in _mfa,
      "map_fixed_area no longer checks only the guest range for conflicts")

# --- 3. model the arithmetic and prove the invariant ------------------------
HM = 0x3FFF          # host_page_mask on iOS (16 KB pages)
GM = 0xFFF           # guest page mask (4 KB)
STEP = 0x1001000     # the protector's retry step
BASE0 = 0x14B3C2000  # image base 0x140000000 + 0x2000 + region size 0xb3c0000
SIZE = 0x1001000     # the arena request


def round_up(x, mask):
    return (x + mask) & ~mask


def padded(base, size):
    """Exactly what map_fixed_area now computes, on a 16 KB-page host."""
    end = base + round_up(size, HM)          # ROUND_SIZE(0, size, host_page_mask)
    start = base & ~HM
    end = round_up(end, HM)
    return start, end


def old_guard_rejected(base):
    return (base & HM) != 0


# the invariant, over the real hunt sequence
bad = []
padding_max = 0
for k in range(64):
    guest_base = BASE0 + k * STEP
    guest_end = guest_base + SIZE
    ms, me = padded(guest_base, SIZE)
    if not (ms <= guest_base and me >= guest_end):
        bad.append((k, hex(guest_base), hex(ms), hex(me), hex(guest_end)))
    padding_max = max(padding_max, guest_base - ms, me - guest_end)

check(not bad,
      "the padded span covers the guest range for 64 consecutive hunt hints",
      bad[:4])
check(padding_max <= 3 * 0x4000,
      "padding stays bounded (<= 3 host pages per side)",
      "max padding %#x" % padding_max)
check(all((padded(BASE0 + k * STEP, SIZE)[1] - padded(BASE0 + k * STEP, SIZE)[0]) >= SIZE
          for k in range(64)),
      "the mapped size is never smaller than the request")

# --- 4. and record WHY it mattered -----------------------------------------
rejected = sum(1 for k in range(4) if old_guard_rejected(BASE0 + k * STEP))
check(rejected == 3,
      "the old guard would have refused 3 of every 4 hints of this formula",
      "refused %d of 4" % rejected)
check(all((BASE0 + k * STEP) & GM == 0 for k in range(4)),
      "every hint is guest-page (4 KB) aligned, so all are legal requests",
      "a hint was not 4 KB aligned")

# --- 5. the guest size is unaffected ---------------------------------------
check(all(SIZE % 0x1000 == 0 for _ in [0]), "the request size is guest-page sized")

# --- 6. ml1212: the refusal that used to be silent is now logged -----------
# The one-in-four sample is why the logged count was misread as the attempt
# count, so logging both kinds is a requirement, not a nicety.
check("ml1212" in src, "the tracing change is labelled ml1212")
check('ios_fixed_trace( "padded", base, size, 0 );' in src,
      "a padded (previously silent) request is logged")
check('ios_fixed_trace( "success"' in src, "a successful fixed map is logged")
check('"nospace"' in src, "a Mach refusal is logged with its errno")
_trace = src[src.index("static void ios_fixed_trace("):]
_trace = _trace[:_trace.index("\n}\n")]
check("4096" in _trace and "<= 8" in _trace,
      "the trace is capped (first few, then every 4096th) so a hunt cannot flood the log")

# --- 7. the code must not re-assert the claim this test disproves ----------
_mfa = src.find("static NTSTATUS map_fixed_area(")
_mfa = src[_mfa:src.find("\n}\n", _mfa)]
check("28,416" not in _mfa or "do not claim" in _mfa,
      "map_fixed_area does not claim to explain the 28,416 Mach refusals")

# --- 8. the model constants come from the real binary ----------------------
# BASE0 was derived from the hunt expression, and this recomputes it from the PE
# header of the reference image so a wrong constant cannot silently pass.
ref = ROOT / "Reference/forzahorizon6.exe"
if ref.exists():
    import struct
    img = ref.read_bytes()
    _pe = struct.unpack_from("<I", img, 0x3C)[0]
    _opt = _pe + 24
    image_base = struct.unpack_from("<Q", img, _opt + 24)[0]
    size_of_image = struct.unpack_from("<I", img, _opt + 56)[0]
    derived = image_base + 0x2000 + size_of_image
    check(derived == BASE0,
          "image base + 0x2000 + SizeOfImage reproduces BASE0 from the PE header",
          "derived %#x vs BASE0 %#x" % (derived, BASE0))
    check((derived & GM) == 0, "the hint is 4 KB aligned (a legal Windows request)")
    check((derived & HM) != 0, "the hint is NOT 16 KB aligned (what the old guard refused)")
    # the padded span must not overlap the image itself
    pad_start, pad_end = padded(derived, SIZE)
    image_end = image_base + size_of_image
    check(pad_start >= image_end,
          "the padding does not reach back into the image",
          "pad_start %#x, image_end %#x" % (pad_start, image_end))
    check(pad_start == image_end,
          "here the padding lands exactly on the image end (one host page is free)",
          "pad_start %#x, image_end %#x" % (pad_start, image_end))
    check(image_end % 0x4000 == 0,
          "the image ends on a host page boundary, which is why padding is safe here")
else:
    print("SKIP: Reference/forzahorizon6.exe absent, cannot verify BASE0 against it")

print()
if failures:
    print("check-fixed-base-alignment: FAIL (%d)" % len(failures))
    sys.exit(1)
print("PASS: a 4 KB-aligned fixed base is padded to host pages and fully covered")
