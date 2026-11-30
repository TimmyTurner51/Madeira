#!/usr/bin/env python3
"""Install a .wcp component into Madeira's guest container WITHOUT the UI.

    tools/local/wcp-install-offline.py <component.wcp> [--enable|--disable]
    tools/local/wcp-install-offline.py --list

Why this exists: activating a freshly built package used to mean launching
LiveContainer, tapping through Madeira's component UI, and importing by hand.
That needs the device awake and running, which (a) makes the device hot, and
(b) is impossible while the device is being left alone to cool. Importing is
pure file motion, so it can be done over AFC with the app closed.

A .wcp is `tar` + `zstd` holding profile.json and a files/ tree. On device a
component lives at

    <guest>/Components/<id>/files/...      and    <guest>/Components/<id>/profile.json

where <id> is EXACTLY the id recorded in state.json (e.g.
"Madeira-D3D12-v3-pe-wine"). Presence and precedence come from
<guest>/Components/state.json.

*** The two traps this script exists to avoid ***

1. `kind` in state.json is the component TYPE STEM, not something derivable from
   the id. The directory ends "-pe-wine" but the field must say "wine". Writing
   the directory suffix into `kind` produces a component the app lists but does
   not resolve. Measured mapping on device 2026-11-29:

       profile type      state kind
       Wine              wine
       Wine-Builtin      builtin
       FEXCore           fex
       UnixHalf          native

2. An older component of the same family left `enabled: true` WINS regardless of
   being newer or older. This is the recorded "v1 takes precedence over v3" trap:
   building v4 is pointless until every sibling D3D12 PE component is disabled.
   --enable therefore disables same-family, same-kind siblings.

Refuses to touch state.json while LiveContainer runs, because the app rewrites it.
"""
import asyncio
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time

from pymobiledevice3.lockdown import create_using_usbmux
from pymobiledevice3.services.house_arrest import HouseArrestService

UDID = os.environ.get("IOSDEV_UDID", "00008150-001564AE3407801C")
BUNDLE = os.environ.get("LC_BUNDLE", "com.kdt.livecontainer.4CDWTGR84Z")
GUEST = os.environ.get(
    "GUEST_ROOT",
    "Documents/Data/Application/EDAFB512-48D7-4839-98DA-E66816D6174E/Documents")
COMP = f"{GUEST}/Components"

# profile type -> (id suffix, state.json kind). Both are conventions the app
# already wrote for every installed component, verified against state.json:
#
#   type           payload dir suffix   state kind   example
#   Wine           -pe-wine             wine         Madeira-D3D12-v3-pe-wine
#   Wine-Builtin   -builtin-builtin     builtin      FH6-iOS-1.9-builtin-builtin
#   FEXCore        -fex-fex             fex          ml1401-guardpage-fex-fex
#   UnixHalf       -native-native       native       ml336-irmix-native-native
#
# The directory/id suffix is NOT the same string as `kind`, and `kind` is NOT
# derivable from the id. Anything else is refused rather than guessed.
TYPE_SUFFIX = {
    "Wine": ("pe-wine", "wine"),
    "Wine-Builtin": ("builtin-builtin", "builtin"),
    "FEXCore": ("fex-fex", "fex"),
    "UnixHalf": ("native-native", "native"),
}


def normalize_layout(state):
    """Force every layout entry into the ONE shape the app's decoder accepts.

    A .wcp profile.json names its mapping with `target`; state.json names the
    same thing with `dest`. Copying `target` through (which the first version of
    this script did) produces a file that looks correct, parses as JSON, and is
    REFUSED by the app with a bare "The data couldn't be read because it is
    missing." Measured 2026-11-29: one such entry in a 31-component file made the
    app back the file up as state.corrupt.json and re-derive components from the
    directories, so enabled/disabled choices were silently lost and the wrong
    D3D12 build ran for a whole session.

    Returns the number of entries repaired so the caller can report it.
    """
    fixed = 0
    for c in state.get("components", []):
        new = []
        for e in c.get("layout") or []:
            dest = e.get("dest", e.get("target"))
            src = e.get("source")
            if dest is None or src is None:
                raise SystemExit(f"layout entry in {c.get('id')} lacks source/dest: {e}")
            if set(e) != {"source", "dest"}:
                fixed += 1
            new.append({"source": src, "dest": dest})
        if c.get("layout") is not None:
            c["layout"] = new
    return fixed


