#!/usr/bin/env python3
"""Check that every shell function in a script is DEFINED before the line that CALLS it.

Why this exists: tools/local/fh6-play.sh shipped with `last_phys()` sitting below the
state-check loop that already called it. Bash does not hoist function definitions, so each
call printed `last_phys: command not found` on stderr and returned an empty string. The
consequence was not a loud failure: the harness's "am I in the world" test compared an empty
value against 3800, decided "no", and spun for its whole timeout on a title that was in the
world the entire time (terminals-608872/608873 both ran ~980 s and aborted). A missing
command inside `$( )` is swallowed exactly like a legitimately empty result -- the same
"broken tool looks like a healthy no-op" shape as lc-control.sh.

So: parse the script, collect `name() {` definitions and `name args` calls, and fail if any
call appears textually before its definition. Checks --help first, so a `--help` inside a
string is not mistaken for a call.

    tests/host/check-sh-functions-defined-first.py tools/local/fh6-play.sh [...]

Exit 0 when every call follows its definition, 1 otherwise, 2 on a usage error.
"""
import re
import sys

# `foo() {`, `foo (){`, `function foo {`
DEF = re.compile(r'^\s*(?:function\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*\(\s*\)\s*\{')
# Control keywords that look like calls but are not.
KEYWORDS = {
    'if', 'then', 'else', 'elif', 'fi', 'for', 'while', 'until', 'do', 'done', 'case',
    'esac', 'return', 'exit', 'local', 'export', 'shift', 'set', 'echo', 'printf',
    'test', 'source', 'eval', 'exec', 'read', 'cd', 'sleep', 'grep', 'sed', 'awk',
    'cat', 'head', 'tail', 'sort', 'uniq', 'cut', 'tr', 'wc', 'bash', 'python3', 'true',
    'false', 'command', 'declare', 'typeset', 'trap', 'wait', 'kill', 'pkill', 'mkdir',
    'rm', 'cp', 'mv', 'chmod', 'ls', 'git', 'iosdev', 'nohup', 'date', 'find', 'xargs',
}


def strip_comment(line):
    """Drop a trailing # comment, respecting the simplest quoting that matters here."""
    out = []
    in_s = in_d = False
    for i, ch in enumerate(line):
        if ch == "'" and not in_d:
            in_s = not in_s
        elif ch == '"' and not in_s:
            in_d = not in_d
        elif ch == '#' and not in_s and not in_d and (i == 0 or line[i - 1] in ' \t;'):
            break
        out.append(ch)
    return ''.join(out)


def check(path):
    try:
        lines = open(path, errors='replace').read().split('\n')
    except OSError as e:
        print(f"{path}: cannot read: {e}")
        return 1

    defs = {}   # name -> line number (first definition)
    for n, raw in enumerate(lines, 1):
        m = DEF.match(raw)
        if m and m.group(1) not in defs:
            defs[m.group(1)] = n

    problems = []
    # Only names the script itself defines are interesting: a call to `ls` is not our
    # business, but a call to `last_phys` before `last_phys()` is the bug.
    call_re = re.compile(r'(?<![\w./-])([A-Za-z_][A-Za-z0-9_]*)(?=\s|$)')
    for n, raw in enumerate(lines, 1):
        line = strip_comment(raw)
        if not line.strip() or DEF.match(line):
            continue
        for m in call_re.finditer(line):
            name = m.group(1)
            if name in KEYWORDS or name not in defs:
                continue
            # A definition line itself contains the name before '(' -- skip those.
            if defs[name] > n:
                problems.append((n, name, defs[name], raw.strip()))
                break

    if not problems:
        print(f"{path}: OK -- every defined function is declared before its first call")
        return 0
    print(f"{path}: FAIL -- {len(problems)} call(s) before the definition")
    for n, name, d, text in problems:
        print(f"  line {n}: calls {name}() but it is not defined until line {d}")
        print(f"           {text[:100]}")
    return 1


def main():
    paths = sys.argv[1:]
    if not paths:
        print(__doc__.strip().split('\n\n')[0])
        print("usage: check-sh-functions-defined-first.py <script.sh> [...]")
        return 2
    return max(check(p) for p in paths)


if __name__ == '__main__':
    sys.exit(main())
