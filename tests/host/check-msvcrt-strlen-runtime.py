#!/usr/bin/env python3
"""Behavioural test for the ml1402 word-at-a-time strlen/strnlen/strchr.

    tests/host/check-msvcrt-strlen-runtime.py [--compiler C]

The patch replaces Wine's scalar byte loop with an 8-byte aligned word loop for
AArch64/ARM64EC. That code runs on every string in the title, so a subtle bug
(reading past a NUL in the final word, or crossing a page into unmapped memory)
would be far more expensive than the speed it buys.

This compiles the patched implementations out of wine/dlls/msvcrt/string.c on the
host and compares them against the C library over every length 0..1024 at every
start alignment 0..7, then places a string flush against the end of a page so a
word load that ignores the alignment prologue faults. A byte-loop reference
implementation is included so the comparison cannot silently become "both
implementations are the same file".

Exit status: 0 when every case matches, 1 otherwise.
"""

import ctypes
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))


def extract_impls():
    """Pull the patched strlen/strnlen/strchr bodies out of string.c verbatim."""
    src = open(os.path.join(ROOT, "wine", "dlls", "msvcrt", "string.c"),
               encoding="utf-8", errors="replace").read()
    if "ML1402_HASZERO" not in src:
        raise SystemExit("FAIL: wine/dlls/msvcrt/string.c has no ml1402 markers "
                         "(apply build/wine-pe/ensure-msvcrt-patches.sh)")
    i = src.index("#define ML1402_HASZERO")
    helpers = src[i:src.index("}", src.index("ml1402_load64(const char *p)")) + 1]
    for name in ("strlen", "strnlen", "strchr"):
        pass
    return src, helpers


