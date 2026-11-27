#!/usr/bin/env python3
"""M2: the graded verdict matrix — template x topology class, per paper §4.4.

Every cell is a verdict VECTOR (one ladder per dimension), never a boolean:

  isa     0 native            2 fail (arch pin mismatch)
          (1 reserved for emulation — container-side rung, joined in M4)
  gpu     0 native (pinned model's capability present, count met)
          1 upgraded (capability floor exceeded by a different model)
          3 fail (no/too few GPUs, vendor mismatch, capability below floor)
          (2 reserved for PTX JIT — container-side rung, joined in M4)
  cores   0 fits physical cores   1 oversubscribed (fits SMT threads only)
          2 fail
  memory  0 fits   2 fail
  fabric  0 EFA or single-node    1 TCP fallback (multi-node without EFA)
          2 fail (fabric explicitly required, none present)

Waste (fraction of the instance's cores/memory left idle by the request's
minimal footprint) is recorded per cell for min-waste policies.

A '*' count in a template is an UNCONSTRAINED dimension (the script never
pinned it; the harvester refused to invent it): its fit floor is 1 and the
dimension is elastic — it can scale to fill the instance, so its waste
contribution is 0.

Inputs:  experiments/matching/data/templates.jsonl, classes.jsonl
Outputs: experiments/matching/data/verdicts.npz
         (int8 ladders + float16 waste, [n_templates x n_classes],
          plus template/class id vectors) and a printed summary.
"""

import argparse
import json
import re

import numpy as np

TOKEN = re.compile(r"(\w+)\[([0-9*]+)([A-Za-z]*)\]")


def parse_canon(s):
    """Parse a canonical form back into (type, count|None, unit, children)."""
    pos = 0

    def node():
        nonlocal pos
        m = TOKEN.match(s, pos)
        if not m:
            raise ValueError(f"bad canonical form at {pos}: {s!r}")
        pos = m.end()
        count = None if m.group(2) == "*" else int(m.group(2))
        kids = []
        if pos < len(s) and s[pos] == "(":
            pos += 1
            kids.append(node())
            while pos < len(s) and s[pos] == ",":
                pos += 1
                kids.append(node())
            pos += 1  # ')'
        return (m.group(1), count, m.group(3), kids)

    out = [node()]
    while pos < len(s) and s[pos] == ",":
        pos += 1
        out.append(node())
    return out


