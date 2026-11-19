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

So `-99` is this parse failing. If it fails the container object's header pointer
stays NULL and every later `lookup` returns "absent", which looks exactly like
"the directories are empty".

What the parser validates (`image+0x1455103ac`):

    if (size < 0x28 || !buf) return false
    m = buf + size - 0x20
    for (i = 0; i < 0x2000 && (size - i) > 0x28; i++, m--)
        if (m[-8] == ~((m[+8] * m[0]) ^ m[+0x10])) goto found
    return false

  found:
    start  = (m - 8) - m[+8]      ; rdi at 0x5510459 -- an ADDRESS
    length = m[+8]                ; r8  at 0x5510469
    decode(obj, start, length, out)

The payload precedes the marker and is described by it. The decoder at
`0x1454fb85c` dereferences its second argument (`movups xmm0, [rbx]` at
0x54fb8e5), which is how we know that argument is a pointer and not a length;
it then reduces the third argument by the 0x40 bytes of header it just read
(`lea r8, [r14 - 0x40]` at 0x54fb941). So a container is

    [ 0x40 keyed header ][ 0x18 inner prefix ][ payload ][ 0x28 marker/trailer ]

The inner prefix is consumed by the transform at 0x1454f9ca4: 8 bytes are copied
into its state and 0x10 are skipped in the source. So the decoded payload is
`length - 0x58`. That figure is corroborated from the other direction: the outer
decoder demands `length >= 0x59`, while the inner transform demands a body of
more than 0x18 -- and 0x40 + 0x18 + 1 == 0x59 exactly. The decoder rejects a NULL
start and a length below 0x59.

An earlier version of this tool had the two roles swapped and reported every
real container as an empty payload. That inversion was a misreading: see the
padding tests in tests/host/check-fh6-container-path.py, which pin the
dereference that settles it.

    python3 tools/fh6-container-check.py <path-to-Fanatec.Devices.bin>
"""
import struct
import sys

MASK = (1 << 64) - 1
WINDOW = 0x2000
CONST_SEEN = 0xFE273A55909090C4   # m[+0x10] in every container observed so far
HEADER = 0x40                     # keyed header, read by 0x1454fb85c
INNER_PREFIX = 0x18               # 8 bytes into state + 0x10 skipped, by 0x1454f9ca4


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
    length = struct.unpack_from('<Q', d, m + 8)[0]
    ptr = (m - 8) - length
    print(f"  signature: found at {m:#x} (scanned back {i} bytes)")
    print(f"    m[-8]    = {struct.unpack_from('<Q', d, m - 8)[0]:#018x}   (the check)")
    print(f"    m[0]     = {struct.unpack_from('<Q', d, m)[0]:#018x}   (checksum input)")
    print(f"    m[+8]    = {length:#018x}   (payload length)")
    print(f"    m[+0x10] = {struct.unpack_from('<Q', d, m + 0x10)[0]:#018x}   "
          f"{'(the build-independent constant)' if struct.unpack_from('<Q', d, m + 0x10)[0] == CONST_SEEN else ''}")
    print(f"  payload: starts at {ptr:#x}  length {length:,}")
    if ptr != 0:
        print(f"           (note: non-zero start; the marker's length counts from offset 0)")
    if ptr < 0 or ptr + length > n:
        print("  parse: FAIL -- the payload does not lie inside the file")
    elif length < 0x59:
        print("  parse: FAIL -- length below 0x59, which the decoder rejects")
    else:
        inner = HEADER + INNER_PREFIX
        print(f"  layout:  [0x40 keyed header][0x18 inner prefix][payload][0x28 marker]")
        print(f"  header:  {d[ptr:ptr + HEADER].hex(' ')}")
        print(f"  inner:   {d[ptr + HEADER:ptr + inner].hex(' ')}")
        print(f"             (8 bytes copied into the transform's state, 0x10 skipped)")
        print(f"  payload: {length - inner:,} bytes of ciphertext "
              f"({(length - inner) / 1048576:.2f} MiB)")
        print("  parse: OK -- non-NULL start, length >= 0x59; the decoder will run")
        print("           it is keyed from obj[+0x5d0] and can still fail authentication")


if __name__ == '__main__':
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    for p in sys.argv[1:]:
        scan(p)
        print()
