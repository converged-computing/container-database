#!/usr/bin/env python3
"""M2: collapse the graded verdict matrix to priced performance frontiers.

Per paper §4.4: each cell's ladder verdicts map to throughput multipliers
(mechanism-derived ESTIMATES until [E2] measures them — one table, below);
a template's match result is a curve (fleet fraction available at each
minimum performance level, priced), and a dispatch policy is a point chosen
on that curve. The matrix stays policy-independent; policies are O(1) looks.

Demand-side ladders in verdicts.npz:
  gpu    0 native  1 upgraded            3 fail   (2 reserved: PTX JIT, M4)
  cores  0 fits    1 SMT-oversubscribed  2 fail
  mem    0 fits                          2 fail
  fabric 0 EFA/1-node  1 TCP fallback    2 fail
  isa    0 native                        2 fail   (1 reserved: emulation, M4)

Inputs:  experiments/matching/data/{verdicts.npz,templates.jsonl,classes.jsonl}
         cloud-topology/topology/prices/*.json (on-demand + spot snapshots)
Outputs: experiments/matching/data/frontiers.jsonl (per-template curve +
         policy points), results/matching-m2-summary.json, printed headline.
"""

import argparse
import glob
import json

import numpy as np

# mechanism-derived throughput multipliers (estimates until [E2]):
MULT = {
    "gpu":    {0: 1.0, 1: 1.0, 3: 0.0},   # upgraded hardware >= requested
    "cores":  {0: 1.0, 1: 0.6, 2: 0.0},   # SMT thread serving a core request
    "mem":    {0: 1.0, 2: 0.0},
    "fabric": {0: 1.0, 1: 0.5, 2: 0.0},   # TCP vs EFA for multi-node
    "isa":    {0: 1.0, 2: 0.0},
}
LEVELS = [1.0, 0.9, 0.75, 0.5, 0.25, 0.01]  # frontier sample points


