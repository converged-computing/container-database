#!/usr/bin/env python3
"""M4 for Kubernetes: GPU pod -> image -> container manifest -> machine.

For every pod in the Kubernetes corpus that requests an accelerator: is the image it
names one we could profile, and is there a cloud machine that fits both the pod's
request and what the container needs?

The unit is the pod, because a pod is what has to fit on one node. Each distinct pod
request becomes a matchbox template (slot[1] with the pod's cores, GPUs and memory,
plus the GPU vendor and model the manifest pins through its resource name or node
selector), matchbox says which instance types fit it, and that set is crossed with
the instance types each of the pod's images can run on (scripts/score_feasibility.py).

We profiled one tag per image, so the join is by repository: a pod that names another
tag of a profiled image is joined to the tag we hold, and counted.

Usage (from the container-database root):
  python3 experiments/matching/k8s_join.py --export ../harvester/manifests.jsonl \\
      --topology cloud-topology --matchbox /path/to/matchbox
"""

import argparse
import glob
import json
import math
import os
import subprocess
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..", "..")
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, os.path.join(ROOT, "catalog"))
import score_feasibility as sf  # noqa: E402
from caps import gpu_floor  # noqa: E402
from discover_k8s_images import split  # noqa: E402

GPU_RESOURCES = {"nvidia.com/gpu": "nvidia", "amd.com/gpu": "amd"}
MODEL_LABELS = ("nvidia.com/gpu.product", "cloud.google.com/gke-accelerator", "gpu", "gpu-type",
                "nvidia.com/gpu.family", "accelerator", "karpenter.k8s.aws/instance-gpu-name")
ORDER = ["dispatchable", "runs, but no image in the pod is built for a GPU",
         "shape and container fit different machines", "no machine fits the container",
         "no machine fits the pod's request", "image could not be pulled", "image could not be profiled",
         "image is private, templated or on an unknown registry", "accelerator is not an NVIDIA or AMD GPU"]


def pod_template(pod):
    """(tree, signature) for one GPU pod, or None when its accelerator is not a GPU we can match."""
    accelerators = pod.get("accelerators") or {}
    vendors = {GPU_RESOURCES[k] for k in accelerators if k in GPU_RESOURCES}
    if not vendors or set(accelerators) - set(GPU_RESOURCES):
        return None
    gpus = int(sum(v for k, v in accelerators.items() if k in GPU_RESOURCES) or 0)
    if gpus < 1:
        return None
    milli = pod.get("cpu_request_m") or pod.get("cpu_limit_m")
    memory = pod.get("memory_request_mib") or pod.get("memory_limit_mib")
    parts = [f"core[{math.ceil(milli / 1000)}]" if milli else "core[*]", f"gpu[{gpus}]"]
    if memory:
        parts.append(f"memory[{int(math.ceil(memory))}MiB]")
    selector = pod.get("node_selector") or {}
    named = [str(selector[k]) for k in MODEL_LABELS if isinstance(selector.get(k), (str, int))]
    vendor, floor, models = gpu_floor(*named)
    sig = {"gpu_vendor": vendors.pop() if len(vendors) == 1 else "mixed", "gpu_floor": floor,
           "gpu_model_pinned": bool(models),
           "arch": "arm64" if str(selector.get("kubernetes.io/arch", "")).lower() in ("arm64", "aarch64") else None,
           "fabric": None, "exclusive": False}
    return f"slot[1]({','.join(sorted(parts))})", sig


def load_images(topology, manifests, status_dir):
    """Repository -> ("ok", machines, accelerated, ref) or (status, reason)."""
    latest = {}
    for path in sorted(glob.glob(os.path.join(status_dir, "*.jsonl"))):
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                if line.strip():
                    r = json.loads(line)
                    if r["ref"] not in latest or r["finished"] >= latest[r["ref"]]["finished"]:
                        latest[r["ref"]] = r
    machines = sf.load_machine_types(topology)
    ids = [f"{m['cloud']}/{m['name']}" for m in machines]
    measured = sf.load_measured(sorted(glob.glob(os.path.join(ROOT, "results", "verify-*-devcontainer.jsonl"))))
    by_needs, out = {}, {}
    for ref, record in latest.items():
        repo, tag = ref.rsplit(":", 1)
        repo = repo.lower()
        if record["status"] != "ok":
            out.setdefault(repo, (record["status"], record.get("reason") or ""))
            continue
        path = os.path.join(manifests, *repo.split("/"), tag, "manifest.json")
        if not os.path.exists(path):
            path = os.path.join(manifests, *ref.rsplit(":", 1)[0].split("/"), tag, "manifest.json")
        if not os.path.exists(path):
            continue
        needs = sf.image_needs(path, measured.get(ref))
        key = json.dumps([sorted(needs["archs"]), sorted(needs["accels"]), sorted(map(str, needs["sms"])),
                          sorted(needs["gfx"]), None if needs["ptx"] is None else sorted(map(str, needs["ptx"]))])
        if key not in by_needs:
            by_needs[key] = frozenset(i for i, m in zip(ids, machines) if sf.feasible(needs, m, "strict"))
        out[repo] = ("ok", by_needs[key], bool(needs["accels"]), ref)
    return out