def check_state(state):
    """Mirror the app's required schema so a bad file is never pushed."""
    required = {"detail", "enabled", "environment", "fileCount", "id",
                "installedAt", "kind", "layout", "name", "notes",
                "sourceFile", "type", "versionCode", "versionName"}
    for c in state.get("components", []):
        missing = required - set(c)
        if missing:
            raise SystemExit(f"component {c.get('id')} missing {sorted(missing)}")
        for e in c.get("layout") or []:
            if set(e) != {"source", "dest"}:
                raise SystemExit(f"component {c.get('id')} layout entry keys "
                                 f"{sorted(e)} != ['dest', 'source']")


async def read_json(svc, path):
    blob = await svc.get_file_contents(path)
    if hasattr(blob, "__aiter__"):
        blob = b"".join([c async for c in blob])
    return json.loads(blob)


async def push(svc, local, remote):
    data = open(local, "rb").read()
    await svc.push(local, remote)
    got = int((await svc.stat(remote)).get("st_size") or 0)
    if got != len(data):
        raise SystemExit(f"short write {remote}: {got} != {len(data)}")
    # ml1452: verify CONTENT, not just length. A size check cannot tell this
    # build from another of the same size, which is exactly the false positive
    # that made a `SizeOfImage` test look like proof of a live module override
    # for weeks (docs 9.72). AFC has no remote hash, so the only real proof is
    # to read the bytes back and compare -- ~5 MB against a 1.3 s install.
    blob = await svc.get_file_contents(remote)
    if hasattr(blob, "__aiter__"):
        blob = b"".join([c async for c in blob])
    if hashlib.sha256(blob).hexdigest() != hashlib.sha256(data).hexdigest():
        raise SystemExit(f"content mismatch after write: {remote} "
                         f"(device sha256 {hashlib.sha256(blob).hexdigest()[:16]}, "
                         f"local {hashlib.sha256(data).hexdigest()[:16]})")
    return got


