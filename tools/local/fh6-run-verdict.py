#!/usr/bin/env python3
"""One device run, every open question, answered from the log.

The binding constraint on this campaign is the cost of a run: the device has to
be unlocked, cooled, charged, and driven by hand, and a run that answers four
questions out of five costs another one. This reads a captured log and states,
per question, PASS / FAIL / UNKNOWN with the lines that decided it.

UNKNOWN is a first-class answer. Three separate conclusions in this campaign
were wrong because an absent measurement was read as a negative one -- 9.38 read
a counter that was not being written as zero, 9.43 read an ignored config key as
applied, 9.50 read a mean as a mechanism. So a question whose instrument is not
in the build, or whose lines never appeared, is reported as UNKNOWN and makes the
exit code non-zero. It is never reported as fine.

Exit status: 0 every question answered and nothing contradicted it;
1 at least one question is UNKNOWN or contradicted; 2 usage or unreadable log.

Formats are taken from the emitting source, not guessed:
  [madeira-env] ml1062 KEY=VALUE
  JIT pool: RX=..., RW=..., size=<n>MB
  [jit-pool] EXHAUSTED (image ...) / [pool-img-top] <MiB>  <module>
  [perf] ml1437 reset latency per frame: ...
  [perf] (ml1439 )?slow command buffer: gpu ... (the GPU held it the whole time) ...
  [http] #<n> <VERB> https://<host><path> -> L"<status>"
  [perf] ml1108 <n>s: presents=<n> (<fps> fps) ...
  [perf] ml1140 frames <n>: ... | <draws> draws/frame (max <n>) at <fps> fps
"""
import argparse
import json
import re
import sys

# ---------------------------------------------------------------- formats ---
ENV = re.compile(r"\[madeira-env\] ml1062 ([A-Za-z_0-9]+)=(\S+)")
POOL = re.compile(r"JIT pool: RX=0x[0-9a-f]+, RW=0x[0-9a-f]+, size=(\d+)MB")
EXHAUSTED = re.compile(r"\[jit-pool\] EXHAUSTED \(([^)]*)\)")
IMG_TOP = re.compile(r"\[pool-img-top\]\s+([\d.]+) MiB\s+(.+?)\s*$")
RESET_LAT = re.compile(
    r"ml1437 reset latency per frame: ([\d.]+) waits, submission age ([\d.]+) ms "
    r"max ([\d.]+) ms, blocked ([\d.]+) ms (\d+)% of age")
SLOW_CB = re.compile(
    r"(?:ml1439 )?slow command buffer: gpu ([\d.]+)ms "
    r"\((?:GPU held the whole time|the GPU held it the whole time)\), "
    r"([\d.]+)ms waited by the CPU, (?:(?P<lists>\d+) lists, (?P<cmds>\d+) commands|composition unknown)")
HTTP = re.compile(r"\[http\] #(\d+) (\S+) https://([^/\s]+)([^\s]*) ->\s*(?:L\")?\s*(\d{3})?")
# ml1439 puts the per-frame GPU split on every hitch line. Its presence proves the
# instrument is in the build, which is what separates "no buffer was slow" from
# "nothing was measuring" -- the two states that look identical otherwise.
GPU_SPLIT = re.compile(r"\| gpu in (\d+) cbs, longest ([\d.]+)ms")
# The FEX pool-slot mechanism (upstream 0005). Every field matters: slot_reuse
# is the whole point of the patch, and slot_new is what it failed to prevent.
POOL_RETAIN = re.compile(
    r"\[pool-retain\] enabled=1 adopted=(\d+)(?: arenas=(\d+))?(?: live=(\d+))?(?: budget=(\d+))?")
POOL_SLOT = re.compile(
    r"\[pool-slot\] hits=(\d+) templates=(\d+) slot_reuse=(\d+) slot_new=(\d+) "
    r"slot_fb=(\d+) arenas=(\d+) rips=(\d+) c1=(\d+) avg_sz=(\d+) "
    r"miss\(cap/off\)=(\d+)/(\d+) rej\(shape/reloc/crc\)=(\d+)/(\d+)/(\d+) "
    r"smc\(q/b/fb\)=(\d+)/(\d+)/(\d+) real_compiles=(\d+)")
