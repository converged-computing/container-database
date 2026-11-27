#!/usr/bin/env python3
"""Aggregate matchbox relax output into the cost-of-specificity waterfall.

Reads data/relax.jsonl (one row per template: fleet/native/dollar stats
for the base request, for each single dropped constraint, and for all
dropped together). Writes results/matching-relax-summary.json and prints
the repo-weighted story: what each constraint costs, measured by what
you get back when you drop it.

Usage:
  python3 experiments/matching/waterfall.py \
      [--relax experiments/matching/data/relax.jsonl] \
      [--out results/matching-relax-summary.json]
"""

import argparse
import json

N_INSTANCES = 1847

DIMS = ["gpu_model", "gpu_vendor", "fabric", "arch", "all"]


def wmedian(pairs):
    """Weighted median of (value, weight) pairs."""
    pairs = sorted(p for p in pairs if p[1] > 0)
    total = sum(w for _, w in pairs)
    if not total:
        return None
    run = 0.0
    for v, w in pairs:
        run += w
        if run >= total / 2:
            return v
    return pairs[-1][0]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--relax", default="experiments/matching/data/relax.jsonl")
    ap.add_argument("--out", default="results/matching-relax-summary.json")
    args = ap.parse_args()

    rows = [json.loads(l) for l in open(args.relax)]
    total_repos = sum(r["n_repos"] for r in rows)
    summary = {"templates": len(rows), "total_repos": total_repos, "dims": {}}

    for dim in DIMS:
        aff = [r for r in rows if dim in r["scenarios"]]
        repos = sum(r["n_repos"] for r in aff)
        save_pct, fleet_gain, native_gain = [], [], []
        cured = 0          # had no native option, now has one
        had_no_native = 0  # repo mass with no native option at base
        for r in aff:
            w = r["n_repos"]
            b, s = r["scenarios"]["base"], r["scenarios"][dim]
            if b["usd_per_perf"] > 0 and s["usd_per_perf"] > 0:
                save_pct.append(
                    (100 * (1 - s["usd_per_perf"] / b["usd_per_perf"]), w))
            fleet_gain.append(
                (100 * (s["matched"] - b["matched"]) / N_INSTANCES, w))
            native_gain.append(
                (100 * (s["native"] - b["native"]) / N_INSTANCES, w))
            if b["native"] == 0:
                had_no_native += w
                if s["native"] > 0:
                    cured += w
        summary["dims"][dim] = {
            "templates": len(aff),
            "repo_mass_pct": round(100 * repos / total_repos, 1),
            "median_cost_saved_pct": round(wmedian(save_pct) or 0, 1),
            "median_fleet_gain_pct": round(wmedian(fleet_gain) or 0, 1),
            "median_native_gain_pct": round(wmedian(native_gain) or 0, 1),
            "no_native_at_base_repos": had_no_native,
            "cured_no_native_repos": cured,
            "cured_pct_of_no_native":
                round(100 * cured / had_no_native, 1) if had_no_native else 0,
        }

    with open(args.out, "w") as f:
        json.dump(summary, f, indent=1)

    print(f"{len(rows)} templates, {total_repos:,} repos\n")
    print(f"{'dropped':<11} {'tmpls':>6} {'repo%':>6} {'save$%':>7} "
          f"{'fleet+pp':>9} {'native+pp':>10} {'cures no-native':>16}")
    for dim in DIMS:
        d = summary["dims"][dim]
        print(f"{dim:<11} {d['templates']:>6} {d['repo_mass_pct']:>5.1f}% "
              f"{d['median_cost_saved_pct']:>6.1f}% "
              f"{d['median_fleet_gain_pct']:>8.1f} "
              f"{d['median_native_gain_pct']:>9.1f} "
              f"{d['cured_pct_of_no_native']:>15.1f}%")
    print(f"\nwrote {args.out}")


if __name__ == "__main__":
    main()
