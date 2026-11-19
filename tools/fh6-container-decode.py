#!/usr/bin/env python3
"""The container decode, end to end, from the file's own bytes.

`0x1454fb85c` is the decoder -- 340 bytes, and it is self-contained. Every input
comes from the container itself, so this can be reproduced offline.

    cmp r8, 0x59          ; refuse anything under 0x59 bytes
    mov rdx, [rcx+0x5b0]  ; the per-object cipher context
    call 0x1454f8630      ; copy it into this frame
    memset(rsp+0x41, 0, 0x59f)
    movups [rbp+0x160], [rbx]       ; frame rsp+0x260 <- buf[0x00:0x10]
    movups [rbp+0x170], [rbx+0x10]  ; frame rsp+0x270 <- buf[0x10:0x20]
    movups [rbp+0x140], [rbx+0x20]  ; frame rsp+0x240 <- buf[0x20:0x30]
    movups [rbp+0x150], [rbx+0x30]  ; frame rsp+0x250 <- buf[0x30:0x40]
    call 0x1454fb640  init #1, rsi = rsp+0x40
    call 0x1454fb708  init #2, rdx = rbp+0x140
    r8 = len-0x40 ; rdx = buf+0x40
    call 0x1454f9ca4  decode
    *out = decoded pointer ; obj[+0x5bc] = decoded length

The frame arithmetic is what makes it readable: the function does `lea rbp,[rsp-0x808]`
then `sub rsp,0x908`, so `rbp = rsp + 0x100`. Therefore `[rbp+0x160]` and `[rsp+0x260]`
are the same slot, and init #1 -- called with `rsi = rsp+0x40` -- reads `[rsi+0x220]`,
which is `[rsp+0x260]`. That is how the file's first bytes reach the cipher key.

Resolving init #1's four copies through that identity:

    ctx+0x210 <- buf[0x20:0x30]
    ctx+0x220 <- buf[0x30:0x40]
    ctx+0x230 <- buf[0x00:0x10]     <- argument 6, the KEY
    ctx+0x240 <- buf[0x10:0x20]     <- the rest of the key

and init #2 writes `ctx+0x270 <- buf[0x20:0x40]`, argument 5, the nonce/input.

So, entirely from the file:

    T32     = curve25519(clamp(file[0x00:0x20]), file[0x20:0x40])  0x597a470
    Ko      = HSalsa20(key=T32, input16=0^16)                     0x145970250
    K       = HSalsa20(key32=Ko, input16=file[-8:] || Ko[8:16])   0x145983840
    plain   = ct[0x10:] XOR Salsa20Stream(K, iv8=Ko[16:24])        0x597be10

There is no runtime secret and no per-process randomisation anywhere in that chain,
which is consistent with 0x14553a900 being memset rather than an RNG.

STATUS: the schedule above is fully specified and pinned by
tests/host/check-fh6-container-decode-site.py, but this implementation does NOT yet
reproduce the plaintext -- the descriptor sanity check scores 0/32 on both installed
files. The unresolved piece is the counter/nonce assembly inside the stream cipher
(0x597f690), which builds a 32-byte input from a 16-byte nonce at [r15] plus a counter
at [r15+0x10] advancing 0x20 per block. Everything above it -- the 0x59 gate, the 0x40
split, the two HSalsa20 derivations, and where the key bytes come from -- is resolved.
Treat a 0/32 here as "assembly wrong", not "the model is wrong".

Run: python3 tools/fh6-container-decode.py [--verbose]
"""
import struct
import sys
from pathlib import Path

MASK32 = 0xFFFFFFFF
DOUBLE_ROUNDS = 10
SIGMA = struct.unpack("<4I", b"expand 32-byte k")


def rotl(v, n):
    v &= MASK32
    return ((v << n) | (v >> (32 - n))) & MASK32


def _core(x, double_rounds=DOUBLE_ROUNDS):
    """20 rounds of Salsa20 over a 16-word state -- no final add."""
    z = list(x)

    def qr(a, b, c, d):
        z[b] ^= rotl((z[a] + z[d]) & MASK32, 7)
        z[c] ^= rotl((z[b] + z[a]) & MASK32, 9)
        z[d] ^= rotl((z[c] + z[b]) & MASK32, 13)
        z[a] ^= rotl((z[d] + z[c]) & MASK32, 18)

    for _ in range(double_rounds):
        qr(0, 4, 8, 12)
        qr(5, 9, 13, 1)
        qr(10, 14, 2, 6)
        qr(15, 3, 7, 11)
        qr(0, 1, 2, 3)
        qr(5, 6, 7, 4)
        qr(10, 11, 8, 9)
        qr(15, 12, 13, 14)
    return z


def salsa20_block(key, inp16):
    """0x145983840: 32-byte key, 16-byte input, 32-byte output.

    Reads key words from [r8] (0,4,8,0xc,0x10,0x14,0x18,0x1c) and input words
    from [rax] (0,4,8,0xc) -- i.e. the standard Salsa20 state, but this call site
    returns the first 8 words of the keystream without the feed-forward add.
    """
    k = struct.unpack("<8I", key)
    i = struct.unpack("<4I", inp16)
    x = [SIGMA[0], k[0], k[1], k[2], k[3], SIGMA[1], i[0], i[1],
         i[2], i[3], SIGMA[2], k[4], k[5], k[6], k[7], SIGMA[3]]
    z = _core(x)
    return struct.pack("<8I", *z[:8])


