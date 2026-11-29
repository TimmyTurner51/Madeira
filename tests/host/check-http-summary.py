#!/usr/bin/env python3
"""Always-on [http] response summary (wine/dlls/winhttp/request.c); no Wine runs.

Forza Horizon 6 resolves every Xbox Live / Horizon Life hostname
(xsts.auth.xboxlive.com, achievements.xboxlive.com, userpresence, peoplehub,
rta, gameservices.fh6.forzamotorsport.net, playfabapi) but the only evidence in
a WINEDEBUG=-all log is the ws2_32 [dns] lines. DNS proves the title TRIES to
sign in; it says nothing about whether the exchange succeeded. That gap is why
"Xbox Live verified" was never actually established.

The fix is one line per completed response, printed from read_reply() -- the
single function every HTTP response for every handle passes through. This check
pins the three ways that can silently degrade into uselessness:

1. the print must live in read_reply(), not in a caller, or it covers only the
   paths somebody remembered to instrument;
2. the host and verb must come from the request/connect structs, or the line
   cannot be attributed to a service;
3. the query string must be stripped. The sign-in paths carry OAuth/XSTS
   material in the query, and a diagnostic that writes live tokens into a
   user's log is worse than no diagnostic at all.
"""
import re
from pathlib import Path

root = Path(__file__).resolve().parents[2]
src = (root / 'wine/dlls/winhttp/request.c').read_text()

failures = []


def check(name, ok, detail=""):
    print(("ok   " if ok else "FAIL ") + name + (f" -- {detail}" if detail and not ok else ""))
    if not ok:
        failures.append(name)


def body_of(signature):
    """Return the brace-balanced body of the function DEFINITION for this signature.

    The forward declaration has the same text, so match only where the signature is
    followed by an opening brace (allowing a newline) and not by a semicolon.
    """
    pattern = re.compile(re.escape(signature) + r'\s*\{')
    m = pattern.search(src)
    if not m:
        raise AssertionError(f"no definition found for {signature}")
    brace = m.end() - 1
    depth = 0
    for i in range(brace, len(src)):
        if src[i] == '{':
            depth += 1
        elif src[i] == '}':
            depth -= 1
            if depth == 0:
                return src[brace:i]
    raise AssertionError(f"unbalanced braces for {signature}")


read_reply = body_of('static DWORD read_reply( struct request *request )')

# 1. emitted from the single response choke point
check("summary is printed from read_reply()", '[http] #' in read_reply)

# ...and nowhere else, so there is exactly one code path to trust.
check("summary is emitted in exactly one place", src.count('[http] #') == 1,
      f"found {src.count('[http] #')} occurrences")

# 2. attribution: host + verb come from the request structures
check("host is taken from the connect hostname",
      'request->connect->hostname' in read_reply)
check("verb is taken from the request", 'request->verb' in read_reply)
check("status is the parsed status_code", 'debugstr_w( status_code )' in read_reply)

# 3. no credential material may reach the log
check("query string is stripped before printing", "strchr( path_a, '?' )" in read_reply)

# The strip has to happen before the fprintf, not after, or it is decorative.
check("query strip precedes the print",
      read_reply.index("strchr( path_a, '?' )") < read_reply.index('[http] #'))

# Truncated conversions must not run past their buffers.
check("conversion buffers are force-terminated",
      'host_a[sizeof(host_a) - 1] = 0' in read_reply and
      'path_a[sizeof(path_a) - 1] = 0' in read_reply)

# The counter must be atomic: read_reply can run on several threads at once.
check("request counter is interlocked", 'InterlockedIncrement( &http_resp_total )' in read_reply)

# 4. it must not disturb the protocol: the print goes after the 100-Continue
#    loop, so interim responses are not reported as real ones. A missing loop is
#    itself a failure - that is the mutant that reports "100" as a real status.
_continue_loop = 'while (!wcscmp( status_code, L"100" ))'
check("the 100-Continue loop still exists", _continue_loop in read_reply)
check("printed after the 100-Continue loop",
      _continue_loop in read_reply and
      read_reply.index(_continue_loop) < read_reply.index('[http] #'))

# 5. the response must still be processed identically
check("process_header still follows the print",
      read_reply.index('[http] #') < read_reply.index('process_header( request, L"Status"'))

if failures:
    print(f"\n{len(failures)} check(s) failed")
    raise SystemExit(1)
print("\nall checks passed")
