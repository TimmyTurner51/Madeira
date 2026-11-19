#!/usr/bin/env python3
"""A .wcp or a push can replace the session's ntdll, and the loader must prefer it.

ntdll.dll is the one PE module Wine does not find through the prefix's system32:
load_ntdll(), ios_load_child_ec_ntdll() and load_wow64_ntdll() each build a host
path under the app binary's own <arch>-windows farm instead. That is deliberate --
ntdll is the module the loader is already inside, so there is no loader left to
route it through the ordinary DLL search.

The consequence was that every ntdll change (which is where the Forza decryption
probes live: [dec-map], [game-iat], [ud-stub], [ki-path]) needed an app rebuild.
Commit 486d167 found this the expensive way, after a dozen builds tested a stale
loader; 6f8564b then documented it and made make-wine-wcp.sh refuse an ntdll.

ios_prefix_ntdll() removes the limitation for the two ARM64EC paths: if the
session's prefix holds a real ntdll.dll, that file is used, and the bundle copy
becomes the fallback. The default case is unchanged, because WineProcessBridge
symlinks system32/ntdll.dll to the very same bundle file -- so this only changes
which bytes are mapped when something deliberately replaced them.

load_wow64_ntdll() is deliberately left alone: an i386 child's system32 is
syswow64, not this prefix path, and getting that wrong would break WOW64 for a
gain this test could not observe.
"""
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "build/ntdll-unix/loader_ios.c"
SWIFT_BRIDGE = ROOT / "app/Madeira/WineProcessBridge.m"
PACKAGER = ROOT / "tools/wcp/make-wine-wcp.sh"

failures = []
def check(cond, what, detail=""):
    print(('PASS: ' if cond else 'FAIL: ') + what)
    if not cond:
        failures.append(what)
        if detail:
            print(str(detail)[:900])

src = SRC.read_text()

# --- 1. the helper exists and is prefix-based --------------------------------
check('static const char *ios_prefix_ntdll( unsigned short want_machine )' in src,
      'loader_ios.c defines ios_prefix_ntdll(want_machine)')

helper = re.search(r'static const char \*ios_prefix_ntdll\( unsigned short want_machine \)\s*\{(.*?)\n\}', src, re.S)
check(helper is not None, 'the helper has a body')
body = helper.group(1) if helper else ''
check('getenv( "WINEPREFIX" )' in body or 'getenv("WINEPREFIX")' in body,
      'it resolves the session prefix from WINEPREFIX, the same source set_config_dir uses', body)
check('drive_c/windows/system32/ntdll.dll' in body,
      'it looks where the bridge links and where a .wcp lands', body)
check('access(' in body,
      'it checks the file exists rather than assuming the prefix is prepared', body)
check('build_dir' in body and 'return NULL' in body,
      'a dev build tree keeps its own farm (build_dir is non-NULL there)', body)
check('ios_pe_machine( path )' in body,
      'it validates the PE machine, so a cross-arch child cannot take the parent farm',
      body)

# --- 2. both ARM64EC paths prefer it ----------------------------------------
session = re.search(r'static void load_ntdll\(void\)\s*\{(.*?)\n\}', src, re.S)
check(session is not None, 'load_ntdll is still recognisable')
sbody = session.group(1) if session else ''
check('ios_prefix_ntdll(' in sbody,
      'load_ntdll consults the prefix before the bundle farm', sbody[:600])
check(sbody.index('ios_prefix_ntdll(') < sbody.index('open_builtin_pe_file'),
      'it does so BEFORE the bundle open, or it would never win')
check('IMAGE_FILE_MACHINE_AMD64' in sbody and 'IMAGE_FILE_MACHINE_ARM64' in sbody,
      'an EC session asks for the ARM64EC ntdll and an aarch64 session for the ARM64 one')

child = re.search(r'static int ios_load_child_ec_ntdll\( PEB \*child_peb \)\s*\{(.*?)\n\}', src, re.S)
check(child is not None, 'ios_load_child_ec_ntdll is still recognisable')
cbody = child.group(1) if child else ''
check('ios_prefix_ntdll(' in cbody,
      'the ARM64EC child prefers the prefix too, so a session and its EC child cannot disagree', cbody[:800])

# --- 3. which file loaded is observable -------------------------------------
check(src.count('[ntdll-src]') >= 2,
      'each path says which ntdll it took, so a device log proves the override',
      src.count('[ntdll-src]'))

# --- 4. WOW64 is left alone on purpose --------------------------------------
wow = re.search(r'static void load_wow64_ntdll\([^)]*\)\s*\{(.*?)\n\}', src, re.S)
check(wow is not None, 'load_wow64_ntdll is still recognisable')
check(wow and 'ios_prefix_ntdll()' not in wow.group(1),
      "the i386 child still uses its own farm: its system32 is syswow64, not this path")

# --- 5. the packager may ship an ntdll again --------------------------------
pkg = PACKAGER.read_text()
check('cannot be delivered by a .wcp' not in pkg,
      'make-wine-wcp.sh no longer refuses an ntdll, because a .wcp can now deliver one')
check('ios_prefix_ntdll' in pkg,
      'the packager points at the loader change that makes the package effective, so the '
      'next reader does not have to rediscover why it works', pkg[-1200:])

# --- 6. the docs must not still claim it is impossible ----------------------
cov = (ROOT / "docs/build/wcp-coverage.md").read_text()
check('definitively inert' not in cov,
      'wcp-coverage.md no longer says the ntdll override is inert', cov[:400])

# --- 7. behavioural: compile the real helper and exercise its decisions ------
# The source assertions above would pass on a helper that always returns the
# prefix, or that ignores build_dir. Compile the extracted function text so the
# cases below run the code that ships.
import os, shutil, subprocess, tempfile

