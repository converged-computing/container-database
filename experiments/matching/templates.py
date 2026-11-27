#!/usr/bin/env python3
"""M1: canonicalize every job shape into a template (AHU form + signature).

Reads jobscript-harvester/experiments/shapes/data/shapes.csv.gz (one row per
script and manager, with the RFC 14 jobspec tree) and writes one row per
TEMPLATE: the exact canonical tree with assumed counts masked to '*', plus
the constraint signature the cloud can act on.

Two keys per row:
  template_key  exact canonical tree + full signature      (the census, M1)
  match_key     per-node subtree + signature + multinode   (the matrix unit:
                node count does not change a single instance's verdict, only
                fabric pressure, so the matrix needs one column per distinct
                per-node shape)

Constraint tokens are categorized (gpu / cpuarch / vendor / fabric / site);
only categories the supply side can express enter the signature — the rest
are counted (M1 reports how much of demand is site-locked).

Usage:
  python3 experiments/matching/templates.py \
      [--shapes jobscript-harvester/experiments/shapes/data/shapes.csv.gz] \
      [--out experiments/matching/data/templates.jsonl]
"""

import argparse
import csv
import gzip
import json
import os
import re
import sys
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from caps import gpu_capability, gpu_floor  # noqa: E402

# assumed-column token -> resource type whose count it invented
ASSUMED_TYPE = {"cores": "core", "tasks": "slot", "groups": "node",
                "gpus": "gpu", "memory": "memory"}

CPUARCH = re.compile(
    r"haswell|broadwell|skylake|icelake|sapphire|cascade|cooper|emerald|"
    r"granite|knl|knight|genoa|milan|rome|naples|bergamo|turin|zen\d?|epyc|"
    r"xeon|e5-|e7-|gold_?\d|platinum|silver_?\d|opteron|ivybridge|sandybridge|"
    r"nehalem|westmere|skl|csl|icl|spr|neoverse|graviton|a64fx", re.I)
FABRIC = re.compile(r"\bib\b|infiniband|opa|omni.?path|efa|roce|\bhdr\b|"
                    r"\bedr\b|\bndr\b|fdr", re.I)
VENDOR = re.compile(r"^(intel|amd|arm|aarch64|x86_64|x86|anyarch)$", re.I)
ARM = re.compile(r"arm|aarch64|neoverse|graviton|a64fx", re.I)


def constraint_categories(constraint):
    """Counter over {gpu, cpuarch, vendor, fabric, site} for one field."""
    cats = Counter()
    for token in re.split(r"[,&|]", constraint):
        token = token.strip()
        if not token:
            continue
        vendor, cap = gpu_capability(token)
        if vendor or "gpu" in token.lower():
            cats["gpu"] += 1
        elif CPUARCH.search(token):
            cats["cpuarch"] += 1
        elif VENDOR.match(token):
            cats["vendor"] += 1
        elif FABRIC.search(token):
            cats["fabric"] += 1
        else:
            cats["site"] += 1
    return cats


def canon(node, masked):
    """AHU canonical form; counts of assumed resource types print as '*'."""
    t = node["type"]
    count = "*" if t in masked else str(node.get("count", 1))
    unit = node.get("unit", "")
    label = f"{t}[{count}{unit}]"
    kids = sorted(canon(c, masked) for c in node.get("with", []))
    return label + (f"({','.join(kids)})" if kids else "")


