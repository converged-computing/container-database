#!/usr/bin/env python3
"""Candidate images from the Kubernetes manifest corpus (M4's targeted extraction).

Reads the manifest harvester's export (manifests.jsonl) and writes the public images
that workloads name and the database does not hold yet, ranked so that a run can stop at
any budget and still have profiled the most useful ones.

Tiers, most useful first:
  k8s/gpu     named by a pod that requests a GPU or other accelerator
  k8s/batch   named by a batch, training, serving or MPI kind (and not in k8s/gpu)
  k8s/other   everything else named by at least --min-repos repositories

Within a tier, images are ordered by how many repositories name them, then by how many
workloads. One tag per image: the tag most repositories name ("latest" when they name
none). Only registries the harvester marks public are kept.

Writes catalog/refs-by-source/k8s__<tier>.txt (one reference per line, for
scripts/harvest.py --refs), catalog/k8s-candidates.jsonl (one row per image with the
counts behind the ranking) and catalog/refs-by-source/k8s__pilot.txt.

    python3 catalog/discover_k8s_images.py --export ../harvester/manifests.jsonl
"""

import argparse
import json
import os
import re
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
TEMPLATED = re.compile(r"[{}$%<>\s]")
VALID = re.compile(r"^[a-z0-9][a-z0-9._/-]*$")
TAG = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$")
BATCH = {"batch/Job", "batch/CronJob", "kubeflow.org/MPIJob", "kubeflow.org/PyTorchJob", "kubeflow.org/TFJob",
         "kubeflow.org/XGBoostJob", "kubeflow.org/JAXJob", "trainer.kubeflow.org/TrainJob",
         "jobset.x-k8s.io/JobSet", "flux-framework.org/MiniCluster", "batch.volcano.sh/Job",
         "ray.io/RayJob", "ray.io/RayCluster", "ray.io/RayService", "kubernetes.dask.org/DaskCluster",
         "sparkoperator.k8s.io/SparkApplication", "leaderworkerset.x-k8s.io/LeaderWorkerSet",
         "serving.kserve.io/InferenceService", "argoproj.io/Workflow", "argoproj.io/WorkflowTemplate",
         "argoproj.io/CronWorkflow"}
TIERS = ("gpu", "batch", "other")


def split(image):
    """(registry/repository, tag) of an image reference, or None when it cannot be pulled as written."""
    if not isinstance(image, str) or not image.strip() or TEMPLATED.search(image.strip()):
        return None
    name = image.strip().split("@", 1)[0]
    parts = name.split("/")
    registry = "docker.io"
    if len(parts) > 1 and ("." in parts[0] or ":" in parts[0] or parts[0] == "localhost"):
        registry, parts = parts[0].lower(), parts[1:]
    tag = ""
    if ":" in parts[-1]:
        parts[-1], tag = parts[-1].rsplit(":", 1)
    repository = "/".join(parts).lower()
    if registry in ("index.docker.io", "registry-1.docker.io", "registry.hub.docker.com"):
        registry = "docker.io"
    if registry == "docker.io" and "/" not in repository:
        repository = "library/" + repository
    if not repository or not VALID.match(repository) or (tag and not TAG.match(tag)):
        return None
    return f"{registry}/{repository}", tag


def held(path):
    """Repositories already in the catalog (any tag)."""
    out = set()
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            if line.strip() and not line.startswith("#"):
                out.add(line.strip().rsplit(":", 1)[0].lower())
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--export", required=True, help="manifest harvester export (manifests.jsonl)")
    ap.add_argument("--catalog", default=os.path.join(HERE, "repos.txt"))
    ap.add_argument("--min-repos", type=int, default=3, help="floor for the k8s/other tier")
    ap.add_argument("--pilot", type=int, default=10)
    args = ap.parse_args()

    repos = defaultdict(set)                    # image -> repositories naming it
    tier_repos = {t: defaultdict(set) for t in ("gpu", "batch")}
    workloads, gpu_workloads = Counter(), Counter()
    tags = defaultdict(lambda: defaultdict(set))  # image -> tag -> repositories
    kinds = defaultdict(Counter)
    with open(args.export, encoding="utf-8") as handle:
        for line in handle:
            record = json.loads(line)
            sources = {o["repo"] for o in record["occurrences"]}
            for kind, entry in record["hard_labels"].items():
                for workload in entry["labels"].get("workloads") or []:
                    access = workload.get("image_access") or {}
                    seen = set()
                    for role in workload.get("roles") or []:
                        pod = role.get("pod") or {}
                        wants_gpu = bool(pod.get("gpus") or pod.get("accelerators"))
                        for raw in pod.get("images") or []:
                            if access.get(raw) != "public":
                                continue
                            parsed = split(raw)
                            if not parsed:
                                continue
                            image, tag = parsed
                            repos[image] |= sources
                            tags[image][tag or "latest"] |= sources
                            kinds[image][kind] += 1
                            if wants_gpu:
                                tier_repos["gpu"][image] |= sources
                                gpu_workloads[image] += image not in seen
                            if kind in BATCH:
                                tier_repos["batch"][image] |= sources
                            workloads[image] += image not in seen
                            seen.add(image)

    have = held(args.catalog)
    rows = []
    for image, named_by in repos.items():
        if image in have:
            continue
        tier = "gpu" if image in tier_repos["gpu"] else "batch" if image in tier_repos["batch"] else "other"
        if tier == "other" and len(named_by) < args.min_repos:
            continue
        tag = max(tags[image].items(), key=lambda kv: (len(kv[1]), kv[0] != "latest", kv[0]))[0]
        registry, repository = image.split("/", 1)
        rows.append({
            "source": f"k8s/{tier}", "registry": registry, "repository": repository, "tag": tag,
            "ref": f"{image}:{tag}", "repos": len(named_by), "workloads": workloads[image],
            "gpu_repos": len(tier_repos["gpu"].get(image, ())), "gpu_workloads": gpu_workloads[image],
            "tags_named": len(tags[image]), "tag_repos": len(tags[image][tag]),
            "top_kinds": [k for k, _ in kinds[image].most_common(3)],
        })

    def order(row):
        focus = row["gpu_repos"] if row["source"] == "k8s/gpu" else row["repos"]
        return (TIERS.index(row["source"].split("/")[1]), -focus, -row["workloads"], row["ref"])

    rows.sort(key=order)
    with open(os.path.join(HERE, "k8s-candidates.jsonl"), "w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row) + "\n")
    for tier in TIERS:
        refs = [r["ref"] for r in rows if r["source"] == f"k8s/{tier}"]
        with open(os.path.join(HERE, "refs-by-source", f"k8s__{tier}.txt"), "w", encoding="utf-8") as handle:
            handle.write("\n".join(refs) + "\n")
        print(f"k8s/{tier}: {len(refs)} images")
    gpu = [r for r in rows if r["source"] == "k8s/gpu"]
    with open(os.path.join(HERE, "refs-by-source", "k8s__pilot.txt"), "w", encoding="utf-8") as handle:
        handle.write("\n".join(r["ref"] for r in gpu[:args.pilot]) + "\n")
    total = sum(gpu_workloads.values()) or 1
    run = 0
    for n, row in enumerate(gpu, 1):
        run += row["gpu_workloads"]
        if n in (50, 100, 250, 500, 1000) or n == len(gpu):
            print(f"  top {n} GPU images: {100 * run / total:.0f}% of GPU image mentions, "
                  f"named by >= {row['gpu_repos']} repositories")


if __name__ == "__main__":
    main()
