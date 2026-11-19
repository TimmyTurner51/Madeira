#!/usr/bin/env python3
"""The container's body cipher is Salsa20/20 -- proven from the image bytes.

`0x145983840` is the block function, and it gives itself away immediately: it
loads the four words that spell "expand 32-byte k" as immediates when no explicit
constant block is passed,

    0x598385d  mov ebx, 0x79622d32     ; "2-by"
    0x5983862  mov r10d, 0x61707865    ; "expa"
    0x5983868  mov r11d, 0x3320646e    ; "nd 3"
    0x598386e  mov r9d, 0x6b206574     ; "te k"

reads 32 bytes of key from [r8] and a 16-byte input block from [rdx], and runs
ten double rounds of the Salsa20 quarterround,

    0x59838d0  lea eax, [rcx + r10] ; a + d
    0x59838d4  rol eax, 7           ; <<< 7
    0x59838d7  xor ebp, eax
    0x59838dd  rol eax, 9           ; <<< 9
    0x59838e5  rol eax, 0xd         ; <<< 13
    0x59838ed  ror eax, 0xe         ; <<< 18
    0x59838c0  mov qword ptr [rsp + 8], 0xa   ; 10 double rounds

Those four rotation constants in that order are Salsa20's, not ChaCha20's (ChaCha
uses 16, 12, 8, 7). So this is Salsa20/20, the eSTREAM winner, and the container
is a Salsa20 stream -- reproducible with integer arithmetic alone.

Why this matters more than "we identified a cipher":

  * It is pure 32-bit integer code. There is no AES-NI, no PCLMUL, no SHA-NI and
    no SIMD width involved, so the container's decryption CANNOT fail because of
    how an emulator handles a crypto instruction, and it cannot differ because a
    CPU-feature dispatch picked a different variant. Whatever stops the container
    from being decrypted on the phone is not the cipher.

The key derivation is still open. What is known, and what has been ruled out:

The decoder at 0x1454fb85c reads four 16-byte pieces of the 0x40-byte header
([rbx], [rbx+0x10], [rbx+0x20], [rbx+0x30]) and stores them REORDERED:

    [rbp+0x160] = hdr[0x00:0x10]      [rbp+0x170] = hdr[0x10:0x20]
    [rbp+0x140] = hdr[0x20:0x30]      [rbp+0x150] = hdr[0x30:0x40]

so [rbp+0x140] holds hdr[0x20:0x40] and [rbp+0x160] holds hdr[0x00:0x20] -- the
two halves are swapped relative to the file. Then:

    init #1  0x1454fb640(ctx, src=[rsp+0x40], 0)   src is a 0x5a0 zeroed scratch,
                                                   so its key/nonce material is 0
    init #2  0x1454fb708(ctx, src=[rbp+0x140], 0)  src = hdr[0x20:0x40] (32 bytes)

and the ciphertext starts at hdr+0x40 with length-0x40 (0x54fb941/0x54fb945).

Ruled out by exhaustive trial, both containers, scored 0/32 every time:

  * key = hdr[0x00:0x20] or hdr[0x20:0x40] (and the swapped pair as key/nonce)
  * nonce = zeros, hdr[0:8], hdr[0x20:0x28], and the first 8 bytes at 0x18, 0x40,
    0x48 or 0x58 of the payload
  * 64-bit and 96-bit counter widths, at ciphertext starts 0x00, 0x18, 0x40, 0x48,
    0x50 and 0x58

The remaining structure to reverse is the pair of vtable calls inside the inits and
0x14596e110 / 0x14596db80 / 0x14596dc10, which looks like a keyed nonce
derivation plus a MAC. This tool keeps the validated Salsa20 and the table scorer
so that work can continue from a known-good primitive.

    python3 tools/fh6-container-cipher.py --self-test
    python3 tools/fh6-container-cipher.py <Fanatec.Devices.bin>
"""
import struct
import sys

MASK32 = 0xFFFFFFFF

# eSTREAM/ECRYPT Salsa20/20 test vector: key = 80 00 ... 00, IV = 0.
ECRYPT_KEY = bytes([0x80] + [0] * 31)
ECRYPT_STREAM = bytes.fromhex(
    "E3BE8FDD8BECA2E3EA8EF9475B29A6E7003951E1097A5C38D23B7A5FAD9F6844"
    "B22C97559E2723C7CBBD3FE4FC8D9A0744652A83E72A9C461876AF4D7EF1A117")

CONSTANTS = (0x61707865, 0x3320646e, 0x79622d32, 0x6b206574)  # "expand 32-byte k"
SALSA20_ROTATIONS = (7, 9, 13, 18)
SALSA20_DOUBLE_ROUNDS = 10