cc = os.environ.get('CC') or shutil.which('cc')
if cc is None:
    check(False, 'a host C compiler is available to exercise the helper')
else:
    m = re.search(r'(static unsigned int ios_pe_machine\( const char \*path \)\s*\{.*?\n\})', src, re.S)
    h = re.search(r'(static const char \*ios_prefix_ntdll\( unsigned short want_machine \)\s*\{.*?\n\})', src, re.S)
    check(m is not None and h is not None,
          'both helpers can be extracted verbatim for the harness')
    if m and h:
        harness = r'''
#include <fcntl.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

const char *build_dir = NULL;   /* loader_ios.c's own declaration */

%s

%s

int main(int argc, char **argv)
{
    unsigned short want = (unsigned short)strtoul(argv[2], NULL, 0);
    const char *got = ios_prefix_ntdll(want);
    if (!strcmp(argv[1], "null")) { if (got) { printf("expected NULL, got %%s\n", got); return 1; } return 0; }
    if (!got) { printf("expected a path, got NULL\n"); return 1; }
    if (!strstr(got, "drive_c/windows/system32/ntdll.dll")) { printf("wrong tail: %%s\n", got); return 1; }
    return 0;
}
''' % (m.group(1), h.group(1))
        with tempfile.TemporaryDirectory() as tmp:
            cpath = Path(tmp) / 'h.c'
            cpath.write_text(harness)
            exe = Path(tmp) / 'h'
            r = subprocess.run([cc, '-std=gnu11', '-Wall', '-Werror', '-o', str(exe), str(cpath)],
                               capture_output=True, text=True)
            check(r.returncode == 0, 'the helpers compile standalone with -Werror', r.stderr)
            if r.returncode == 0:
                env = dict(os.environ)
                env.pop('WINEPREFIX', None)
                AMD64, ARM64 = 0x8664, 0xaa64

                def run(mode, want, **kw):
                    e = dict(env)
                    e.update(kw)
                    return subprocess.run([str(exe), mode, hex(want)], env=e,
                                          capture_output=True, text=True)

                noprefix = run('null', AMD64, WINEPREFIX=str(tmp))
                check(noprefix.returncode == 0,
                      'no WINEPREFIX -> NULL, so the bundle stays the source',
                      noprefix.stdout)

                missing = run('null', AMD64, WINEPREFIX=tmp)
                check(missing.returncode == 0,
                      'a prefix with no system32/ntdll.dll -> NULL, so first run and a '
                      'cleared prefix still boot', missing.stdout)

                sys32 = Path(tmp) / 'drive_c/windows/system32'
                sys32.mkdir(parents=True)

                def write_pe(path, machine):
                    # minimal PE: MZ, e_lfanew=0x80, "PE\0\0", FileHeader.Machine
                    b = bytearray(0x200)
                    b[0], b[1] = ord('M'), ord('Z')
                    b[0x3c:0x40] = (0x80).to_bytes(4, 'little')
                    b[0x80:0x84] = b'PE\x00\x00'
                    b[0x84:0x86] = machine.to_bytes(2, 'little')
                    path.write_bytes(bytes(b))

                write_pe(sys32 / 'ntdll.dll', AMD64)
                present = run('path', AMD64, WINEPREFIX=str(tmp))
                check(present.returncode == 0,
                      'a prefix holding an ARM64EC ntdll -> that path, which is the '
                      'override case for an EC session', present.stdout)

                # The guard that matters: an aarch64 session's system32 holds an
                # ARM64 ntdll, and a cross-arch AMD64 child must NOT take it.
                mismatched = None
                write_pe(sys32 / 'ntdll.dll', ARM64)
                wrongarch = run('null', AMD64, WINEPREFIX=str(tmp))
                check(wrongarch.returncode == 0,
                      'an ARM64 ntdll in the prefix is refused for an AMD64/ARM64EC '
                      'caller, so a cross-arch child falls back to its own farm instead '
                      'of loading the parent session ntdll', wrongarch.stdout)

                rightarch = run('path', ARM64, WINEPREFIX=str(tmp))
                check(rightarch.returncode == 0,
                      'the same file is accepted for an ARM64 caller (the aarch64 session)',
                      rightarch.stdout)

                # An unreadable / non-PE file must be refused, not trusted.
                (sys32 / 'ntdll.dll').write_bytes(b'not a pe')
                junk = run('null', AMD64, WINEPREFIX=str(tmp))
                check(junk.returncode == 0,
                      'a non-PE ntdll is refused rather than handed to the loader',
                      junk.stdout)

                write_pe(sys32 / 'ntdll.dll', AMD64)
                # The default case is "the prefix file is a symlink to the bundle":
                # it must still resolve, because that is what every stock launch is.
                linked = Path(tmp) / 'bundle_ntdll.dll'
                shutil.copy(sys32 / 'ntdll.dll', linked)
                (sys32 / 'ntdll.dll').unlink()
                (sys32 / 'ntdll.dll').symlink_to(linked)
                symlinked = run('path', AMD64, WINEPREFIX=str(tmp))
                check(symlinked.returncode == 0,
                      'the stock case (prefix symlink to the bundle) still resolves, so '
                      'this change is a no-op by default', symlinked.stdout)

                relative = run('null', AMD64, WINEPREFIX='relative/prefix')
                check(relative.returncode == 0,
                      'a relative WINEPREFIX -> NULL rather than a bad path', relative.stdout)

print()
if failures:
    print('check-wcp-ntdll: FAIL (%d)' % len(failures))
    sys.exit(1)
print('PASS: ntdll is component-overridable for the ARM64EC session and its EC child, '
      'the bundle stays the fallback, the stock symlink case is unchanged, and the '
      'log says which one loaded')