# The JIT code region the slots and the 128 MB code buffers are carved from.
# MaxPoolArenas on the iOS host (LookupCache.h): AddPoolArena refuses past this, so
# the number of arenas divides into a generation count.
IOS_MAX_POOL_ARENAS = 64
REGION_C = re.compile(r"\[pool-low\] region C 0x[0-9a-f]+\+(\d+)MB")
ML1108 = re.compile(r"ml1108 ([\d.]+)s: presents=(\d+) \(([\d.]+) fps\)")
ML1140 = re.compile(r"ml1140 frames (\d+): p50 ([\d.]+)ms p99 ([\d.]+)ms worst ([\d.]+)ms"
                    r"(?:.*?\| ([\d.]+) draws/frame \(max (\d+)\)(?: at ([\d.]+) fps)?)?")


class Verdict:
    def __init__(self, name):
        self.name = name
        self.state = "UNKNOWN"
        self.detail = []
        self.evidence = 0

    def note(self, detail):
        """Add context WITHOUT touching the state.

        The 403/401 case below ended in a trailing note that called set("PASS"),
        which turned a FAIL into a PASS: the note was unconditional, so the
        worst-case log reported as healthy. Context must never move the verdict.
        """
        if detail:
            self.detail.append(detail)

    def set(self, state, detail=None, evidence=None):
        self.state = state
        if detail:
            self.detail.append(detail)
        if evidence is not None:
            self.evidence = evidence
        return self

    @property
    def ok(self):
        return self.state != "UNKNOWN" and self.state != "FAIL"

    def as_dict(self):
        return {"question": self.name, "state": self.state,
                "evidence_lines": self.evidence, "detail": self.detail}


def analyse(text):
    env, exhausted, img_top, reset, slow, http, rate, windows = {}, [], [], [], [], [], [], []
    splits = []
    pool_slot = []
    pool_retain = None
    region_mb = None
    pool_mb = None
    for line in text.splitlines():
        if "[madeira-env]" in line:
            m = ENV.search(line)
            if m:
                env[m.group(1)] = m.group(2)
        elif "JIT pool:" in line:
            m = POOL.search(line)
            if m:
                pool_mb = int(m.group(1))
        elif "EXHAUSTED" in line:
            m = EXHAUSTED.search(line)
            if m:
                exhausted.append(m.group(1))
        elif "[pool-img-top]" in line:
            m = IMG_TOP.search(line)
            if m:
                img_top.append((float(m.group(1)), m.group(2)))
        elif "ml1437 reset latency" in line:
            m = RESET_LAT.search(line)
            if m:
                reset.append({"waits": float(m.group(1)), "age": float(m.group(2)),
                              "max_age": float(m.group(3)), "blocked": float(m.group(4)),
                              "share": int(m.group(5))})
        elif "slow command buffer" in line:
            m = SLOW_CB.search(line)
            if m:
                slow.append({"gpu_ms": float(m.group(1)), "wait_ms": float(m.group(2)),
                             "lists": int(m.group("lists")) if m.group("lists") else None,
                             "cmds": int(m.group("cmds")) if m.group("cmds") else None})
        elif "[http]" in line:
            m = HTTP.search(line)
            if m:
                # The instrument strips the query string before printing, but a
                # log from another build may not have. Strip again on the way in
                # so a token cannot be echoed into a pasted log or a bug report.
                path = m.group(4).split("?", 1)[0]
                http.append({"n": int(m.group(1)), "verb": m.group(2), "host": m.group(3),
                             "path": path, "status": int(m.group(5)) if m.group(5) else None})
        elif "[pool-slot]" in line:
            m = POOL_SLOT.search(line)
            if m:
                g = [int(x) for x in m.groups()]
                pool_slot.append({
                    "hits": g[0], "templates": g[1], "reuse": g[2], "new": g[3],
                    "fb": g[4], "arenas": g[5], "rips": g[6], "c1": g[7],
                    "avg_sz": g[8], "cap_miss": g[9], "off_miss": g[10],
                    "rej_shape": g[11], "rej_reloc": g[12], "rej_crc": g[13],
                    "real_compiles": g[17]})
        elif "[pool-retain]" in line:
            m = POOL_RETAIN.search(line)
            if m:
                pool_retain = {"adopted": int(m.group(1))}
                if m.group(2) is not None:
                    pool_retain["arenas"] = int(m.group(2))
                # live= is the gauge the bound is actually about (9.73). arenas=
                # is a session sum that grows with every rollover, so it can
                # never demonstrate a ceiling.
                if m.group(3) is not None:
                    pool_retain["live"] = int(m.group(3))
                if m.group(4) is not None:
                    pool_retain["budget"] = int(m.group(4))
        elif "[pool-low] region C" in line:
            m = REGION_C.search(line)
            if m:
                region_mb = int(m.group(1))
        elif "gpu in " in line and "longest" in line:
            m = GPU_SPLIT.search(line)
            if m:
                splits.append({"cbs": int(m.group(1)), "longest_ms": float(m.group(2))})
        elif "ml1108 " in line:
            m = ML1108.search(line)
            if m:
                rate.append({"s": float(m.group(1)), "presents": int(m.group(2)),
                             "fps": float(m.group(3))})
        elif "ml1140 frames" in line:
            m = ML1140.search(line)
            if m:
                windows.append({"frames": int(m.group(1)), "p50": float(m.group(2)),
                                "p99": float(m.group(3)), "worst": float(m.group(4)),
                                "draws": float(m.group(5)) if m.group(5) else None,
                                "fps": float(m.group(7)) if m.group(7) else None})
    return {"env": env, "pool_mb": pool_mb, "exhausted": exhausted, "img_top": img_top,
            "reset": reset, "slow": slow, "http": http, "rate": rate, "windows": windows,
            "splits": splits, "pool_slot": pool_slot, "region_mb": region_mb,
            "pool_retain": pool_retain}