def rotl(v, n):
    return ((v << n) | (v >> (32 - n))) & MASK32


def salsa20_block(key, inp, double_rounds=SALSA20_DOUBLE_ROUNDS):
    """32-byte key, 16-byte input block {counter, nonce} -> 64 keystream bytes."""
    c = CONSTANTS
    k = list(struct.unpack('<8I', key))
    i = list(struct.unpack('<4I', inp))
    x = [c[0], k[0], k[1], k[2], k[3], c[1], i[0], i[1],
         i[2], i[3], c[2], k[4], k[5], k[6], k[7], c[3]]
    z = x[:]
    q = SALSA20_ROTATIONS

    def qr(a, b, cc, d):
        z[b] ^= rotl((z[a] + z[d]) & MASK32, q[0])
        z[cc] ^= rotl((z[b] + z[a]) & MASK32, q[1])
        z[d] ^= rotl((z[cc] + z[b]) & MASK32, q[2])
        z[a] ^= rotl((z[d] + z[cc]) & MASK32, q[3])

    for _ in range(double_rounds):
        qr(0, 4, 8, 12)
        qr(5, 9, 13, 1)
        qr(10, 14, 2, 6)
        qr(15, 3, 7, 11)
        qr(0, 1, 2, 3)
        qr(5, 6, 7, 4)
        qr(10, 11, 8, 9)
        qr(15, 12, 13, 14)
    return struct.pack('<16I', *[(z[n] + x[n]) & MASK32 for n in range(16)])


def keystream(key, nonce_tail, length, counter=0, counter_bytes=8):
    out = bytearray()
    while len(out) < length:
        if counter_bytes == 8:
            inp = struct.pack('<Q', counter) + nonce_tail[:8]
        else:
            inp = nonce_tail[:12] + struct.pack('<I', counter & MASK32)
        out += salsa20_block(key, inp)
        counter += 1
    return bytes(out[:length])


def score_table(buf):
    """How much does this look like 32 x 0x18 directory descriptors?"""
    good, notes = 0, []
    for n in range(32):
        o = n * 0x18
        if o + 0x18 > len(buf):
            break
        off, = struct.unpack_from('<Q', buf, o + 8)
        count, = struct.unpack_from('<I', buf, o + 0x10)
        if 0 < count <= len(buf) and off <= len(buf):
            good += 1
            notes.append(f"dir{n:<2} off={off:#012x} count={count:,}")
    return good, notes


def self_test():
    got = salsa20_block(ECRYPT_KEY, bytes(16))
    ok = got == ECRYPT_STREAM
    print(("ok   " if ok else "FAIL ") + "Salsa20/20 matches the ECRYPT vector (key 80 00.., IV 0)")
    if not ok:
        print(f"  got {got.hex()}")
        print(f"  exp {ECRYPT_STREAM.hex()}")
        return False
    # rotation order is what distinguishes Salsa20 from ChaCha20
    print(f"ok   constants spell expand 32-byte k: "
          f"{''.join(struct.pack('<I', w).decode() for w in CONSTANTS)!r}")
    print(f"ok   rotations are {SALSA20_ROTATIONS} (ChaCha20 uses 16,12,8,7)")
    print(f"ok   {SALSA20_DOUBLE_ROUNDS} double rounds = Salsa20/20")
    return True


def try_container(path):
    d = open(path, 'rb').read()
    hdr = d[0:0x40]
    print(f"{path}\n  header: {hdr.hex()}")
    halves = {'A': hdr[0:0x20], 'B': hdr[0x20:0x40]}
    best = (0, None, [], b'')
    for kn, key in halves.items():
        for nn, nb in halves.items():
            if kn == nn:
                continue
            for cbytes in (8, 12):
                for start in (0x00, 0x18, 0x40):
                    ct = d[start:start + 0x400]
                    ks = keystream(key, nb, len(ct), 0, cbytes)
                    pt = bytes(a ^ b for a, b in zip(ct, ks))
                    good, notes = score_table(pt)
                    if good > best[0]:
                        best = (good, f"key={kn} nonce={nn} ctr{cbytes * 8} ct@{start:#x}",
                                notes, pt[:0x40])
    good, label, notes, head = best
    print(f"  best direct header derivation: {good}/32  {label}")
    print(f"    first 0x40: {head.hex()}")
    for n in notes:
        print(f"    {n}")
    if good < 20:
        print("  (no direct derivation works -- the header goes through the KDF at"
              "\n   0x1454fb640/0x1454fb708, which is the remaining unknown)")
    return good >= 20


if __name__ == '__main__':
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    if sys.argv[1] == '--self-test':
        sys.exit(0 if self_test() else 1)
    for p in sys.argv[1:]:
        try_container(p)