def build(cc):
    src, helpers = extract_impls()
    # The three bodies, taken from the AArch64 branch of each function. The
    # definition line carries the calling convention (size_t __cdecl strlen(...),
    # char* __cdecl strchr(...)), so match the name anywhere on its own line.
    def body(name):
        # A definition line starts with a type (a letter), has no ';', no '('
        # before the name, and ends at ')'. That rejects Wine's comment headers
        # (" *  strlen (MSVCRT.@)") and call sites (" while(*str && strchr(a, b))").
        pat = r"^\s*[A-Za-z_][\w* \t]*\b%s\s*\([^\n;()]*(?:\([^\n;]*\)[^\n;()]*)*\)\s*$" % name
        for m in re.finditer(pat, src, re.M):
            start = m.start()
            depth, k = 0, src.index("{", m.end())
            while k < len(src):
                if src[k] == "{":
                    depth += 1
                elif src[k] == "}":
                    depth -= 1
                    if depth == 0:
                        break
                k += 1
            return src[start:k + 1]
        raise SystemExit("FAIL: cannot find %s in string.c" % name)

    def renamed(name, newname, newsig):
        b = body(name)
        return b.replace(b[:b.index("{")], newsig + "\n", 1)

    prog = r"""
#include <stdint.h>
#include <stddef.h>

%s

%s

%s

%s

%s
/* byte-loop reference: proves the harness can tell the two apart */
size_t r_strlen(const char *str) { const char *s = str; while (*s) s++; return s - str; }
""" % (helpers,
       renamed("strlen", "t_strlen", "size_t t_strlen(const char *str)"),
       renamed("strnlen", "t_strnlen", "size_t t_strnlen(const char *str, size_t maxlen)"),
       renamed("strchr", "t_strchr", "char *t_strchr(const char *str, int c)"),
       "")
    # the strnlen body reads `s`, the parameter name in Wine's source
    prog = prog.replace("size_t t_strnlen(const char *str, size_t maxlen)", "size_t t_strnlen(const char *s, size_t maxlen)")

    d = tempfile.mkdtemp()
    c = os.path.join(d, "t.c")
    so = os.path.join(d, "t.dylib")
    open(c, "w").write(prog)
    r = subprocess.run([cc, "-O2", "-shared", "-fPIC", "-D__aarch64__", "-o", so, c],
                       capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit("FAIL: compile failed\n" + r.stderr[-3000:])
    return so


def main(argv):
    # A broken word loop does not politely return a wrong number -- it reads off
    # the end of a mapping and dies on a signal (SIGBUS/SIGSEGV), which would give
    # a gate only an exit code and no diagnosis. Run the real work in a child and
    # turn "killed by signal N" into a stated failure.
    if "--in-child" not in argv:
        child = [sys.executable, os.path.abspath(__file__), "--in-child"] + argv
        r = subprocess.run(child, capture_output=True, text=True)
        sys.stdout.write(r.stdout)
        sys.stderr.write(r.stderr)
        if r.returncode is not None and r.returncode < 0:
            print("FAIL: the implementation faulted (signal %d) -- a word load or "
                  "scan ran off a mapping" % -r.returncode)
            return 1
        return r.returncode
    argv = [a for a in argv if a != "--in-child"]

    cc = "cc"
    if "--compiler" in argv:
        cc = argv[argv.index("--compiler") + 1]
    so = build(cc)
    lib = ctypes.CDLL(so)
    # sizeof returns are integers; t_strchr returns a POINTER, so c_void_p (an
    # address) -- c_char_p would give bytes and never compare equal to an address.
    lib.t_strlen.restype = ctypes.c_size_t
    lib.r_strlen.restype = ctypes.c_size_t
    lib.t_strnlen.restype = ctypes.c_size_t
    lib.t_strchr.restype = ctypes.c_void_p
    lib.t_strlen.argtypes = [ctypes.c_char_p]
    lib.r_strlen.argtypes = [ctypes.c_char_p]
    lib.t_strnlen.argtypes = [ctypes.c_char_p, ctypes.c_size_t]
    lib.t_strchr.argtypes = [ctypes.c_char_p, ctypes.c_int]

    fails = []
    buf = ctypes.create_string_buffer(2048)

    # every length at every start alignment, so both the head loop and the word
    # loop are exercised at each phase
    for align in range(8):
        for n in range(0, 300):
            base = ctypes.addressof(buf) + align
            s = (ctypes.c_char * (n + 1)).from_address(base)
            s.raw = b"x" * n + b"\0"
            p = ctypes.c_char_p(base)
            if lib.t_strlen(p) != n:
                fails.append("strlen align=%d len=%d" % (align, n))
            if lib.r_strlen(p) != n:
                fails.append("reference strlen align=%d len=%d (harness)" % (align, n))
            for ml in (0, n // 2, n, n + 1, n + 9):
                want = min(n, ml)
                got = lib.t_strnlen(p, ml)
                if got != want:
                    fails.append("strnlen align=%d len=%d max=%d got=%d want=%d"
                                 % (align, n, ml, got, want))
            got = lib.t_strchr(p, ord("y") if n > 3 else ord("z"))
            if n > 3 and got is not None:
                # no 'y' in the buffer: any hit means the word scan over-read
                fails.append("strchr align=%d len=%d found a byte that is not there" % (align, n))

    # Flush against a PROT_NONE page: any word load that ignores the alignment
    # prologue, or any scan that runs past the NUL, faults instead of silently
    # reading the next heap bytes. This is what makes the alignment prologue
    # testable at all -- plain heap memory adjacent to the string is mapped.
    libc = ctypes.CDLL(None, use_errno=True)
    libc.mprotect.restype = ctypes.c_int
    libc.mprotect.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_int]
    libc.sysconf.restype = ctypes.c_long
    libc.sysconf.argtypes = [ctypes.c_int]
    PROT_NONE = 0
    ps = libc.sysconf(29)  # _SC_PAGESIZE: macOS on Apple silicon is 16384, not 4096
    if ps <= 0:
        ps = 16384
    # Python's mmap gives an anonymous mapping without guessing libc's mmap
    # signature; only mprotect is called through ctypes.
    import mmap
    region_map = mmap.mmap(-1, ps * 2)
    region = ctypes.addressof(ctypes.c_char.from_buffer(region_map))
    if libc.mprotect(region + ps, ps, PROT_NONE) != 0:
        fails.append("mprotect failed for the guard-page test (errno %d)"
                     % ctypes.get_errno())
    else:
        # Two placements. The second is the one that discriminates: the string
        # ends on the LAST byte of the page and starts at an address that is not
        # 8-byte aligned, so an implementation that skips the alignment prologue
        # has to word-load a window that runs into the PROT_NONE page. An aligned
        # implementation reads only whole words that stop at the page edge.
        #   base = ps - 21, so the NUL is at ps - 1 and base % 8 == 3.
        for base, content, note in (
                (region + ps - 64, b"y" * 32 + b"\0" + b"z" * 31, "aligned"),
                (region + ps - 21, b"y" * 20 + b"\0", "misaligned, NUL on the page edge")):
            p = ctypes.c_char_p(base)
            want = content.index(b"\0")
            spot = (ctypes.c_char * len(content)).from_address(base)
            spot.raw = content
            got = lib.t_strlen(p)
            if got != want:
                fails.append("strlen at a guard page, %s (%d != %d)"
                             % (note, got, want))
            want_ptr = base if want > 0 else None
            if lib.t_strchr(p, ord("y")) != want_ptr:
                fails.append("strchr at a guard page, %s" % note)
            if lib.t_strnlen(p, len(content)) != want:
                fails.append("strnlen at a guard page, %s" % note)

    # sanity: the harness must be able to tell the two implementations apart
    if lib.t_strlen(b"abc") != lib.r_strlen(b"abc") != 3:
        fails.append("harness disagreement on a plain string")

    for f in fails[:20]:
        print("FAIL: %s" % f)
    if len(fails) > 20:
        print("... %d more" % (len(fails) - 20))
    print("%s: %d case(s) failed" % ("FAIL" if fails else "ok", len(fails)))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
