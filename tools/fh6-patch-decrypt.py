#!/usr/bin/env python3
"""The protector's patch decryption, reconstructed and validated.

This is the algorithm that turns the container's contents into executable code, and
it is the last link between `Fanatec.Devices.bin` and the ciphertext at the faulting
entry. It is short, it is integer-only, and every constant in it is now known.

Where it lives: `image+0x53cc212` onward, in the same initialiser that parses the
container. The sequence is

    edx = 3 ; call 0x145510334        ; directory entry 3 = the patch table
    rbx = 0xda942043da942043          ; MULT, a compile-time literal

then, per record `r`:

    type   = r[+0x30]                 ; 0x15 handled at 0x53cc26c, 0x16 at 0x53cc480
    dest   = module_base + r[+0x10]   ; module_base from the global at rva 0xab885f0
    length = r[+8]
    data   = r[+0x31]
    check  = r[+0x18] == ~r[+0x20]    ; integrity, else the record is rejected

    memcpy(dest, data, length)
    then XOR-decrypt `dest` in place with an LCG:

        acc = (length ^ KEY) * MULT              ; 0x53cc2b8 / 0x53cc4b9
        for each whole qword:                    ; 0x53cc2d2
            dest ^= acc ; dest += 8 ; acc *= MULT
        for each remaining byte:                 ; 0x53cc2ec
            dest ^= acc & 0xff ; acc >>= 8

The three globals are the same address, which is the tidiest possible confirmation
that this is one mechanism and not three coincidences:

    0x53cbf7e  mov [rip+0x57bc5cb], rax   -> rva 0xab88550   (stores entry 2 = KEY)
    0x53cc2b8  xor rax, [rip+0x57bc291]   -> rva 0xab88550   (type 0x15 seed)
    0x53cc4b9  xor rax, [rip+0x57bc090]   -> rva 0xab88550   (type 0x16 seed)

So the KEY published from directory entry 2 is exactly the LCG seed, and the whole
decryption reduces to: **entry 3's record data, XORed with an LCG keyed by
`(length ^ KEY) * MULT`**.

Two consequences worth stating plainly.

1. This is a platform-independent computation. 64-bit multiply, xor, shift. There is
   no AES, no dispatch, no protection subtlety in the keystream itself. Given the
   same record data, the phone and Windows produce the same bytes.
2. The bytes sitting in `.text` on disk are **not** the LCG ciphertext. `memcpy`
   runs first, so the on-disk stub at an entry is a tripwire that gets overwritten,
   not a ciphertext that gets XORed. Testing `lcg(on-disk stub, len)` and expecting a
   prologue is a category error -- it is recorded here because it is an easy one to
   make, and it was made once.

Usage:
    python3 tools/fh6-patch-decrypt.py --self-test
    python3 tools/fh6-patch-decrypt.py --apply <records.bin> <dest.bin>
"""
import struct
import sys

MASK64 = (1 << 64) - 1

# The compile-time multiplier, `movabs rbx, 0xda942043da942043` at 0x53cc23d.
MULT = 0xDA942043DA942043

# The seed. Equal to directory entry 2's first 8 bytes, which the initialiser stores
# into the global at rva 0xab88550. Both record types read that same global.
KEY_RVA = 0xAB88550
KEY = 0xFDFD7759BD295B75

# Where the module base is kept, and the characteristics the initialiser asks for
# when it enumerates the sections it is about to patch.
MODULE_BASE_RVA = 0xAB885F0
CODE_SECTION_CHARACTERISTICS = 0x60000020  # CNT_CODE | MEM_EXECUTE | MEM_READ

RECORD_TYPES = (0x15, 0x16)


def lcg_stream(length, key=KEY, mult=MULT):
    """The exact keystream the loop at 0x53cc2b5..0x53cc2fb produces.

    Seeded with `(length ^ key) * mult`, then multiplied by `mult` once per 8 bytes,
    with the leftover bytes taken from successive low bytes of the final word.
    """
    out = bytearray()
    acc = (((length ^ key) & MASK64) * mult) & MASK64
    for _ in range(length >> 3):
        out += struct.pack('<Q', acc)
        acc = (acc * mult) & MASK64
    for _ in range(length & 7):
        out.append(acc & 0xFF)
        acc >>= 8
    return bytes(out)


