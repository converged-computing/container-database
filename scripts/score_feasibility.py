#!/usr/bin/env python3
"""Score container feasibility across a cloud-topology instance catalog.

Joins binary-level manifests (manifests/) against machine-type records from
https://github.com/converged-computing/cloud-topology and reports, per image,
how many instance types it can land on.

Usage:
  python3 scripts/score_feasibility.py --topology /path/to/cloud-topology \
      [--manifests manifests] [--out /tmp/feasibility.json]

Needs vector per image: arch set, accelerator (cuda/rocm/none), sm/gfx targets,
fabric_efa. Capability vector per machine type: arch, GPU model -> compute
capability, EFA support.

Feasibility bounds per accelerated image:
  strict:     SASS compatibility — some target (maj,min) with maj == device maj
              and min <= device min
  optimistic: PTX JIT — some target numerically <= device. For images covered
              by claim verification (--verified), the PTX bound uses the
              MEASURED embedded PTX targets (empty = no JIT rescue possible);
              for unverified images it assumes PTX is present (bounded unknown).
Images with a GPU runtime but no recoverable targets match any device of the
right vendor under both bounds (presence-only).

Verdict-model notes (post claim-verification):
  - noarch artifacts (scripts, bytecode) run on any ISA
  - i386 binaries run on amd64 hosts (compat mode)
  - EFA linkage is SOFT: multi-node jobs fall back to TCP, a degraded rung,
    never a hard fail (counted separately, not filtered)
  - where verification measured per-binary SASS/PTX/gfx target lists, those
    replace the manifest's claimed lists (claims are summaries: high
    precision, low recall)
"""

import argparse
import collections
import glob
import json
import os
import re
import sys

SM_PAT = re.compile(r"\b(?:sm|compute)_?(\d{2,3})a?\b")
GFX_PAT = re.compile(r"\bgfx(\d{3,4}[a-z]?)\b")

# GPU model substrings (lowercase) -> SASS compute capability (major, minor).
NVIDIA_SM = [
    ("gb300", (10, 3)), ("b300", (10, 3)), ("gb200", (10, 0)), ("b200", (10, 0)),
    ("rtx pro", (12, 0)), ("rtx-pro", (12, 0)),
    ("h200", (9, 0)), ("h100", (9, 0)),
    ("l40s", (8, 9)), ("l4", (8, 9)),
    ("a10g", (8, 6)), ("a100", (8, 0)),
    ("t4g", (7, 5)), ("t4", (7, 5)),
    ("v100", (7, 0)), ("p100", (6, 0)), ("p4", (6, 1)),
    ("m60", (5, 2)), ("k80", (3, 7)),
]
# AMD GPUs present in clouds, by gfx architecture.
AMD_GFX = {"radeon pro v520": "gfx1011"}


def gpu_capability(acc):
    """(vendor, sm (maj,min) | gfx str | None) for one accelerator record."""
    name = " ".join(
        str(acc.get(k, "")) for k in ("manufacturer", "name", "type")
    ).lower()
    if "nvidia" in name:
        for frag, sm in NVIDIA_SM:
            if frag in name:
                return "nvidia", sm
        return "nvidia", None
    for frag, gfx in AMD_GFX.items():
        if frag in name:
            return "amd", gfx
    if "amd" in name or "radeon" in name:
        return "amd", None
    return "other", None  # TPU, Trainium, Inferentia, Gaudi...


def load_machine_types(topology):
    """[{name, cloud, arch, gpus: [(vendor, cap)], efa}] from both clouds."""
    out = []
    for cloud, sub in (("aws", "aws"), ("gcp", "google")):
        for path in sorted(glob.glob(
                os.path.join(topology, sub, "data", "machine-types", "*.json"))):
            d = json.load(open(path))
            arch = (d.get("architecture") or "").lower()
            arch = {"x86_64": "amd64", "arm64": "arm64", "aarch64": "arm64"}.get(
                arch, arch or "amd64")
            gpus = [gpu_capability(a) for a in d.get("accelerators") or []]
            efa = bool((d.get("network") or {}).get("efa_supported"))
            out.append({"name": d["name"], "cloud": cloud, "arch": arch,
                        "gpus": gpus, "efa": efa})
    return out


def parse_sm(n):
    """'90' -> (9,0), '100' -> (10,0), '120' -> (12,0)."""
    s = str(int(n))
    return int(s[:-1]), int(s[-1])


