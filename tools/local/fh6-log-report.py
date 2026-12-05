#!/usr/bin/env python3
"""fh6-log-report.py -- one-shot diagnostic report from a Madeira/FH6 log.

Why this exists: every FH6 investigation so far started by grepping a 10 MB log
for a different pattern (crash rip, .345 aborts, hitch histogram, footprint,
backpatch counts), and every time the answer to one question buried the others.
This prints them together, in the order they matter, from a single file.

    tools/local/fh6-log-report.py /tmp/c2.log
    tools/local/fh6-log-report.py --json /tmp/c2.log
"""
import json
import re
import sys

MAX_SHOW = 8


def read(path):
    with open(path, "rb") as f:
        return f.read().decode("utf-8", "replace").splitlines()


def grab(lines, pat, limit=MAX_SHOW, flags=0):
    rx = re.compile(pat, flags)
    return [ln for ln in lines if rx.search(ln)][:limit]


def count(lines, pat, flags=0):
    rx = re.compile(pat, flags)
    return sum(1 for ln in lines if rx.search(ln))


def last_num(line, pat, cast=float):
    m = re.findall(pat, line)
    return cast(m[-1]) if m else None


def section(title):
    print()
    print("=" * 78)
    print(title)
    print("=" * 78)


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    as_json = "--json" in sys.argv
    if not args:
        print(__doc__)
        return 2
    path = args[0]
    L = read(path)
    r = {"file": path, "lines": len(L)}

    # ---------------------------------------------------------------- routing
    # Which farms this session used decides which WCP override can possibly
    # win: ${sysarm64ec} -> sysx64 in an aarch64 session, system32 otherwise.
    routing = grab(L, r"PE routing|Farm sysx64|Farm sysaa64", 4)
    r["routing"] = routing

    # ------------------------------------------------------------------- wcp
    r["wcp_summary"] = grab(L, r"\[wcp\] \d+ enabled", 1)
    r["wcp_fail_detail"] = grab(L, r"\[wcp\] link failed", 20)
    r["wcp_links"] = count(L, r"\[wcp\]")

    # ---------------------------------------------------------- image sizes
    # SizeOfImage is how a rebuilt DLL is identified in a run: the patched
    # builds differ in size, the shipped ones don't.
    imgs = {}
    for ln in L:
        m = re.search(r"\[jit-pool\] image 0x([0-9a-f]+)\+0x([0-9a-f]+) \(([^)]+)\)", ln)
        if m:
            imgs.setdefault(m.group(3), []).append(int(m.group(2), 16))
    r["images"] = {k: [hex(v) for v in vs] for k, vs in imgs.items()}

    # ----------------------------------------------------------------- crash
    r["faults"] = grab(L, r"\[fault_rip\]|\[mach_exc\] UNHANDLED", 10)
    r["guest_regs"] = grab(L, r"\[guest-regs\]", 2)
    r["guest_x86"] = grab(L, r"\[guest-x86-post32\]|x86 @rip:", 2)
    r["unhandled"] = count(L, r"UNHANDLED")

    # ------------------------------------------------------- d3d12 refusals
    # A refused creation returns an error UE may not check -- it changes
    # behavior silently, so these must be zero.
    r["refused"] = count(L, r"resource creation REFUSED")
    r["placed_fallback"] = count(L, r"could not go into")
    r["standalone"] = count(L, r"NOT in the heap: standalone")
    r["cb_in_error"] = count(L, r"command buffers: \d+ retired, [1-9]\d* ENDED IN ERROR")
    r["sample_refusals"] = grab(L, r"REFUSED|could not go into|ENDED IN ERROR", 6)

    # ------------------------------------------------------------ backpatch
    # FEX repatches unaligned release/acquire atomics by trapping; each is a
    # pipeline stall on the thread that executes it.
    r["backpatch_total"] = None
    bp = grab(L, r"UNALIGNED-BACKPATCH #\d+", 100000)
    if bp:
        r["backpatch_total"] = last_num(bp[-1], r"#(\d+)", int)
    r["backpatch_kinds"] = {}
    for ln in bp:
        m = re.search(r"kind=(\S+)", ln)
        if m:
            r["backpatch_kinds"][m.group(1)] = r["backpatch_kinds"].get(m.group(1), 0) + 1

    # ---------------------------------------------------------------- stalls
    stalls = grab(L, r"game presents \+0 \(STALLED", 100000)
    r["stall"] = stalls[-1] if stalls else None
    r["presents_last"] = (last_num(stalls[-1], r"STALLED ([\d.]+) s", float) if stalls else 0)

    # --------------------------------------------------------------- hitches
    hx = re.compile(r"\[perf\].*hitch [\d:.]+: frame ([\d.]+)ms")
    ms = [float(m.group(1)) for m in (hx.search(ln) for ln in L) if m and m.group(1)]
    if ms:
        ms.sort()
        over = lambda t: sum(1 for x in ms if x > t)  # noqa: E731
        r["hitch"] = {
            "count": len(ms),
            "max_ms": round(ms[-1], 1),
            "p50_ms": round(ms[len(ms) // 2], 1),
            "p99_ms": round(ms[int(len(ms) * 0.99)], 1),
            "over_50ms": over(50),
            "over_200ms": over(200),
            "over_500ms": over(500),
        }

    # ------------------------------------------------------------- footprint
    fp = [(int(m.group(1)), int(m.group(2))) for m in
          (re.search(r"\[footprint\].*phys=(\d+) MB \(peak (\d+)\)", ln) for ln in L) if m]
    if fp:
        peaks = [p for _, p in fp]
        r["footprint"] = {
            "samples": len(fp),
            "first_mb": fp[0][0], "last_mb": fp[-1][0],
            "min_mb": min(peaks), "peak_mb": max(peaks),
        }

    holes = grab(L, r"\[holes<64G\].*free=", 100000)
    if holes:
        free = [last_num(h, r"free=(\d+) MB", int) for h in holes]
        largest = [last_num(h, r"largest=(\d+) MB", int) for h in holes]
        r["va_holes"] = {"last_free_mb": free[-1], "min_free_mb": min(free),
                         "last_largest_mb": largest[-1], "min_largest_mb": min(largest)}

    # ------------------------------------------------------------------ APIs
    top = grab(L, r"\[xp-api-top\]", 1)
    r["hot_api"] = top[0].split("samples:", 1)[-1].strip()[:400] if top else None
    api = grab(L, r"\[xp-api\] .*x64->EC", 1)
    r["cross_arch"] = api[0].split("|")[0].strip()[:160] if api else None

    # ------------------------------------------------------------------ print
    if as_json:
        print(json.dumps(r, indent=2))
        return 0

    section("ROUTING (decides which farm a WCP override can reach)")
    for ln in routing:
        print("  " + ln.strip()[:150])

    section(f"WCP  ({r['wcp_links']} [wcp] lines)")
    for ln in r["wcp_summary"]:
        print("  " + ln.strip()[:150])
    if r["wcp_fail_detail"]:
        print("  failures named:")
        for ln in r["wcp_fail_detail"]:
            print("    " + ln.strip()[:150])
    else:
        print("  !! failed links reported but NOT ONE was named -- every failed++")
        print("     path in madeira_apply_wcp_components() prints, so the count")
        print("     and the detail disagree. Do not trust the count.")

    # Only the modules an override can land on, plus any whose size varies. A
    # rebuilt DLL is identified by SizeOfImage, so a module that appears with
    # one size in every process is being loaded from a single farm.
    section("IMAGES LOADED (SizeOfImage identifies a rebuilt DLL)")
    watch = {"comctl32.dll", "ucrtbase.dll", "d3d12.dll", "d3d12core.dll",
             "madeira_d3d12.dll", "winhttp.dll", "ntdll.dll", "kernelbase.dll",
             "libarm64ecfex.dll", "xtajit64.dll"}
    for name in sorted(r["images"]):
        sizes = r["images"][name]
        if name in watch or name == "(?)":
            print(f"  {name:24s} {', '.join(sizes)}")
    print("  (a rebuilt DLL shows a second, larger size next to the shipped one)")

    section("CRASH")
    if r["unhandled"]:
        for ln in r["faults"]:
            print("  " + ln.strip()[:150])
        for ln in r["guest_regs"] + r["guest_x86"]:
            print("  " + ln.strip()[:150])
        stall = r["stall"] or ""
        print(f"\n  title stopped presenting after the fault: {r['presents_last']:.0f}s")
    else:
        print("  no unhandled fault in this log")

    section("D3D12 FAILURES (must all be zero)")
    print(f"  refusal log lines          {r['refused']}")
    print(f"  placement fell back        {r['placed_fallback']}")
    print(f"  standalone (not placed)    {r['standalone']}")
    print(f"  command buffers in error   {r['cb_in_error']}")
    for ln in r["sample_refusals"]:
        print("    " + ln.strip()[:150])

    section("FEX ATOMIC BACKPATCH (each one is a trap + repatch stall)")
    print(f"  total events               {r['backpatch_total']}")
    for k, v in sorted(r["backpatch_kinds"].items(), key=lambda kv: -kv[1]):
        print(f"    {k or '(unnamed)':22s} {v}")

    section("HITCHES")
    if "hitch" in r:
        h = r["hitch"]
        print(f"  {h['count']} hitches | p50 {h['p50_ms']}ms  p99 {h['p99_ms']}ms  max {h['max_ms']}ms")
        print(f"  >50ms {h['over_50ms']}   >200ms {h['over_200ms']}   >500ms {h['over_500ms']}")
    else:
        print("  no [perf] hitch lines")

    section("MEMORY / VA")
    if "footprint" in r:
        f = r["footprint"]
        print(f"  phys {f['first_mb']} -> {f['last_mb']} MB (peak {f['peak_mb']}) over {f['samples']} samples")
    if "va_holes" in r:
        v = r["va_holes"]
        print(f"  <64G holes: last free {v['last_free_mb']} MB, min {v['min_free_mb']} MB, "
              f"largest {v['last_largest_mb']} MB (min {v['min_largest_mb']})")

    section("HOTTEST CROSS-ARCH CALL TARGETS")
    if r["cross_arch"]:
        print("  " + r["cross_arch"])
    if r["hot_api"]:
        print("  " + r["hot_api"])
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