def judge(d):
    out = []

    # 1. Does the build boot? The pool gates this, and NOCOPY is the lever the
    #    next run tests, so its resolved value is reported even when nothing
    #    failed -- a run whose NOCOPY silently stayed 0 answers nothing about it.
    v = Verdict("image pool: the game can load its images at all")
    if d["pool_mb"] is None and not d["exhausted"]:
        v.set("UNKNOWN", "no 'JIT pool:' line, so the pool size is not in this log")
    elif d["exhausted"]:
        names = sorted(set(d["img_top"]), key=lambda t: -t[0])[:5]
        v.set("FAIL", f"{len(d['exhausted'])} EXHAUSTED refusals; the pool could not fit an image",
              len(d["exhausted"]))
        if names:
            v.set("FAIL", "largest consumers: " + ", ".join(f"{n} {m:.1f} MiB" for m, n in names))
    else:
        v.set("PASS", f"pool {d['pool_mb']}MB, no EXHAUSTED refusal", 1)
    out.append(v)

    v = Verdict("NOCOPY: did the run actually use the setting it was given?")
    val = d["env"].get("MADEIRA_X64_IMAGE_NOCOPY")
    if val is None:
        v.set("UNKNOWN", "no '[madeira-env] ml1062 MADEIRA_X64_IMAGE_NOCOPY=' line: the "
                         "resolved value is unknown, so this run cannot speak to NOCOPY")
    elif val.strip() in ("1", "true", "yes"):
        v.set("PASS", f"MADEIRA_X64_IMAGE_NOCOPY={val} (applied)", 1)
    else:
        v.set("FAIL", f"MADEIRA_X64_IMAGE_NOCOPY={val}: the config edit did not take, "
                      "so any memory result from this run is about the old setting", 1)
    out.append(v)

    # 2. The GPU stall. A mean cannot name it; the buffer can.
    v = Verdict("GPU stall: which submission held the GPU")
    if not d["slow"]:
        if d["splits"]:
            # The instrument ran and named nothing over 100ms, which is a real
            # answer: the GPU time is spread across buffers, not one hung
            # submission, so the fix is not in a single buffer's contents.
            worst = max(x["longest_ms"] for x in d["splits"])
            v.set("PASS", f"the split is present on {len(d['splits'])} hitch frames and no "
                          f"buffer reached 100ms (longest {worst:.1f}ms): the GPU time is "
                          f"spread, not one hung submission", len(d["splits"]))
        elif d["windows"]:
            v.set("UNKNOWN", "no 'slow command buffer' line, no per-frame split, and ml1140 "
                             "windows are present: either no buffer exceeded 100ms or the build "
                             "lacks the instrument -- this log cannot tell those apart",
                  len(d["windows"]))
        else:
            v.set("UNKNOWN", "neither slow-buffer lines, a GPU split, nor ml1140 windows are here")
    else:
        named = [s for s in d["slow"] if s["lists"] is not None]
        worst = max(d["slow"], key=lambda s: s["gpu_ms"])
        v.set("PASS", f"{len(d['slow'])} buffer(s) over 100ms, {len(named)} named; "
                      f"worst {worst['gpu_ms']:.1f}ms", len(d["slow"]))
        if worst["lists"] is not None:
            v.set("PASS", f"the worst carried {worst['lists']} lists / {worst['cmds']} commands "
                          f"and the CPU waited {worst['wait_ms']:.1f}ms on it")
        else:
            v.set("UNKNOWN", "the worst buffer's composition is unknown, so it cannot be traced yet")
            v.state = "UNKNOWN"
    out.append(v)

    # 3. Reset latency: drain-inline (tiny age) vs add-depth (frame-sized age).
    v = Verdict("Reset wait: is the list handed over long before it is waited on?")
    if not d["reset"]:
        v.set("UNKNOWN", "no 'ml1437 reset latency per frame' line (build lacks ml1437, "
                         "or replay-split is off -- the instrument is gated)")
    else:
        ages = [r["age"] for r in d["reset"] if r["waits"] > 0]
        shares = [r["share"] for r in d["reset"] if r["waits"] > 0]
        if not ages:
            v.set("PASS", f"{len(d['reset'])} windows, none with a Reset wait", len(d["reset"]))
        else:
            med = sorted(ages)[len(ages) // 2]
            mshare = sorted(shares)[len(shares) // 2]
            kind = ("drain-inline (the list is young when waited on)" if med < 2.0
                    else "add-depth (the list is already frame-old)" if med > 8.0
                    else "between the two")
            v.set("PASS", f"median submission age {med:.2f}ms, wait is {mshare}% of that age "
                          f"over {len(ages)} waiting windows -> {kind}", len(ages))
    out.append(v)

    # 4. Online. DNS proves intent, not completion, so only HTTP status counts.
    v = Verdict("online: did any service answer, and with what")
    if not d["http"]:
        v.set("UNKNOWN", "no '[http]' line at all: only DNS-level evidence exists in this log, "
                         "and DNS proves intent, not a completed exchange")
    else:
        codes = {}
        for h in d["http"]:
            codes[h["status"]] = codes.get(h["status"], 0) + 1
        gate = [h for h in d["http"] if h["status"] in (403, 426)]
        auth = [h for h in d["http"] if h["status"] == 401]
        good = [h for h in d["http"] if h["status"] and 200 <= h["status"] < 300]
        summary = ", ".join(f"{k or 'unparsed'}x{n}" for k, n in sorted(
            codes.items(), key=lambda t: (-t[1], str(t[0]))))
        v.set("PASS" if good else "FAIL", f"{len(d['http'])} responses: {summary}", len(d["http"]))
        if gate:
            hosts = sorted({h["host"] for h in gate})
            v.set("FAIL", f"403/426 from {', '.join(hosts)}: a title-update gate, not auth or network")
        if auth:
            v.set("FAIL", "401 present: the credential, not the title version, was refused")
        if good:
            v.note("at least one 2xx, so the HTTP path itself works")
        # Reaching an online SESSION still needs in-session evidence; say so
        # rather than letting a 200 here imply Horizon Life was reached.
        v.note("note: a 2xx proves the request completed, not that an online "
               "session was entered")
    out.append(v)

    # 5. Frame rate -- the thing the objective is about.
    v = Verdict("frame rate: how the session actually presented")
    if not d["rate"] and not d["windows"]:
        v.set("UNKNOWN", "no ml1108/ml1140 report lines")
    else:
        fps = [r["fps"] for r in d["rate"]] or [w["fps"] for w in d["windows"] if w["fps"]]
        if fps:
            med = sorted(fps)[len(fps) // 2]
            slow = sum(1 for f in fps if f < 45)
            v.set("PASS", f"{len(fps)} windows, median {med:.1f} fps, "
                          f"{slow} under 45 fps", len(fps))
        p50 = [w["p50"] for w in d["windows"]]
        if p50:
            v.note(f"ml1140 window p50 median {sorted(p50)[len(p50)//2]:.1f}ms, "
                   f"worst frame {max(w['worst'] for w in d['windows']):.1f}ms")
        withdraws = [w for w in d["windows"] if w["draws"]]
        if not withdraws and d["windows"]:
            v.note("windows carry no draw count (build lacks ml1440), so the "
                   "load-vs-fps band table cannot be built from this log")
    out.append(v)
    # 6. The JIT code pool. This is the largest measured cost in the run and the
    #    one nobody was reading: 88% of frame time is guest code, and this says
    #    whether that code is being *reused* or *reallocated*.
    v = Verdict("JIT code pool: are pool stubs reused, or reallocated")
    if not d["pool_slot"]:
        v.set("UNKNOWN", "no '[pool-slot]' line: the pool-slot counters are absent, so "
                         "nothing here can say whether stub code is being reused")
    else:
        s_ = max(d["pool_slot"], key=lambda x: x["hits"])   # cumulative; keep the last
        hits, reuse, new = s_["hits"], s_["reuse"], s_["new"]
        rips, c1 = s_["rips"], s_["c1"]
        reuse_pct = 100.0 * reuse / hits if hits else 0.0
        # Reuse needs the per-RIP slot set to be FULL, so it can only fire on a
        # stub's (slots+1)th use. c1 counts the hits that were a stub's *second*
        # use, so c1/hits bounds how much repeat traffic exists at all.
        second_pct = 100.0 * c1 / hits if hits else 0.0
        repeat = hits - rips
        requested_mb = (new + s_["fb"]) * s_["avg_sz"] / 1048576.0
        v.note(f"{hits} hits over {rips} distinct RIPs ({repeat} repeats, "
               f"{second_pct:.1f}% second-use), {s_['real_compiles']} real compiles")
        # 'rips' counts a stub again after every code-buffer rollover, because
        # GuestToHostMap::ClearCache drops PoolSlots. AddPoolArena refuses at
        # MaxPoolArenas (64 on iOS), so arenas/64 estimates the generation count
        # and rips/generations estimates the real stub population. Across 35 runs
        # that estimate lands at 544k-847k, which matches the reference platform's
        # "about half a million stubs" -- so this is the same workload, not a
        # bigger one, and the raw 'rips' number must not be read as the set size.
        if s_["arenas"] >= 2 * IOS_MAX_POOL_ARENAS:
            gens = s_["arenas"] / float(IOS_MAX_POOL_ARENAS)
            v.note(f"~{rips / gens:.0f} real stubs per code-buffer generation "
                   f"({gens:.1f} generations from {s_['arenas']} arenas / {IOS_MAX_POOL_ARENAS}); "
                   f"raw 'rips' re-counts each stub once per generation")
        # Doc 9.62: how much of the compile work is REDOING a translation the
        # process already made? That sizes the prize for retaining translations
        # across a rollover.
        #
        # This must use an INDEPENDENT estimate of the stubs, not the compile total.
        # An earlier version computed 1 - (total/generations)/total, which reduces
        # algebraically to 1 - 1/generations: it never looked at the stub count and
        # printed "89%" for any log with two or more generations, including one with
        # no churn at all. The stub population per generation (rips/generations,
        # doc 9.59) is the independent quantity, so the compiles beyond one per stub
        # per generation are the ones that can only be re-does.
        if s_["arenas"] >= 2 * IOS_MAX_POOL_ARENAS and s_["real_compiles"]:
            gens_ = s_["arenas"] / float(IOS_MAX_POOL_ARENAS)
            stubs_gen = rips / gens_
            excess = s_["real_compiles"] - stubs_gen
            share = max(0.0, 100.0 * excess / s_["real_compiles"])
            v.note(f"{s_['real_compiles']} real compiles against ~{stubs_gen:.0f} stubs per "
                   f"generation: {share:.0f}% are compiles beyond one per stub, i.e. re-does")
            if share >= 60.0:
                v.note("retaining translations across ChangeGuestToHostMapping is worth up "
                       "to that share of the compile work (9.61/9.62, not shipped)")
            elif share <= 1.0:
                v.note("no re-compile excess at this population: retaining translations "
                       "would recover nothing here")
        v.note(f"{new} new slots + {s_['fb']} fallbacks at ~{s_['avg_sz']} B = "
               f"~{requested_mb:.0f} MB of JIT code requested"
               + (f" against a {d['region_mb']} MB region" if d["region_mb"] else ""))
        # Bounded or unbounded? That decides whether this is "the game needs a lot
        # of code once" (fine) or a leak that scales with run time (not fine). The
        # fraction of hits that take FRESH memory is the tell: it must fall as the
        # stub set saturates. Measured in the world run it stays at 1.00.
        series = sorted(d["pool_slot"], key=lambda x: x["hits"])
        growth = None
        if len(series) >= 3:
            def frac(x):
                return (x["new"] + x["fb"]) / x["hits"] if x["hits"] else 0.0
            third = max(1, len(series) // 3)
            early = sum(frac(x) for x in series[:third]) / third
            late = sum(frac(x) for x in series[-third:]) / third
            growth = early - late
            v.note(f"fresh-memory fraction: {early:.2f} of hits early, {late:.2f} late "
                   f"({'saturating' if growth > 0.05 else 'NOT saturating'})")
        if hits < 65536:
            v.set("UNKNOWN", f"only {hits} pool hits: the counters print every 65536, "
                             "so this is too little traffic to judge", hits)
        elif reuse_pct >= 20.0:
            v.set("PASS", f"the mechanism is working: {reuse_pct:.0f}% of hits reused an "
                          f"existing slot", hits)
        elif growth is not None and growth <= 0.05:
            v.set("FAIL", f"the stub set never saturates: {reuse_pct:.1f}% reuse and the "
                          f"fresh-memory fraction does not fall, so JIT code grows with run "
                          f"time (~{requested_mb:.0f} MB requested), not with the stub set",
                  hits)
        elif repeat * 4 < hits:
            # Reuse cannot engage even in principle: with a 2-3 slot set it needs a
            # stub's 3rd/4th use, and almost every stub here is used once or twice.
            v.set("FAIL", f"reuse {reuse_pct:.1f}% and only {second_pct:.1f}% of hits are a "
                          f"2nd use: the set never fills, so the mechanism cannot engage "
                          f"at this stub population", hits)
        else:
            v.set("FAIL", f"reuse {reuse_pct:.1f}% despite {second_pct:.1f}% second-use hits: "
                          f"the set fills and is still not reused, which is a bug in the "
                          f"slot lookup, not the workload", hits)
    out.append(v)

    # --- did the retention A/B run at all, and did it engage? -----------------
    # Doc 9.61/9.62: 0002 hands pooled stubs to the next generation, gated on
    # FEX_POOL_RETAIN=1. This verdict deliberately does NOT claim a speedup -- a
    # single log cannot show one, because the baseline has to come from a second
    # run. What it can do is prove the experiment was actually exercised, which is
    # the failure mode this campaign hit repeatedly: a switch that never took
    # effect producing a confident read of "no change".
    # Emitted ONLY when the switch was on. The A/B is opt-in research, so an ordinary
    # run must still report every question answered and exit 0 -- an UNKNOWN here
    # would make every unmodified run fail the verdict, which is the opposite of
    # useful. (The trap this avoids is real: it was caught by the existing
    # "fully instrumented healthy run exits 0" check the moment the verdict was
    # unconditional.)
    if d["pool_retain"] is not None:
        v = Verdict("JIT retention A/B: did retaining pooled stubs actually run?")
        adopted = d["pool_retain"]["adopted"]
        v.note(f"the switch was on and {adopted} pooled stubs were adopted across "
               f"code-buffer rollovers")
        if d["pool_slot"]:
            s_ = max(d["pool_slot"], key=lambda x: x["hits"])
            series = sorted(d["pool_slot"], key=lambda x: x["hits"])
            if len(series) >= 3:
                def _frac(x):
                    return (x["new"] + x["fb"]) / x["hits"] if x["hits"] else 0.0
                third = max(1, len(series) // 3)
                early = sum(_frac(x) for x in series[:third]) / third
                late = sum(_frac(x) for x in series[-third:]) / third
                v.note(f"fresh-memory fraction {early:.2f} -> {late:.2f}; "
                       f"{s_['real_compiles']} real compiles over {s_['hits']} hits "
                       f"(compare these against the same run with FEX_POOL_RETAIN=0)")
        if adopted <= 0:
            v.set("FAIL", "the switch was on but NOTHING was adopted: the migration "
                          "never fired, so the run does not test the hypothesis even "
                          "though it looks like it does", adopted)
        elif d["pool_retain"].get("arenas") is not None and \
                "live" not in d["pool_retain"] and \
                d["pool_retain"]["arenas"] > d["pool_retain"].get("budget", 0):
            # A pre-9.73 log has no live= gauge, and arenas= there is a session SUM
            # that grows with every rollover, so it cannot show a ceiling either
            # way. Say that instead of failing a run that may be perfectly bound.
            v.set("UNKNOWN", f"{adopted} stubs were adopted, but this log predates the "
                             f"live= gauge: arenas={d['pool_retain']['arenas']} is a "
                             f"cumulative count, not the retained set, so the bound "
                             f"cannot be judged from it (9.73)", adopted)
        elif d["pool_retain"].get("live") is not None and \
                d["pool_retain"]["live"] > d["pool_retain"].get("budget", 0):
            v.set("FAIL", "the LIVE retained arena count EXCEEDED its budget, so the "
                          "bound is not being enforced; this is the unbounded shape "
                          "that starved the image loader (9.68)",
                  d["pool_retain"]["live"])
        elif d["exhausted"]:
            # 9.68, first arm: adopted>0 looked like a pass while the pool was full and
            # the game had stopped presenting. Retention is only demonstrated by a run
            # that could still load its images, so refuse to score it here.
            v.set("UNKNOWN", f"{adopted} stubs were adopted, but this run could not "
                             f"load its images ({len(d['exhausted'])} EXHAUSTED "
                             f"refusals), so it says nothing about the win -- compare "
                             f"only against a run with no refusals", adopted)
        else:
            v.set("PASS", f"the mechanism engaged: {adopted} stubs carried across a "
                          f"rollover. This proves the path ran, NOT that it is faster "
                          f"-- the win is the per-window compile count against a "
                          f"FEX_POOL_RETAIN=0 baseline", adopted)
        if d["pool_retain"].get("arenas") is not None:
            live = d["pool_retain"].get("live")
            v.note(f"bound: live={live} arenas(cumulative)={d['pool_retain']['arenas']} "
                   f"budget={d['pool_retain'].get('budget')} "
                   f"(FEX_POOL_RETAIN_ARENAS; the bound holds when LIVE <= budget)")
        out.append(v)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("log")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    try:
        text = open(a.log, errors="ignore").read()
    except OSError as e:
        print(f"cannot read {a.log}: {e}", file=sys.stderr)
        return 2
    vs = judge(analyse(text))
    if a.json:
        print(json.dumps({"log": a.log, "verdicts": [v.as_dict() for v in vs]}, indent=2))
    else:
        print(f"log: {a.log}\n")
        for v in vs:
            print(f"{v.state:8s} {v.name}")
            for line in v.detail:
                print(f"         {line}")
        unknown = [v for v in vs if v.state == "UNKNOWN"]
        bad = [v for v in vs if v.state == "FAIL"]
        print()
        if not unknown and not bad:
            print(f"all {len(vs)} questions answered")
        else:
            if bad:
                print(f"{len(bad)} contradicted: " + ", ".join(v.name for v in bad))
            if unknown:
                print(f"{len(unknown)} unanswerable from this log: "
                      + ", ".join(v.name for v in unknown))
    return 1 if any(v.state in ("UNKNOWN", "FAIL") for v in vs) else 0


if __name__ == "__main__":
    sys.exit(main())