def load_measured(paths):
    """ref -> {sass, ptx, gfx} unioned over the image's verified binaries.

    From claim-verification output (verify_claims.py). Claimed target lists
    are summaries; these are the measured ground truth where we have it.
    """
    out = {}
    for path in paths:
        for line in open(path):
            rec = json.loads(line)
            m = out.setdefault(rec["ref"],
                               {"sass": set(), "ptx": set(), "gfx": set()})
            for art in rec.get("artifacts") or []:
                checks = art.get("checks") or {}
                ct = checks.get("code_targets") or {}
                m["sass"].update(parse_sm(n) for n in ct.get("actual_sass") or [])
                m["ptx"].update(parse_sm(n) for n in ct.get("actual_ptx") or [])
                gt = checks.get("gfx_targets") or {}
                m["gfx"].update(gt.get("actual") or [])
    return out


def image_needs(path, measured=None):
    """Needs vector for one manifest.json."""
    text = open(path).read()
    doc = json.loads(text)
    entry = doc.get("entry") or {}
    arts = entry.get("artifacts") or []
    archs, accels, efa = set(), set(), False
    for a in arts:
        if a.get("arch"):
            archs.add(a["arch"])
        cap = a.get("capability") or {}
        if cap.get("accelerator") and cap["accelerator"] != "none":
            accels.add(cap["accelerator"])
        if cap.get("fabric_efa"):
            efa = True
    sms = {parse_sm(m) for m in SM_PAT.findall(text)}
    gfx = set(GFX_PAT.findall(text))
    ptx = None  # None = unmeasured: PTX assumed present (bounded unknown)
    if measured:
        if measured["sass"]:
            sms = set(measured["sass"])
        if measured["gfx"]:
            gfx = set(measured["gfx"])
        if measured["sass"] or measured["ptx"]:
            ptx = set(measured["ptx"])  # may be empty: no JIT rescue
    # free-text arch values: noarch runs anywhere; i386 runs on amd64 hosts;
    # map prose mentioning a known ISA; otherwise leave as-is (feasible
    # nowhere, surfaced in results)
    norm = set()
    for a in archs:
        la = a.lower()
        if la in ("amd64", "arm64"):
            norm.add(la)
        elif ("noarch" in la or "bytecode" in la or "script" in la
              or la in ("any", "all")):
            norm.add("any")
        elif "amd64" in la or "x86-64" in la or "x86_64" in la:
            norm.add("amd64")
        elif "arm64" in la or "aarch64" in la:
            norm.add("arm64")
        elif "i386" in la or "i686" in la or "80386" in la:
            norm.add("amd64")  # 32-bit x86 runs on amd64 in compat mode
        else:
            norm.add(la)
    return {"archs": norm or {"amd64"}, "accels": accels,
            "sms": sms, "gfx": gfx, "efa": efa, "ptx": ptx,
            "measured": measured is not None}


def sass_ok(target, device):
    return target[0] == device[0] and target[1] <= device[1]


def ptx_ok(target, device):
    return target <= device