def per_node_floor(shape):
    """Minimal per-node footprint: {type: (floor, elastic)} summed over the
    per-node subtree. '*' counts as 1 and marks the type elastic."""
    totals = {}

    def walk(nodes, mult, elastic):
        for t, count, unit, kids in nodes:
            c = 1 if count is None else count
            e = elastic or count is None
            if t in ("core", "gpu", "memory"):
                mib = c * mult if t == "memory" else c * mult
                f, el = totals.get(t, (0, False))
                totals[t] = (f + mib, el or e)
            walk(kids, mult * c, e)

    walk(parse_canon(shape) if shape else [], 1, False)
    return totals


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--templates",
                    default="experiments/matching/data/templates.jsonl")
    ap.add_argument("--classes",
                    default="experiments/matching/data/classes.jsonl")
    ap.add_argument("--out", default="experiments/matching/data/verdicts.npz")
    args = ap.parse_args()

    # ---- supply side: one vector entry per topology class
    classes = [json.loads(l) for l in open(args.classes)]
    C = len(classes)
    c_arch = np.array([{"amd64": 0, "arm64": 1}.get(c["arch"], 2)
                       for c in classes], np.int8)
    c_cores = np.array([c["cores"] or 0 for c in classes], np.int32)
    tpc = np.array([c["threads_per_core"] or 1 for c in classes], np.int32)
    c_threads = np.maximum(c_cores * tpc,
                           np.array([c["vcpus"] or 0 for c in classes]))
    c_mem = np.array([c["memory_mb"] or 0 for c in classes], np.int64)
    c_gpun = np.array([sum(g["count"] for g in c["gpus"]) for c in classes],
                      np.int32)
    c_efa = np.array([c["efa"] for c in classes], bool)

    def cap_float(c):  # max NVIDIA sm as float; AMD tracked as negative code
        best = 0.0
        for g in c["gpus"]:
            if g["vendor"] == "nvidia" and g["capability"]:
                best = max(best, float(g["capability"]))
        return best

    c_cap = np.array([cap_float(c) for c in classes], np.float32)
    c_vendor = np.array(
        [1 if any(g["vendor"] == "nvidia" for g in c["gpus"]) else
         (2 if any(g["vendor"] == "amd" for g in c["gpus"]) else 0)
         for c in classes], np.int8)
    c_caps_named = [sorted({g["capability"] for g in c["gpus"]
                            if g["capability"]}) for c in classes]

    # ---- demand side
    templates = [json.loads(l) for l in open(args.templates)]
    T = len(templates)
    isa = np.zeros((T, C), np.int8)
    gpu = np.zeros((T, C), np.int8)
    cores = np.zeros((T, C), np.int8)
    mem = np.zeros((T, C), np.int8)
    fabric = np.zeros((T, C), np.int8)
    waste_cores = np.zeros((T, C), np.float16)
    waste_mem = np.zeros((T, C), np.float16)
    repo_w = np.array([t["n_repos"] for t in templates], np.float64)

    for i, t in enumerate(templates):
        floor = per_node_floor(t["node_shape"])
        f_cores, el_cores = floor.get("core", (0, True))
        f_gpus, _ = floor.get("gpu", (0, True))
        f_mem, el_mem = floor.get("memory", (0, True))
        sig = t["sig"]

        # ISA
        if sig["arch"] == "arm64":
            isa[i] = np.where(c_arch == 1, 0, 2)

        # GPU ladder
        if f_gpus > 0:
            want_vendor = {"nvidia": 1, "amd": 2}.get(sig["gpu_vendor"], 0)
            ok_count = c_gpun >= f_gpus
            v = np.full(C, 3, np.int8)
            if sig["gpu_floor"] and (sig["gpu_vendor"] in (None, "nvidia")):
                fl = float(sig["gpu_floor"])
                met = ok_count & (c_vendor == 1) & (c_cap >= fl)
                native = np.array([sig["gpu_floor"] in caps
                                   for caps in c_caps_named])
                v[met] = 1          # upgraded: floor exceeded
                v[met & native] = 0  # the pinned capability itself is present
            elif sig["gpu_floor"]:  # AMD gfx pin: exact arch or fail
                native = np.array([sig["gpu_floor"] in caps
                                   for caps in c_caps_named])
                v[ok_count & (c_vendor == 2) & native] = 0
            else:  # count-only request (vendor optional)
                any_v = ok_count & (c_vendor > 0)
                if want_vendor:
                    any_v &= c_vendor == want_vendor
                v[any_v] = 0
            gpu[i] = v
        else:
            gpu[i] = np.where(c_gpun > 0, 0, 0)  # no GPU asked: always ok

        # cores: physical fit / SMT oversubscription / fail
        cv = np.full(C, 2, np.int8)
        cv[f_cores <= c_threads] = 1
        cv[f_cores <= c_cores] = 0
        cores[i] = cv
        with np.errstate(divide="ignore", invalid="ignore"):
            w = np.where(c_cores > 0, 1.0 - f_cores / c_cores, 0.0)
        waste_cores[i] = 0.0 if el_cores else np.clip(w, 0, 1)

        # memory (template MiB vs class MB — treated 1:1, both ~binary)
        mem[i] = np.where(f_mem <= c_mem, 0, 2)
        with np.errstate(divide="ignore", invalid="ignore"):
            w = np.where(c_mem > 0, 1.0 - f_mem / c_mem, 0.0)
        waste_mem[i] = 0.0 if el_mem else np.clip(w, 0, 1)

        # fabric
        if sig["fabric"] == "required":
            fabric[i] = np.where(c_efa, 0, 2)
        elif t["multinode"]:
            fabric[i] = np.where(c_efa, 0, 1)

    np.savez_compressed(
        args.out, isa=isa, gpu=gpu, cores=cores, mem=mem, fabric=fabric,
        waste_cores=waste_cores, waste_mem=waste_mem,
        template_ids=np.array([t["template_id"] for t in templates]),
        class_ids=np.array([c["class_id"] for c in classes]),
        repo_weight=repo_w,
        n_instances=np.array([c["n_instances"] for c in classes]))

    # ---- summary: demand-weighted ladder occupancy
    hard_fail = (isa >= 2) | (gpu >= 3) | (cores >= 2) | (mem >= 2) | \
                (fabric >= 2)
    all_native = (isa == 0) & (gpu == 0) & (cores == 0) & (mem == 0) & \
                 (fabric == 0)
    degraded = ~hard_fail & ~all_native
    inst_w = np.array([c["n_instances"] for c in classes], np.float64)
    fleet = inst_w / inst_w.sum()
    tw = repo_w / repo_w.sum()

    native_share = (all_native * fleet).sum(1)   # fleet fraction per template
    feasible_share = ((~hard_fail) * fleet).sum(1)
    print(f"matrix: {T} templates x {C} classes")
    print(f"demand-weighted mean fleet fraction: "
          f"all-native {np.dot(tw, native_share):.3f}, "
          f"any-rung-above-fail {np.dot(tw, feasible_share):.3f}")
    print(f"templates with NO all-native class: "
          f"{(native_share == 0).sum()} "
          f"({tw[native_share == 0].sum():.1%} of repo mass)")
    print(f"templates with NO feasible class at all: "
          f"{(feasible_share == 0).sum()} "
          f"({tw[feasible_share == 0].sum():.1%} of repo mass)")
    # verdict-equivalent class compression
    stacked = np.stack([isa, gpu, cores, mem, fabric])
    cols = {stacked[:, :, j].tobytes() for j in range(C)}
    print(f"verdict-equivalent classes: {len(cols)} of {C}")


if __name__ == "__main__":
    main()