def split_tree(resources, masked):
    """(n_nodes, per-node canonical form) — the matching unit.

    A top-level node vertex gives n_nodes and its subtree; anything else
    (slot at top: packable anywhere) is n_nodes=None with the whole tree.
    """
    if len(resources) == 1 and resources[0]["type"] == "node":
        node = resources[0]
        n = "*" if "node" in masked else node.get("count", 1)
        inner = sorted(canon(c, masked) for c in node.get("with", []))
        return n, ",".join(inner)
    return None, ",".join(sorted(canon(r, masked) for r in resources))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--shapes",
        default="jobscript-harvester/experiments/shapes/data/shapes.csv.gz")
    ap.add_argument("--out",
                    default="experiments/matching/data/templates.jsonl")
    args = ap.parse_args()
    csv.field_size_limit(1 << 24)

    templates = {}
    n_rows = 0
    with gzip.open(args.shapes, "rt") as f:
        for row in csv.DictReader(f):
            n_rows += 1
            try:
                spec = json.loads(row["jobspec"])
            except json.JSONDecodeError:
                continue
            masked = {ASSUMED_TYPE[t] for t in row["assumed"].split()
                      if t in ASSUMED_TYPE}
            tree = ",".join(sorted(canon(r, masked)
                                   for r in spec.get("resources", [])))
            n_nodes, node_shape = split_tree(spec.get("resources", []), masked)

            vendor, floor, named = gpu_floor(row["gpu_types"],
                                             row["constraint"])
            cats = constraint_categories(row["constraint"])
            arch = "arm64" if ARM.search(row["constraint"] or "") else None
            sig = {
                "gpu_vendor": vendor, "gpu_floor": floor,
                "gpu_model_pinned": bool(named),
                "arch": arch,
                "fabric": "required" if cats["fabric"] else None,
                "exclusive": row["exclusive"] == "1",
            }
            sig_key = json.dumps(sig, sort_keys=True)
            tkey = f"{tree}|{sig_key}"

            t = templates.get(tkey)
            if t is None:
                t = templates[tkey] = {
                    "tree": tree, "n_nodes": n_nodes,
                    "node_shape": node_shape, "sig": sig,
                    "topology": row["topology"],
                    "totals": {k: row[k] for k in
                               ("groups", "tasks", "cores", "gpus",
                                "memory_mib")},
                    "scripts": 0, "repos": set(), "managers": Counter(),
                    "constraint_cats": Counter(), "programs": Counter(),
                    "example": row["blob_sha"],
                }
            t["scripts"] += 1
            t["repos"].update(row["repos"].split())
            t["managers"][row["manager"]] += 1
            t["constraint_cats"].update(cats)
            t["programs"].update(row["programs"].split())

    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    rows = sorted(templates.values(), key=lambda t: -len(t["repos"]))
    match_keys = defaultdict(int)
    with open(args.out, "w") as f:
        for i, t in enumerate(rows):
            mk = f"{t['node_shape']}|{t['n_nodes'] is not None and t['n_nodes'] != 1}|" + \
                 json.dumps(t["sig"], sort_keys=True)
            match_keys[mk] += 1
            f.write(json.dumps({
                "template_id": f"J{i:06d}", "tree": t["tree"],
                "n_nodes": t["n_nodes"], "node_shape": t["node_shape"],
                "multinode": t["n_nodes"] not in (None, 1),
                "sig": t["sig"], "topology": t["topology"],
                "totals": t["totals"],
                "scripts": t["scripts"], "n_repos": len(t["repos"]),
                "managers": dict(t["managers"]),
                "constraint_cats": dict(t["constraint_cats"]),
                "top_programs": t["programs"].most_common(5),
                "example": t["example"],
            }) + "\n")

    n_repo_weighted = sum(len(t["repos"]) for t in rows)
    print(f"{n_rows} shape rows -> {len(rows)} templates "
          f"(exact tree + signature); {len(match_keys)} match keys "
          f"(per-node shape + signature + multinode)")
    print(f"repo-weighted mass: {n_repo_weighted}")
    cum, k50, k90 = 0, None, None
    for k, t in enumerate(rows, 1):
        cum += len(t["repos"])
        if k50 is None and cum >= 0.5 * n_repo_weighted:
            k50 = k
        if k90 is None and cum >= 0.9 * n_repo_weighted:
            k90 = k
            break
    print(f"concentration: top {k50} templates cover 50% of repo mass, "
          f"top {k90} cover 90%")
    for t in rows[:8]:
        print(f"  {len(t['repos']):6d} repos  {t['tree'][:90]}  "
              f"gpu_floor={t['sig']['gpu_floor']}")


if __name__ == "__main__":
    main()