def feasible(needs, mt, bound):
    # EFA is deliberately NOT a hard filter: a multi-node job without EFA
    # falls back to TCP, a degraded rung, never infeasibility.
    if "any" not in needs["archs"] and not needs["archs"] & {mt["arch"]}:
        return False
    if not needs["accels"]:
        return True
    # an image shipping several GPU stacks (variants) runs if ANY is satisfied
    for accel in needs["accels"]:
        vendor = {"cuda": "nvidia", "rocm": "amd"}[accel]
        devs = [cap for v, cap in mt["gpus"] if v == vendor]
        if not devs:
            continue
        if vendor == "nvidia":
            if not needs["sms"]:
                return True  # presence-only
            if any(cap and sass_ok(t, cap)
                   for t in needs["sms"] for cap in devs):
                return True
            if bound == "ptx":
                # measured: only embedded PTX can JIT; unmeasured: assume
                jit = needs["sms"] if needs["ptx"] is None else needs["ptx"]
                if any(cap and ptx_ok(t, cap) for t in jit for cap in devs):
                    return True
        else:  # rocm: gfx ISA must match exactly
            if not needs["gfx"] or any(cap in needs["gfx"] for cap in devs if cap):
                return True
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--topology", required=True)
    ap.add_argument("--manifests", default="manifests")
    ap.add_argument("--verified", nargs="*",
                    default=sorted(glob.glob("results/verify-*-devcontainer.jsonl")),
                    help="claim-verification JSONL files with measured targets")
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    measured = load_measured(args.verified)
    mts = load_machine_types(args.topology)
    if not mts:
        sys.exit("no machine types found under " + args.topology)
    n_types = len(mts)
    cap_sigs = {json.dumps([m["arch"], sorted(map(str, m["gpus"])), m["efa"]])
                for m in mts}

    results = []
    need_sigs = set()
    image_needs_cache = {}
    n_measured = 0
    for path in sorted(glob.glob(
            os.path.join(args.manifests, "**", "manifest.json"), recursive=True)):
        rel0 = os.path.relpath(os.path.dirname(path), args.manifests)
        # manifest dir layout registry/repo/.../tag <-> ref registry/repo:tag
        ref = "/".join(rel0.split(os.sep)[:-1]) + ":" + rel0.split(os.sep)[-1]
        m = measured.get(ref)
        n_measured += m is not None
        needs = image_needs(path, m)
        need_sigs.add(json.dumps(
            [sorted(needs["archs"]), sorted(needs["accels"]),
             sorted(map(str, needs["sms"])), sorted(needs["gfx"]), needs["efa"]]))
        strict = sum(feasible(needs, mm, "strict") for mm in mts)
        opt = (strict if not needs["accels"] else
               sum(feasible(needs, mm, "ptx") for mm in mts))
        image_needs_cache[rel0] = needs
        results.append({
            "image": rel0,
            "accel": sorted(needs["accels"]),
            "sms": sorted(f"{a}.{b}" for a, b in needs["sms"]),
            "gfx": sorted(needs["gfx"]),
            "efa": needs["efa"],
            "measured": needs["measured"],
            "feasible_strict": strict,
            "feasible_ptx": opt,
            "fraction_strict": round(strict / n_types, 4),
        })

    n_nvidia = sum(any(v == "nvidia" for v, _ in m["gpus"]) for m in mts)
    n_amd = sum(any(v == "amd" for v, _ in m["gpus"]) for m in mts)
    print(f"machine types: {n_types} "
          f"({sum(m['cloud'] == 'aws' for m in mts)} aws, "
          f"{sum(m['cloud'] == 'gcp' for m in mts)} gcp; "
          f"{n_nvidia} with NVIDIA, {n_amd} with AMD GPUs); "
          f"capability classes: {len(cap_sigs)}")
    print(f"images: {len(results)}; needs classes: {len(need_sigs)}; "
          f"with measured code targets: {n_measured}")

    # GPU cohorts measured against GPU-bearing types (the honest denominator)
    gpu_mts = [m for m in mts if m["gpus"]]
    for r in results:
        if r["accel"]:
            nd = image_needs_cache[r["image"]]
            r["feasible_of_gpu_types"] = sum(
                feasible(nd, m, "strict") for m in gpu_mts)

    def bucket(r):
        if not r["accel"]:
            return "cpu-only"
        return "+".join(r["accel"])

    by = collections.defaultdict(list)
    for r in results:
        by[bucket(r)].append(r)
    print(f"\n{'cohort':<12} {'n':>6} {'median feas%':>12} "
          f"{'med % of GPU types':>19} {'zero-feasible':>14} {'ptx rescues':>12}")
    for k in sorted(by, key=lambda k: -len(by[k])):
        rs = by[k]
        fr = sorted(r["fraction_strict"] for r in rs)
        zero = sum(r["feasible_strict"] == 0 for r in rs)
        rescued = sum(r["feasible_strict"] == 0 and r["feasible_ptx"] > 0
                      for r in rs)
        gf = sorted(r.get("feasible_of_gpu_types", 0) for r in rs)
        gpu_med = (f"{100 * gf[len(gf) // 2] / len(gpu_mts):>18.1f}%"
                   if k != "cpu-only" and gpu_mts else f"{'—':>19}")
        print(f"{k:<12} {len(rs):>6} {100 * fr[len(fr) // 2]:>11.1f}% "
              f"{gpu_med} {zero:>14} {rescued:>12}")

    if args.out:
        with open(args.out, "w") as f:
            json.dump({"machine_types": n_types, "results": results}, f, indent=1)
        print(f"\nwrote {args.out}")


if __name__ == "__main__":
    main()