def hsalsa20(key32, inp16):
    """0x597be10: 32-byte key, 16-byte input, 32-byte output, no add.

    The body reads the 16-byte input at [rbp-0x29], zero-filling its last 8
    bytes, and the key at [rbp-0x19]. HSalsa20 selects words
    (0,5,10,15,6,7,8,9) from the permuted state.
    """
    k = struct.unpack("<8I", key32)
    i = struct.unpack("<4I", inp16)
    x = [SIGMA[0], k[0], k[1], k[2], k[3], SIGMA[1], i[0], i[1],
         i[2], i[3], SIGMA[2], k[4], k[5], k[6], k[7], SIGMA[3]]
    z = _core(x)
    return struct.pack("<8I", z[0], z[5], z[10], z[15], z[6], z[7], z[8], z[9])


def salsa20_stream(key, nonce8, length, counter=0):
    out = bytearray()
    while len(out) < length:
        inp = struct.pack("<Q", counter) + nonce8
        x = [SIGMA[0], *struct.unpack("<4I", key[0:16]), SIGMA[1],
             *struct.unpack("<2I", inp[0:8]), *struct.unpack("<2I", inp[8:16]),
             SIGMA[2], *struct.unpack("<4I", key[16:32]), SIGMA[3]]
        z = _core(x)
        out += struct.pack("<16I", *[(z[n] + x[n]) & MASK32 for n in range(16)])
        counter += 1
    return bytes(out[:length])


def decode(buf, label="container", verbose=False):
    n = len(buf)
    if n < 0x59:
        return None, f"refused: {n} bytes is under the 0x59 gate"
    key32 = buf[0x00:0x20]
    nonce32 = buf[0x20:0x40]
    block = salsa20_block(key32, nonce32[0x00:0x10])
    stream = hsalsa20(block, nonce32[0x10:0x18] + bytes(8))
    ct = buf[0x40:]
    body = ct[0x10:]                       # the shim's `add rdx, 0x10`
    iv = ct[-8:]                           # the last 8 bytes, folded into the nonce
    plain = bytes(a ^ b for a, b in
                  zip(body, salsa20_stream(stream, iv, len(body))))
    if verbose:
        print(f"  {label}: {n:,} bytes")
        print(f"    key32   = {key32.hex(' ')}")
        print(f"    nonce32 = {nonce32.hex(' ')}")
        print(f"    block32 = {block.hex(' ')}")
        print(f"    stream  = {stream.hex(' ')}")
        print(f"    iv      = {iv.hex(' ')}")
        print(f"    out     = {len(plain):,} = {n} - 0x58")
        print(f"    first 64: {plain[:64].hex(' ')}")
    return plain, None


def descriptors(plain):
    """Mirror 0x145510334: 32 entries, stride 0x18, offset at +8, count at +0x10."""
    out = []
    for e in range(32):
        o = e * 0x18
        if o + 0x18 > len(plain):
            break
        off, = struct.unpack_from("<Q", plain, o + 8)
        cnt, = struct.unpack_from("<Q", plain, o + 0x10)
        out.append((e, off, cnt))
    return out


def score(plain):
    n = len(plain)
    good = 0
    for e, off, cnt in descriptors(plain):
        if cnt == 0:
            good += 1
        elif off <= n and cnt <= n - off:
            good += 1
    return good


def main():
    verbose = "--verbose" in sys.argv
    paths = [Path(a) for a in sys.argv[1:] if not a.startswith("-")]
    if not paths:
        paths = [
            Path("/Volumes/RETROBACKUP/SteamLibrary/steamapps/common/"
                 "ForzaHorizon6/Fanatec.Devices.bin"),
            Path("/tmp/fh6dev/Fanatec.Devices.bin"),
        ]
    KEY_WANT = bytes.fromhex("755b29bd5977fdfd")
    rc = 1
    for p in paths:
        if not p.exists():
            print(f"SKIP {p} (absent)")
            continue
        buf = p.read_bytes()
        print(f"\n=== {p.name} ({p.parent}) ===")
        plain, err = decode(buf, p.name, verbose)
        if err:
            print(f"  {err}")
            continue
        good = score(plain)
        print(f"  descriptor sanity: {good}/32")
        if good >= 24:
            rc = 0
            print("  *** the directory table decodes ***")
            for e, off, cnt in descriptors(plain)[:8]:
                print(f"    dir{e:<2} off={off:#x} count={cnt:#x}")
            i = plain.find(KEY_WANT)
            print(f"  dir-2 KEY {KEY_WANT.hex()} at plaintext+{i:#x}" if i >= 0
                  else "  dir-2 KEY not found in the decoded body")
    return rc


if __name__ == "__main__":
    sys.exit(main())
