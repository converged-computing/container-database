#!/usr/bin/env python3
"""Deduplicate instance types into topology (capability) classes.

Reads cloud-topology/topology/graphs/instances.jsonl (one row per instance
type, both clouds) and groups types that are identical on every
matching-relevant dimension:

  arch, cores, threads_per_core, memory_mb,
  gpus (vendor, model, capability, count, memory_mib),
  efa, nic peak gbps

Two instance types in the same class receive identical verdict vectors for
every template, so the verdict matrix only needs one column per class.
Prices differ WITHIN a class — the price join happens per instance type at
frontier-collapse time, never at verdict time.

Output: topology/classes.jsonl, one row per class with the capability tuple
and its member instance types.

Usage:
  python3 experiments/matching/topology_classes.py \
      [--instances cloud-topology/topology/graphs/instances.jsonl] \
      [--out experiments/matching/data/classes.jsonl]
"""

import argparse
import json
import os
from collections import defaultdict


def class_key(row):
    gpus = tuple(sorted(
        (g["vendor"], g["model"], g["capability"] or "",
         g["count"], g["memory_mib"] or 0)
        for g in row["gpus"]))
    nics = tuple(sorted(
        (n["gbps"] or 0, n["efa"]) for n in row["nics"]))
    return (row["arch"], row["cores"] or 0, row["threads_per_core"] or 0,
            row["memory_mb"] or 0, gpus, nics)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--instances",
                    default="cloud-topology/topology/graphs/instances.jsonl")
    ap.add_argument("--out", default="experiments/matching/data/classes.jsonl")
    args = ap.parse_args()

    classes = defaultdict(list)
    rows = {}
    with open(args.instances) as f:
        for line in f:
            row = json.loads(line)
            k = class_key(row)
            classes[k].append(f"{row['cloud']}/{row['name']}")
            rows[k] = row

    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    out = []
    for i, (k, members) in enumerate(sorted(
            classes.items(), key=lambda kv: -len(kv[1]))):
        row = rows[k]
        out.append({
            "class_id": f"T{i:04d}",
            "arch": row["arch"], "cores": row["cores"],
            "threads_per_core": row["threads_per_core"],
            "vcpus": row["vcpus"], "memory_mb": row["memory_mb"],
            "gpus": row["gpus"], "nics": row["nics"], "efa": row["efa"],
            "clouds": sorted({m.split("/")[0] for m in members}),
            "n_instances": len(members), "members": sorted(members),
            "assumed": row["assumed"],
        })
    with open(args.out, "w") as f:
        for row in out:
            f.write(json.dumps(row) + "\n")

    n_inst = sum(r["n_instances"] for r in out)
    n_gpu = sum(1 for r in out if r["gpus"])
    both = sum(1 for r in out if len(r["clouds"]) == 2)
    print(f"{n_inst} instance types -> {len(out)} topology classes "
          f"({n_gpu} with GPUs, {both} spanning both clouds)")
    top = out[:10]
    for r in top:
        g = (f" gpu={r['gpus'][0]['model']}x{r['gpus'][0]['count']}"
             if r["gpus"] else "")
        print(f"  {r['class_id']} x{r['n_instances']:4d} {r['arch']} "
              f"cores={r['cores']} mem={r['memory_mb']}MB"
              f"{g} efa={r['efa']} clouds={','.join(r['clouds'])}")


if __name__ == "__main__":
    main()
