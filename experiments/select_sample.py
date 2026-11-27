#!/usr/bin/env python3
"""Select the validation samples described in experiments/PROTOCOL.md.

Writes experiments/samples/{cpu.txt,gpu.txt,mpi.txt} (one image ref per
line) and samples/strata.json recording the stratification, so the draw is
auditable and re-runnable. Deterministic for a given --seed.
"""

import argparse
import collections
import glob
import json
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import score_feasibility as sf  # noqa: E402


def load_rows():
    data = json.load(open(os.path.join(ROOT, "docs/data/containers.json")))
    rows = {}
    for r in data["rows"]:
        rows[r[0]] = {
            "ref": r[1],
            "libc": data["libc"][r[8]],
            "mpi": data["mpi"][r[5]],
        }
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cpu-n", type=int, default=400)
    ap.add_argument("--mpi-n", type=int, default=20)
    ap.add_argument("--seed", type=int, default=2026)
    args = ap.parse_args()
    rng = random.Random(args.seed)

    rows = load_rows()
    strata = collections.defaultdict(list)   # (needs_sig, libc) -> [path]
    gpu, mpi_pool = [], []
    for path in glob.glob(os.path.join(ROOT, "manifests/**/manifest.json"),
                          recursive=True):
        rel = os.path.relpath(os.path.dirname(path), os.path.join(ROOT, "manifests"))
        meta = rows.get(rel)
        if meta is None:
            continue
        nd = sf.image_needs(path)
        if nd["accels"]:
            gpu.append(meta["ref"])
            continue
        sig = json.dumps([sorted(nd["archs"]), nd["efa"]])
        strata[(sig, meta["libc"])].append(meta["ref"])
        if meta["mpi"] != "none":
            mpi_pool.append(meta["ref"])

    # proportional allocation with a floor of 3 per stratum
    total = sum(len(v) for v in strata.values())
    cpu_sample = []
    alloc = {}
    for key, refs in sorted(strata.items()):
        n = max(3, round(args.cpu_n * len(refs) / total))
        n = min(n, len(refs))
        alloc["|".join(key)] = {"stratum_size": len(refs), "sampled": n}
        cpu_sample += rng.sample(sorted(refs), n)

    # spread MPI subset across registries
    by_reg = collections.defaultdict(list)
    for ref in mpi_pool:
        by_reg[ref.split("/")[0]].append(ref)
    mpi_sample = []
    regs = sorted(by_reg)
    while len(mpi_sample) < min(args.mpi_n, len(mpi_pool)):
        for reg in regs:
            if by_reg[reg] and len(mpi_sample) < args.mpi_n:
                mpi_sample.append(by_reg[reg].pop(
                    rng.randrange(len(by_reg[reg]))))

    outdir = os.path.join(HERE, "samples")
    os.makedirs(outdir, exist_ok=True)
    for name, refs in (("cpu", sorted(cpu_sample)), ("gpu", sorted(gpu)),
                       ("mpi", sorted(mpi_sample))):
        with open(os.path.join(outdir, name + ".txt"), "w") as f:
            f.write("\n".join(refs) + "\n")
        print(f"samples/{name}.txt: {len(refs)} refs")
    with open(os.path.join(outdir, "strata.json"), "w") as f:
        json.dump({"seed": args.seed, "cpu_strata": alloc}, f, indent=1)
    print(f"strata recorded for {len(alloc)} CPU strata")


if __name__ == "__main__":
    main()