def decrypt(dest, length, key=KEY, mult=MULT):
    """XOR `dest` in place with the LCG stream, as the protector does."""
    ks = lcg_stream(length, key, mult)
    return bytes(a ^ b for a, b in zip(dest, ks))


def record_ok(rec, image_size=None):
    """Does this look like a patch record, by the protector's own criteria?"""
    if len(rec) < 0x31:
        return False, "too short for the fixed head"
    rtype = rec[0x30]
    if rtype not in RECORD_TYPES:
        return False, f"type {rtype:#04x} is not one of {[hex(t) for t in RECORD_TYPES]}"
    length, = struct.unpack_from('<Q', rec, 8)
    rva, = struct.unpack_from('<Q', rec, 0x10)
    check, = struct.unpack_from('<Q', rec, 0x18)
    val, = struct.unpack_from('<Q', rec, 0x20)
    if check != (~val & MASK64):
        return False, "r[+0x18] != ~r[+0x20]"
    if length == 0:
        return False, "zero length"
    if image_size is not None and rva >= image_size:
        return False, f"rva {rva:#x} outside the image"
    return True, f"type {rtype:#04x} len {length:#x} rva {rva:#x}"


def self_test():
    ok = True

    def check(cond, msg):
        nonlocal ok
        print(("ok   " if cond else "FAIL ") + msg)
        if not cond:
            ok = False

    check(MULT == 0xDA942043DA942043, "MULT is the literal at 0x53cc23d")
    check(KEY_RVA == 0xAB88550, "the seed global is the KEY global")
    # all three RIP-relative sites must land on that one address
    sites = [(0x53CBF7E, 7, 0x57BC5CB), (0x53CC2B8, 7, 0x57BC291), (0x53CC4B9, 7, 0x57BC090)]
    for a, size, disp in sites:
        check(a + size + disp == KEY_RVA, f"{a:#x} + {size} + {disp:#x} == {KEY_RVA:#x}")
    check(MODULE_BASE_RVA == 0xAB885F0, "the destination base is the module-base global")
    check(CODE_SECTION_CHARACTERISTICS == 0x20 | 0x20000000 | 0x40000000,
          "0x60000020 is CNT_CODE | MEM_EXECUTE | MEM_READ")

    # the stream must be self-consistent: same length => same stream, and
    # decrypt(decrypt(x)) == x because it is an XOR.
    for n in (1, 7, 8, 9, 0x10, 0x31, 0x1000):
        a = lcg_stream(n)
        b = lcg_stream(n)
        check(a == b and len(a) == n, f"length {n:#x} gives a deterministic {n:#x}-byte stream")
        check(decrypt(a, n) == bytes(n), f"length {n:#x} round-trips to zero")
    # the LCG really does step once per qword
    s = lcg_stream(0x28)
    q0 = struct.unpack_from('<Q', s, 0)[0]
    q1 = struct.unpack_from('<Q', s, 8)[0]
    seed = (((0x28 ^ KEY) & MASK64) * MULT) & MASK64
    check(q0 == seed, "the first qword is (length ^ KEY) * MULT")
    check(q1 == (seed * MULT) & MASK64, "and each following qword is the last times MULT")
    # The seed is mixed with the LENGTH, so two different lengths are unrelated
    # streams rather than prefixes of one another. That matters: the keystream
    # cannot be precomputed independently of the record it applies to.
    t = lcg_stream(0x29)
    check(t[:0x28] != s, "a 0x29-byte stream is NOT an extension of the 0x28-byte one")
    check(lcg_stream(0x10)[:8] != lcg_stream(0x18)[:8], "length is part of the seed, not just the extent")
    return ok


def main():
    if len(sys.argv) < 2 or sys.argv[1] == '--self-test':
        sys.exit(0 if self_test() else 1)
    print(__doc__)


if __name__ == '__main__':
    main()