def unpack(wcp):
    work = tempfile.mkdtemp(prefix="wcp-")
    zst = os.path.join(work, "p.tar.zst")
    with open(wcp, "rb") as f, open(zst, "wb") as o:
        o.write(f.read())
    r = subprocess.run(["tar", "--use-compress-program=unzstd", "-xf", zst],
                       cwd=work, capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit(f"unpack failed: {r.stderr.strip()[:400]}")
    prof = os.path.join(work, "profile.json")
    if not os.path.exists(prof):
        raise SystemExit("package has no profile.json")
    profile = json.load(open(prof))
    payload = []
    for root, _dirs, files in os.walk(os.path.join(work, "files")):
        for fn in files:
            full = os.path.join(root, fn)
            payload.append((full, os.path.relpath(full, work).replace(os.sep, "/")))
    return work, profile, payload


# A layout destination is "${token}/relative/path". Two tokens can name the SAME
# directory in a session: ${sysarm64ec} is system32 in an ARM64EC session and sysx64 in
# an aarch64 one (see WineProcessBridge.m). Measured on device 2026-11-29: ml1448 wrote
# "${system32}/xtajit64.dll" and ml1441 wrote "${sysarm64ec}/xtajit64.dll", so a plain
# string comparison saw no clash and left BOTH enabled -- two different FEX translators
# enabled at once. For collision purposes the two tokens are therefore one key. That
# can over-disable in an aarch64 session, where they are different files, but two FEX
# builds can never both be the live translator, so over-disabling is the safe error.
_ALIASED_TOKENS = ("system32", "sysarm64ec")


def dest_key(dest):
    """Canonical form of a layout destination, for collision detection only."""
    if not dest:
        return None
    head, sep, tail = dest.partition("/")
    if head.startswith("${") and head.endswith("}"):
        name = head[2:-1]
        if name in _ALIASED_TOKENS:
            head = "${system32|sysarm64ec}"
    return head + sep + tail


def builtin_dest(source, base_name):
    """Mirror the app's `builtin` layout derivation (WCPComponents.swift).

    A PE override is only found because it is staged at
    `Components/<id>/pe/<arch>-windows/<dll>` and that `pe/` folder is put *in
    front of* the app bundle on WINEDLLPATH. The app derives this itself from the
    package's own paths rather than trusting a profile `target`; writing the
    profile's `${system32}/...` through verbatim (what this script used to do)
    produces a component the app lists and enables but never puts on the search
    path.

    Measured on device 2026-11-29: a comctl32 override recorded as
    `${system32}/comctl32.dll` was never resolved -- 0 pool copies, and 56 failed
    `NtCreateFile` probes for comctl32.dll -- while every working builtin records
    `pe/arm64ec-windows/<dll>`. The game then could not load comctl32 at all,
    every one of its 44-62 consumers retried from scratch, and the retries ate
    the 768 MB JIT pool (§13.7).
    """
    parts = {p.lower() for p in source.split("/")}
    for face in ("arm64ec-windows", "aarch64-windows", "i386-windows"):
        if face in parts:
            return f"pe/{face}/{base_name}"
    return None


def layout_for(ptype, profile):
    """state.json `layout` entries, with `dest` derived the way the app does it."""
    out = []
    for e in profile.get("files", []):
        src = e.get("source") or ""
        base = os.path.basename(src) or os.path.basename(e.get("target") or "")
        dest = e.get("target")
        if ptype == "Wine-Builtin":
            dest = builtin_dest(src, base) or dest
        out.append({"source": src, "dest": dest})
    return out


def resolve_precedence(state, cid, kind, suffix, want):
    """Disable every enabled component that would shadow `cid`. Returns their ids.

    Two independent rules, both needed:

    1. Same family, stripped of version: an older build of the SAME component cannot
       shadow the new one.

    2. Overlapping DESTINATIONS. Rule 1 keys on names, so it never fires between
       independently named builds -- and every FEX component writes the same
       lib/wine/aarch64-windows/libarm64ecfex.dll. Measured on device 2026-11-29:
       ml1441, ml1442 and ml1448 were all enabled=True at once because each had a
       different name, and the run then executed whichever the app resolved first.
       Only one file can exist at a path, so two enabled components writing the same
       path cannot both be live and the state is a lie either way.

       This is the honest invariant: components sharing a destination file are
       mutually exclusive, whatever they are called. Components that write DIFFERENT
       files (wininet's httpsum vs the D3D12 PE set) still coexist, which is why this
       is not simply "one component per kind".

    Pure function of the state dict, so a check can exercise it with no device.
    """
    disabled = []
    comp = next(c for c in state["components"] if c.get("id") == cid)

    base = re.sub(r"-[a-z]+$", "", cid)       # strip "-wine"/"-native"
    base = re.sub(r"-[a-z]+$", "", base)      # strip "-pe"
    base = re.sub(r"-[a-z]+$", "", base)      # strip "-builtin"/"dxil"
    base = re.sub(r"-v[0-9]+$", "", base)     # strip "-v4"
    for c in state["components"]:
        if c.get("id") == cid or c.get("kind") != kind or not c.get("enabled"):
            continue
        oid = c.get("id", "")
        other = oid[:-len(suffix) - 1] if oid.endswith("-" + suffix) else oid
        other = re.sub(r"-v[0-9]+$", "", other)
        if other == base:
            c["enabled"] = False
            disabled.append(f"{c['id']} (same family, would shadow)")

    if want:
        mine = {dest_key(e.get("dest")) for e in comp.get("layout", [])} - {None}
        for c in state["components"]:
            if c.get("id") == cid or not c.get("enabled"):
                continue
            theirs = {dest_key(e.get("dest")) for e in c.get("layout", [])} - {None}
            clash = mine & theirs
            if clash:
                c["enabled"] = False
                disabled.append(f"{c['id']} (writes the same file: "
                                f"{', '.join(sorted(clash))})")

    return disabled


async def main():
    args = [a for a in sys.argv[1:]]
    if not args or args[0] in ("-h", "--help"):
        raise SystemExit(__doc__)

    lockdown = await create_using_usbmux(serial=UDID)
    try:
        svc = await HouseArrestService.create(lockdown, BUNDLE)

        if args[0] == "--list":
            state = await read_json(svc, f"{COMP}/state.json")
            fam = None
            for c in state.get("components", []):
                mark = "*" if c.get("enabled") else " "
                print(f"{mark} {c.get('id'):<42} {c.get('type') or '?':<13}"
                      f" {c.get('kind') or '?':<8} {c.get('versionName') or ''}")
            return

        wcp = args[0]
        want = True
        for a in args[1:]:
            if a == "--enable":
                want = True
            elif a == "--disable":
                want = False
            else:
                raise SystemExit(f"unknown option {a}")

        work, profile, payload = unpack(wcp)
        ptype = profile.get("type")
        if ptype not in TYPE_SUFFIX:
            raise SystemExit(f"unsupported profile type {ptype!r}; "
                             f"known: {sorted(TYPE_SUFFIX)}")
        name = profile.get("versionName") or os.path.basename(wcp)
        suffix, kind = TYPE_SUFFIX[ptype]
        cid = f"{name}-{suffix}"
        # The directory id is what the app wrote for earlier versions of the same
        # package, so prefer an existing entry whose versionName matches.
        state = await read_json(svc, f"{COMP}/state.json")
        for c in state.get("components", []):
            if c.get("versionName") == name and c.get("kind") == kind:
                cid = c["id"]
                break

        print(f"package : {ptype} {name} kind={kind}")
        print(f"install : {COMP}/{cid}")
        dest = f"{COMP}/{cid}"
        await svc.makedirs(dest)
        for full, rel in payload:
            # The app MOVES a builtin from its packaged path to the loader's
            # override folder (`pe/<arch>-windows/<dll>`) during install, because
            # that folder is what WINEDLLPATH is pointed at
            # (WCPComponents.swift, `if kind == .builtin`). Re-stage it the same
            # way here, or the component lists as enabled while the loader never
            # sees the file.
            staged = rel
            if ptype == "Wine-Builtin":
                staged = builtin_dest(rel, os.path.basename(rel)) or rel
            target = f"{dest}/{staged}"
            await svc.makedirs(os.path.dirname(target))
            n = await push(svc, full, target)
            print(f"  put {staged} ({os.path.getsize(full)} bytes)")
        await push(svc, os.path.join(work, "profile.json"), f"{dest}/profile.json")

        # Record / update the entry.
        comp = next((c for c in state["components"] if c.get("id") == cid), None)
        if comp is None:
            comp = {
                "detail": profile.get("description", ""),
                "enabled": want,
                "environment": {},
                "fileCount": len(payload),
                "id": cid,
                "installedAt": time.time(),
                "kind": kind,
                "name": name,
                "notes": ["Installed offline by wcp-install-offline.py (app closed)."],
                "sourceFile": os.path.basename(wcp),
                "type": ptype,
                "versionCode": profile.get("versionCode", 1),
                "versionName": name,
                "layout": layout_for(ptype, profile),
            }
            state["components"].append(comp)
        else:
            comp["detail"] = profile.get("description", comp.get("detail", ""))
            comp["fileCount"] = len(payload)
            comp["enabled"] = want
            comp["layout"] = layout_for(ptype, profile)

        for gone in resolve_precedence(state, cid, kind, suffix, want):
            print(f"  disabled {gone}")

        repaired = normalize_layout(state)
        if repaired:
            print(f"state.json: repaired {repaired} layout entr(ies) to use 'dest'")
        check_state(state)
        out = json.dumps(state, indent=1, sort_keys=True).encode()
        tmp = tempfile.mkdtemp() + "/state.json"
        open(tmp, "wb").write(out)
        await push(svc, tmp, f"{COMP}/state.json")
        print(f"state.json: {len(state['components'])} components, "
              f"{cid} enabled={want}")
    finally:
        await lockdown.close()


if __name__ == "__main__":
    asyncio.run(main())
