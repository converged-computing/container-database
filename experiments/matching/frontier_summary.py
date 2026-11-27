#!/usr/bin/env python3
"""Demand-weighted headline numbers from matchbox frontiers.

Replaces the aggregation half of the retired pre-matchbox pipeline
(topology_classes.py / verdicts.py / frontier.py): the matching and
pricing now happen in matchbox (`matchbox frontier`), and this script
only aggregates its output into the paper Section 5.3 headlines.

  python3 experiments/matching/frontier_summary.py \
      --frontiers experiments/matching/data/frontiers.jsonl \
      --templates experiments/matching/data/templates.jsonl \
      --out results/matching-frontier-summary.json

Weights are repository counts (n_repos): "half of demand" means half of
repositories, not half of distinct shapes.
"""
import argparse
import json


def wmedian(pairs):
    """Weighted median of (weight, value) pairs."""
    pairs = sorted((p for p in pairs if p[1] is not None), key=lambda p: p[1])
    tot = sum(w for w, _ in pairs)
    acc = 0
    for w, v in pairs:
        acc += w
        if acc >= tot / 2:
            return round(float(v), 4)
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--frontiers",
                    default="experiments/matching/data/frontiers.jsonl")
    ap.add_argument("--templates",
                    default="experiments/matching/data/templates.jsonl")
    ap.add_argument("--out", default="results/matching-frontier-summary.json")
    args = ap.parse_args()

    meta = {}
    with open(args.templates) as f:
        for line in f:
            t = json.loads(line)
            sig = t.get("sig") or {}
            meta[t["template_id"]] = {
                "w": t.get("n_repos") or 1,
                # a request "asks for GPUs" when its tree does, even if it
                # never names a vendor — grouping by signature alone would
                # bury most GPU demand in the cpu-only bucket
                "gpu": "gpu[" in (t.get("node_shape") or "")
                       or bool(sig.get("gpu_vendor") or sig.get("gpu_floor")),
                "pinned": bool(sig.get("gpu_model_pinned")),
            }

    levels_acc, levels_w = {}, 0
    min_cost, native_hr, min_waste = [], [], []
    degraded_w = 0.0
    group_cost = {"cpu_only": [], "gpu": [], "gpu_model_pinned": []}
    pinned_w = pinned_no_native_w = 0
    pinned_premium = []
    n = 0
    with open(args.frontiers) as f:
        for line in f:
            r = json.loads(line)
            m = meta[r["template_id"]]
            w = m["w"]
            n += 1
            levels_w += w
            for pt in r["curve"]:
                levels_acc[pt["level"]] = (
                    levels_acc.get(pt["level"], 0) + w * pt["fleet"])
            picks = r.get("picks") or {}
            mc, mn, mw = (picks.get("min_cost"), picks.get("max_native"),
                          picks.get("min_waste"))
            if mc:
                cpp = mc["usd_hr"] / mc["perf"]
                min_cost.append((w, cpp))
                if mc["perf"] < 1:
                    degraded_w += w
                if m["pinned"]:
                    group_cost["gpu_model_pinned"].append((w, cpp))
                    pinned_w += w
                    if mn:
                        # a native pick runs at perf 1, so usd_hr is $/perf
                        pinned_premium.append((w, mn["usd_hr"] / cpp))
                    else:
                        pinned_no_native_w += w
                elif m["gpu"]:
                    group_cost["gpu"].append((w, cpp))
                else:
                    group_cost["cpu_only"].append((w, cpp))
                if mn:
                    native_hr.append((w, mn["usd_hr"]))
            if mw:
                min_waste.append((w, mw["waste"]))

    priced_w = sum(w for w, _ in min_cost)
    summary = {
        "templates": n,
        "multipliers_note": "mechanism-derived estimates until [E2]",
        "demand_weighted": {
            "fleet_fraction_at_level": {
                str(l): round(v / levels_w, 4)
                for l, v in sorted(levels_acc.items(), reverse=True)},
            "median_usd_per_perf_min_cost": wmedian(min_cost),
            "median_usd_per_perf_by_group": {
                g: wmedian(p) for g, p in group_cost.items()},
            "median_usd_hr_max_native": wmedian(native_hr),
            "median_waste_min_waste": wmedian(min_waste),
            "share_riding_degraded_edge_under_min_cost":
                round(degraded_w / priced_w, 4) if priced_w else None,
            "pinned_no_native_share":
                round(pinned_no_native_w / pinned_w, 4) if pinned_w else None,
            "pinned_native_premium_median": wmedian(pinned_premium),
        },
    }
    with open(args.out, "w") as f:
        json.dump(summary, f, indent=1)
    print(json.dumps(summary["demand_weighted"], indent=1))
    print(f"wrote {args.out}")


if __name__ == "__main__":
    main()