def verdict(pod, images, shape_machines):
    """(category, exact-tag?) for one GPU pod."""
    access = pod["access"]
    refs = [split(raw) for raw in pod["images"] if access.get(raw) == "public"]
    refs = [r for r in refs if r]
    if not refs:
        return "image is private, templated or on an unknown registry", None
    known = [(images[repo], tag) for repo, tag in refs if repo in images]
    profiled = [(k, tag) for k, tag in known if k[0] == "ok"]
    if not profiled:
        if any("pull" in k[1] for k, _ in known):
            return "image could not be pulled", None
        return "image could not be profiled", None
    if not shape_machines:
        return "no machine fits the pod's request", None
    exact = all(k[3].rsplit(":", 1)[1] == (tag or "latest") for k, tag in profiled)
    both = shape_machines
    for k, _ in profiled:
        if not k[1]:
            return "no machine fits the container", exact
        both = both & k[1]
    if not both:
        return "shape and container fit different machines", exact
    if not any(k[2] for k, _ in profiled):
        return "runs, but no image in the pod is built for a GPU", exact
    return "dispatchable", exact


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--export", required=True, help="manifest harvester export (manifests.jsonl)")
    ap.add_argument("--topology", required=True, help="cloud-topology checkout")
    ap.add_argument("--matchbox", required=True, help="matchbox binary")
    ap.add_argument("--graph", default="", help="composed JGF graph (default: under --topology)")
    ap.add_argument("--manifests", default=os.path.join(ROOT, "manifests"))
    ap.add_argument("--status-dir", default=os.path.join(ROOT, "status"))
    ap.add_argument("--data", default=os.path.join(HERE, "data"))
    ap.add_argument("--out", default=os.path.join(ROOT, "results", "matching-m4-k8s-summary.json"))
    args = ap.parse_args()
    graph = args.graph or os.path.join(args.topology, "topology", "graphs", "cloud-jgf.json")

    pods, templates = [], {}
    with open(args.export, encoding="utf-8") as handle:
        for line in handle:
            record = json.loads(line)
            repos = sorted({o["repo"] for o in record["occurrences"]})
            for kind, entry in record["hard_labels"].items():
                for workload in entry["labels"].get("workloads") or []:
                    for role in workload.get("roles") or []:
                        pod = role.get("pod") or {}
                        if not (pod.get("gpus") or pod.get("accelerators")):
                            continue
                        item = {"kind": kind, "repos": repos, "images": pod.get("images") or [],
                                "access": workload.get("image_access") or {}, "template": None}
                        made = pod_template(pod)
                        if made:
                            key = made[0] + "|" + json.dumps(made[1], sort_keys=True)
                            t = templates.setdefault(key, {"tree": made[0], "sig": made[1], "pods": 0,
                                                           "repos": set()})
                            t["pods"] += 1
                            t["repos"].update(repos)
                            item["template"] = key
                        pods.append(item)

    os.makedirs(args.data, exist_ok=True)
    template_path = os.path.join(args.data, "k8s-templates.jsonl")
    ids = {}
    with open(template_path, "w", encoding="utf-8") as handle:
        for i, (key, t) in enumerate(sorted(templates.items(), key=lambda kv: -kv[1]["pods"])):
            ids[key] = f"K{i:06d}"
            handle.write(json.dumps({"template_id": ids[key], "tree": t["tree"], "n_nodes": None,
                                     "node_shape": t["tree"], "multinode": False, "sig": t["sig"],
                                     "scripts": t["pods"], "n_repos": len(t["repos"]),
                                     "managers": {"kubernetes": t["pods"]}}) + "\n")
    match_path = os.path.join(args.data, "k8s-matches.json")
    subprocess.run([args.matchbox, "match", "-matcher", "quotient", "-graph", graph,
                    "-templates", template_path, "-out", match_path], check=True, stdout=subprocess.DEVNULL)
    with open(match_path, encoding="utf-8") as handle:
        doc = json.load(handle)
    sets = [frozenset(doc["instances"][i] for i in s) for s in doc["sets"]]
    machines_for = {tid: sets[si] for tid, si in doc["template_set"].items()}

    images = load_images(args.topology, args.manifests, args.status_dir)
    per_repo = Counter(r for p in pods for r in p["repos"])
    count, weighted, by_kind, tags = Counter(), Counter(), {}, Counter()
    for pod in pods:
        if pod["template"] is None:
            category, exact = "accelerator is not an NVIDIA or AMD GPU", None
        else:
            category, exact = verdict(pod, images, machines_for.get(ids[pod["template"]], frozenset()))
        weight = min(1.0, sum(1.0 / per_repo[r] for r in pod["repos"]))
        count[category] += 1
        weighted[category] += weight
        by_kind.setdefault(pod["kind"], Counter())[category] += 1
        if exact is not None:
            tags["same tag as profiled" if exact else "another tag of a profiled image"] += 1

    total, total_w = sum(count.values()), sum(weighted.values())
    joined = [c for c in ORDER[:5]]
    n_joined = sum(count[c] for c in joined)
    result = {
        "gpu_pods": total, "templates": len(templates),
        "templates_no_machine": sum(1 for k in templates if not machines_for.get(ids[k])),
        "pct_of_gpu_pods": {c: round(100 * count[c] / total, 2) for c in ORDER},
        "pct_repo_weighted": {c: round(100 * weighted[c] / total_w, 2) for c in ORDER},
        "pods_with_a_profiled_image": n_joined,
        "pct_of_pods_with_a_profiled_image": {c: round(100 * count[c] / (n_joined or 1), 2) for c in joined},
        "tag_match": dict(tags),
        "by_kind": {k: {"pods": sum(v.values()),
                        "dispatchable_pct": round(100 * v["dispatchable"] / sum(v.values()), 1)}
                    for k, v in sorted(by_kind.items(), key=lambda kv: -sum(kv[1].values()))[:12]},
    }
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(result, handle, indent=1)
    print(json.dumps(result, indent=1))


if __name__ == "__main__":
    main()