def mult_matrix(d, dim):
    v = d[dim]
    out = np.zeros(v.shape, np.float32)
    for rung, m in MULT[dim].items():
        out[v == rung] = m
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="experiments/matching/data")
    ap.add_argument("--prices", default="cloud-topology/topology/prices")
    ap.add_argument("--out",
                    default="experiments/matching/data/frontiers.jsonl")
    ap.add_argument("--summary", default="results/matching-m2-summary.json")
    args = ap.parse_args()

    d = np.load(f"{args.data}/verdicts.npz")
    templates = [json.loads(l) for l in open(f"{args.data}/templates.jsonl")]
    classes = [json.loads(l) for l in open(f"{args.data}/classes.jsonl")]

    # price per instance: on-demand and best spot
    od, spot = {}, {}
    for p in glob.glob(f"{args.prices}/*.json"):
        snap = json.load(open(p))
        cloud = "aws" if "aws" in snap.get("source", p) or "aws" in p else "gcp"
        for name, price in snap["on_demand"].items():
            od[f"{cloud}/{name}"] = price
        for name, by_az in snap["spot"].items():
            vals = [v for v in by_az.values() if v]
            if vals:
                spot[f"{cloud}/{name}"] = min(vals)

    # per class: cheapest priced member (od, spot), fleet weight
    c_od = np.full(len(classes), np.inf)
    c_spot = np.full(len(classes), np.inf)
    c_od_name = [None] * len(classes)
    inst_w = np.zeros(len(classes))
    for j, c in enumerate(classes):
        inst_w[j] = c["n_instances"]
        for m in c["members"]:
            if m in od and od[m] < c_od[j]:
                c_od[j], c_od_name[j] = od[m], m
            if m in spot and spot[m] < c_spot[j]:
                c_spot[j] = spot[m]
    priced = np.isfinite(c_od)

    # performance per cell = product of dimension multipliers
    perf = np.ones(d["gpu"].shape, np.float32)
    for dim in MULT:
        perf *= mult_matrix(d, dim)

    # strictly native: verdict 0 on EVERY ladder (an upgraded GPU still
    # multiplies to 1.0 but is not native — the distinction is the point)
    native = ((d["gpu"] == 0) & (d["cores"] == 0) & (d["mem"] == 0) &
              (d["fabric"] == 0) & (d["isa"] == 0))

    waste = np.maximum(d["waste_cores"].astype(np.float32),
                       d["waste_mem"].astype(np.float32))
    fleet = inst_w / inst_w.sum()
    repo_w = d["repo_weight"]
    tw = repo_w / repo_w.sum()

    T = len(templates)
    stats = {"min_cost": [], "max_native": [], "min_waste": []}
    curves = np.zeros((T, len(LEVELS)))
    degraded_pick = 0.0
    out = open(args.out, "w")
    for i, t in enumerate(templates):
        p = perf[i]
        feas = p > 0
        row = {"template_id": t["template_id"], "n_repos": t["n_repos"]}

        # the curve: fleet fraction at each minimum performance level,
        # with the cheapest $/perf available at that level
        curve = []
        for li, lev in enumerate(LEVELS):
            ok = p >= lev
            curves[i, li] = fleet[ok].sum()
            sel = ok & priced
            if sel.any():
                cpp = c_od[sel] / p[sel]
                k = int(np.argmin(cpp))
                jj = np.flatnonzero(sel)[k]
                curve.append({"level": lev, "fleet": round(float(curves[i, li]), 4),
                              "usd_per_perf": round(float(cpp[k]), 4),
                              "class": classes[jj]["class_id"],
                              "instance": c_od_name[jj]})
            else:
                curve.append({"level": lev,
                              "fleet": round(float(curves[i, li]), 4)})
        row["curve"] = curve

        sel = feas & priced
        if sel.any():
            idx = np.flatnonzero(sel)
            cpp = c_od[idx] / p[idx]
            j = idx[int(np.argmin(cpp))]
            row["min_cost"] = {"class": classes[j]["class_id"],
                               "instance": c_od_name[j],
                               "usd_hr": float(c_od[j]),
                               "perf": float(p[j]),
                               "spot_usd_hr": (float(c_spot[j])
                                               if np.isfinite(c_spot[j])
                                               else None)}
            stats["min_cost"].append((tw[i], c_od[j] / p[j]))
            if p[j] < 1.0:
                degraded_pick += tw[i]

            nat = native[i] & priced
            if nat.any():
                idxn = np.flatnonzero(nat)
                jn = idxn[int(np.argmin(c_od[idxn]))]
                row["max_native"] = {"class": classes[jn]["class_id"],
                                     "instance": c_od_name[jn],
                                     "usd_hr": float(c_od[jn])}
                stats["max_native"].append((tw[i], c_od[jn]))

            jw = idx[int(np.argmin(waste[i][idx] + c_od[idx] * 1e-6))]
            row["min_waste"] = {"class": classes[jw]["class_id"],
                                "instance": c_od_name[jw],
                                "usd_hr": float(c_od[jw]),
                                "waste": float(waste[i][jw])}
            stats["min_waste"].append((tw[i], waste[i][jw]))
        out.write(json.dumps(row) + "\n")
    out.close()

    def wmedian(pairs):
        if not pairs:
            return None
        arr = sorted(pairs, key=lambda x: x[1])
        tot = sum(w for w, _ in arr)
        acc = 0
        for w, v in arr:
            acc += w
            if acc >= tot / 2:
                return round(float(v), 4)

    summary = {
        "templates": T, "classes": len(classes),
        "priced_classes": int(priced.sum()),
        "multipliers_note": "mechanism-derived estimates until [E2]",
        "demand_weighted": {
            "fleet_fraction_at_level":
                {str(l): round(float(np.dot(tw, curves[:, i])), 4)
                 for i, l in enumerate(LEVELS)},
            "median_usd_per_perf_min_cost": wmedian(stats["min_cost"]),
            "median_usd_hr_max_native": wmedian(stats["max_native"]),
            "median_waste_min_waste": wmedian(stats["min_waste"]),
            "share_riding_degraded_edge_under_min_cost":
                round(float(degraded_pick), 4),
            "native_premium_median":
                None,
        },
    }
    # native premium: for templates with both picks, $/perf(max_native) vs min_cost
    both = []
    with open(args.out) as f:
        for line in f:
            r = json.loads(line)
            if "min_cost" in r and "max_native" in r:
                mcost = r["min_cost"]["usd_hr"] / r["min_cost"]["perf"]
                both.append((r["n_repos"],
                             r["max_native"]["usd_hr"] / mcost))
    summary["demand_weighted"]["native_premium_median"] = wmedian(both)

    with open(args.summary, "w") as f:
        json.dump(summary, f, indent=1)
    print(json.dumps(summary["demand_weighted"], indent=1))
    print(f"wrote {args.out} and {args.summary}")


if __name__ == "__main__":
    main()
