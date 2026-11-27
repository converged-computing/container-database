#!/usr/bin/env python3
"""Aggregate verify_claims.py output into per-claim accuracy numbers.

Usage:
  python3 experiments/summarize_claims.py results/verify-cpu-*.jsonl \
      [--out results/verify-cpu-summary.json] [--show-refuted]

Prints, per claim type (exists/arch/interpreter/needed/rpath), how many
checks were ok / incomplete / swapped / refuted / unverifiable, plus the
image-level view: an image is "clean" when no claim on any of its artifacts
is refuted.
"""

import argparse
import collections
import json


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("results", nargs="+")
    ap.add_argument("--out", default="")
    ap.add_argument("--show-refuted", action="store_true")
    args = ap.parse_args()

    rows = []
    for path in args.results:
        for line in open(path, errors="replace"):
            if line.strip().strip("\x00�"):
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError:
                    pass

    per_claim = collections.defaultdict(collections.Counter)
    refuted = []
    clean = dirty = 0
    excluded = collections.Counter()
    for r in rows:
        if not r.get("pulled"):
            excluded["pull-failed"] += 1
            continue
        if r.get("create_error"):
            excluded["create-failed"] += 1
            continue
        if not r.get("artifacts"):
            excluded["no-artifacts"] += 1
            continue
        bad = False
        for a in r["artifacts"]:
            for name, c in a["checks"].items():
                per_claim[name][c["verdict"]] += 1
                if c["verdict"] in ("refuted", "not-elf", "is-directory"):
                    bad = c["verdict"] == "refuted" or bad
                    refuted.append((r["ref"], a["binary"], name, c))
        clean += not bad
        dirty += bad

    # verdict meaning: ok = claim exactly true; soft = claim true in
    # substance (summarized deps, rpath slot swap, lib reachable indirectly);
    # label = the claim mislabels a real file (ELF arch on a script, a
    # directory as a binary); refuted = the claim is false
    SOFT = ("incomplete", "swapped", "indirect")
    LABEL = ("not-elf", "is-directory")
    n_img = clean + dirty
    print(f"images verified: {n_img}"
          + (f" (excluded: {dict(excluded)})" if excluded else ""))
    print(f"clean (no refuted claim): {clean} "
          f"({100 * clean / n_img:.1f}%); with a refuted claim: {dirty}\n")
    print(f"{'claim':<12} {'checks':>7} {'ok':>6} {'soft':>6} {'label':>6} "
          f"{'refuted':>8} {'unverif.':>8} {'true%':>7}")
    for name in ("exists", "arch", "interpreter", "needed",
                 "gpu_libs", "mpi_libs", "code_targets", "gfx_targets",
                 "rpath"):
        c = per_claim.get(name, collections.Counter())
        total = sum(c.values())
        if not total:
            continue
        soft = sum(c[v] for v in SOFT)
        label = sum(c[v] for v in LABEL)
        print(f"{name:<12} {total:>7} {c['ok']:>6} {soft:>6} {label:>6} "
              f"{c['refuted']:>8} {c['unverifiable']:>8} "
              f"{100 * (c['ok'] + soft) / total:>6.1f}%")
    detail = collections.Counter()
    for name, c in per_claim.items():
        for v, n in c.items():
            if v not in ("ok",):
                detail[f"{name}:{v}"] += n
    if detail:
        print("\nnon-ok verdicts: "
              + ", ".join(f"{k}={n}" for k, n in detail.most_common()))

    if args.show_refuted and refuted:
        print(f"\nrefuted claims ({len(refuted)}):")
        for ref, binary, name, c in refuted:
            detail = c.get("detail") or (
                f"claimed={c.get('claimed')} actual={str(c.get('actual'))[:80]}"
                + (f" missing={c['missing']}" if c.get("missing") else ""))
            print(f"  {ref}\n    {binary[:90]}\n    {name}: {detail}")

    if args.out:
        with open(args.out, "w") as f:
            json.dump({
                "images": n_img, "clean": clean, "excluded": dict(excluded),
                "per_claim": {k: dict(v) for k, v in per_claim.items()},
                "refuted": [{"ref": r, "binary": b, "claim": n, **c}
                            for r, b, n, c in refuted]}, f, indent=1)
        print(f"\nwrote {args.out}")


if __name__ == "__main__":
    main()
