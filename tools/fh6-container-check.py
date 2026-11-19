#!/usr/bin/env python3
"""Check a Fanatec.Devices.bin against the signature gate `f1` actually runs.

`f1` does not simply open the container and start reading directories. Between
the open and the first directory read it maps the file and calls a parser:

    image+0x53cbee6  lea  rcx, [rbp+0x970]     ; the file object
    image+0x53cbeed  call 0x1454ff964          ; -> rax = size
    image+0x53cbef5  call 0x1454fefe4          ; -> rax = buffer
    image+0x53cbf0a  lea  rcx, [rbp+0x360]     ; the container object
    image+0x53cbf11  call 0x1455103ac          ; parse(obj, buf, size, NULL)
    image+0x53cbf16  test al, al
    image+0x53cbf18  jne  ok
    image+0x53cbf1a  mov  edx, 0xffffff9d      ; -99
    image+0x53cbf23  call 0x1454f4818          ; throw

So `-99` is this parse failing. If it fails, no directory is ever consulted and
nothing is decrypted -- which looks exactly like "the directories are empty".

What the parser validates (`image+0x1455103ac`):

    if (size < 0x28 || !buf) return false
    m = buf + size - 0x20
    for (i = 0; i < 0x2000 && (size - i) > 0x28; i++, m--)
        if (m[-8] == ~((m[+8] * m[0]) ^ m[+0x10])) goto found
    return false

  found:
    length = (m - 8) - m[+8]        ; rdi at 0x5510459
    offset = m[+8]                  ; r8  at 0x5510469
    ... decode(obj, offset, length, out)

and the decoder at `0x1454fb85c` rejects a zero length outright (`test rdx,rdx;
je fail`) and rejects `offset < 0x59`.

This tool reproduces the scan exactly, over the last 0x2000 bytes, and reports
what it finds. It does not guess at the decoder.

    python3 tools/fh6-container-check.py <path-to-Fanatec.Devices.bin>
"""
import struct
import sys

MASK = (1 << 64) - 1
WINDOW = 0x2000
CONST_SEEN = 0xFE273A55909090C4   # m[+0x10] in every container observed so far


def scan(path):
    d = open(path, 'rb').read()
    n = len(d)
    print(f"{path}")
    print(f"  size {n:,} bytes ({n:#x})")
    if n < 0x28:
        print("  parse: FAIL (size < 0x28, f1 throws -99)")
        return
    start = n - 0x20
    hit = None
    for i in range(WINDOW):
        m = start - i
        if m - 8 < 0 or m + 0x18 > n or (n - i) <= 0x28:
            break
        a, c, k = (struct.unpack_from('<Q', d, m + 8)[0],
                   struct.unpack_from('<Q', d, m)[0],
                   struct.unpack_from('<Q', d, m + 0x10)[0])
        prev = struct.unpack_from('<Q', d, m - 8)[0]
        if ((~((a * c) & MASK)) & MASK) ^ k == prev:
            hit = (m, i)
            break
    if hit is None:
        print("  signature: NOT FOUND in the last 0x2000 bytes")
        print("  parse: FAIL -> f1 throws -99, nothing ever decrypts")
        return
    m, i = hit
    off = struct.unpack_from('<Q', d, m + 8)[0]
    length = (m - 8) - off
    print(f"  signature: found at {m:#x} (scanned back {i} bytes)")
    print(f"    m[-8]    = {struct.unpack_from('<Q', d, m - 8)[0]:#018x}   (the check)")
    print(f"    m[0]     = {struct.unpack_from('<Q', d, m)[0]:#018x}   (per-build)")
    print(f"    m[+8]    = {off:#018x}   (payload offset)")
    print(f"    m[+0x10] = {struct.unpack_from('<Q', d, m + 0x10)[0]:#018x}   "
          f"{'(the build-independent constant)' if struct.unpack_from('<Q', d, m + 0x10)[0] == CONST_SEEN else ''}")
    print(f"  payload: offset {off:,}  length {length:,}")
    if length == 0:
        print("  parse: DEGENERATE -- length is zero, and the decoder at 0x1454fb85c")
        print("         rejects rdx == 0, so this also fails and throws -99")
    elif off < 0x59:
        print("  parse: FAIL -- offset below 0x59, which the decoder rejects")
    elif off + length > n:
        print("  parse: FAIL -- payload runs past the end of the file")


if __name__ == '__main__':
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    for p in sys.argv[1:]:
        scan(p)
        print()
