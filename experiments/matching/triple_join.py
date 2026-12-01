#!/usr/bin/env python3
"""M4: the triple join. Jobscript -> application -> container -> machine.

For every HPC jobscript: does it name an application we hold a pre-built
container for, and is there a cloud machine that both the script's shape
and that container can use?

Three inputs, joined by name and by machine:
  jobscripts   shapes.csv.gz: the programs, commands and modules each script
               names, and its shape (mapped to a template as templates.py does)
  containers   db/artifacts.jsonl: application binaries per image, plus each
               image's needs (scripts/score_feasibility.py) scored against
               the fleet
  machines     matchbox `match -out matches.json`: which instance types
               each template fits

A script names an application when one of its tokens equals a container
repository name or an application binary name. Two bounds are reported:
  strict  tokens from programs (started through a launcher) and modules
  loose   strict plus the commands column, which also picks up plain words
General runtimes (python, bash, compilers, MPI, container runtimes) are a
category of their own: the script brings its own code.

Kubernetes workloads are joined by image name only (no machine step here).

Usage (from the container-database root):
  matchbox/matchbox match -matcher quotient -graph cloud-topology/topology/graphs/cloud-jgf.json \\
      -templates experiments/matching/data/templates.jsonl -out experiments/matching/data/matches.json
  python3 experiments/matching/triple_join.py --topology cloud-topology
"""

import argparse
import csv
import glob
import gzip
import json
import os
import re
import sys
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..", "..")
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import score_feasibility as sf  # noqa: E402
import templates as tp  # noqa: E402

# Tokens that say how code is run, not which application it is.
RUNTIMES = set("""
python python2 python3 bash sh zsh csh tcsh ksh r rscript java perl julia matlab octave ruby node
make cmake gcc g++ gfortran icc icpc ifort ifx icx clang nvcc rust cargo go env time timeout stdbuf
parallel xargs conda mamba micromamba anaconda anaconda3 miniconda miniconda3 miniforge miniforge3
uv pip pip3 ipython jupyter torchrun accelerate ray wandb
singularity apptainer shifter enroot podman docker charliecloud sarus
cuda cudnn cudatoolkit openmpi mpich intelmpi mvapich2 mpi intel gnu gcccore stdenv mkl openblas
hdf5 netcdf boost gsl fftw craype cray-mpich cray-pals prgenv-gnu prgenv-intel prgenv-cray
slurm envvar git wget curl
""".split())
CONTAINER_RUNTIMES = {"singularity", "apptainer", "shifter", "enroot", "podman", "docker",
                      "charliecloud", "sarus"}
VERSIONED = re.compile(r"^(python|perl|ruby|java)[\d.]+$")
NAME = re.compile(r"^[a-z0-9][a-z0-9+._-]+$")


def clean(name):
    """A binary or repository name as a join token, or '' when it cannot be one."""
    name = name.lower().strip().rstrip(")")
    name = re.sub(r"\.(so|so\.[\d.]+|py|sh|pl|jar|exe)$", "", name) if name.startswith("lib") else name
    if not NAME.match(name) or name.startswith("lib") or VERSIONED.match(name):
        return ""
    return name


def is_runtime(token):
    return token in RUNTIMES or bool(VERSIONED.match(token))


def load_containers(topology, manifests):
    """token -> image refs, and image ref -> (frozenset of machine ids, accelerated?)."""
    machines = sf.load_machine_types(topology)
    ids = [f"{m['cloud']}/{m['name']}" for m in machines]
    measured = sf.load_measured(sorted(glob.glob(os.path.join(ROOT, "results", "verify-*-devcontainer.jsonl"))))
    by_needs, image = {}, {}
    for path in glob.glob(os.path.join(manifests, "**", "manifest.json"), recursive=True):
        rel = os.path.relpath(os.path.dirname(path), manifests).split(os.sep)
        ref = "/".join(rel[:-1]) + ":" + rel[-1]
        needs = sf.image_needs(path, measured.get(ref))
        key = json.dumps([sorted(needs["archs"]), sorted(needs["accels"]), sorted(map(str, needs["sms"])),
                          sorted(needs["gfx"]), None if needs["ptx"] is None else sorted(map(str, needs["ptx"]))])
        if key not in by_needs:
            by_needs[key] = frozenset(i for i, m in zip(ids, machines) if sf.feasible(needs, m, "strict"))
        image[ref] = (by_needs[key], bool(needs["accels"]))

    tokens = defaultdict(set)
    with open(os.path.join(ROOT, "db", "artifacts.jsonl"), encoding="utf-8") as handle:
        for line in handle:
            a = json.loads(line)
            if a["ref"] not in image:
                continue
            repo = clean(a["ref"].rsplit(":", 1)[0].rsplit("/", 1)[-1])
            binary = clean(os.path.basename(a.get("binary") or ""))
            for token in (repo, binary):
                if token and not is_runtime(token):
                    tokens[token].add(a["ref"])
    return tokens, image, set(ids)


def load_matches(path):
    with open(path, encoding="utf-8") as handle:
        doc = json.load(handle)
    names = doc["instances"]
    sets = [frozenset(names[i] for i in s) for s in doc["sets"]]
    return {tid: sets[si] for tid, si in doc["template_set"].items()}


def template_ids(path):
    """templates.py key (tree | signature) -> template id."""
    out = {}
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            t = json.loads(line)
            out[f"{t['tree']}|{json.dumps(t['sig'], sort_keys=True)}"] = t["template_id"]
    return out


def template_key(row):
    """The key templates.py gives this shape row."""
    spec = json.loads(row["jobspec"])
    masked = {tp.ASSUMED_TYPE[t] for t in row["assumed"].split() if t in tp.ASSUMED_TYPE}
    tree = ",".join(sorted(tp.canon(r, masked) for r in spec.get("resources", [])))
    vendor, floor, named = tp.gpu_floor(row["gpu_types"], row["constraint"])
    cats = tp.constraint_categories(row["constraint"])
    sig = {"gpu_vendor": vendor, "gpu_floor": floor, "gpu_model_pinned": bool(named),
           "arch": "arm64" if tp.ARM.search(row["constraint"] or "") else None,
           "fabric": "required" if cats["fabric"] else None, "exclusive": row["exclusive"] == "1"}
    return f"{tree}|{json.dumps(sig, sort_keys=True)}"


def classify(tokens, vocabulary):
    """(category, application tokens found in the database)."""
    tokens = {t for t in (clean(t) for t in tokens) if t}
    if not tokens:
        return "names nothing", set()
    apps = {t for t in tokens if not is_runtime(t)}
    found = apps & vocabulary.keys()
    if found:
        return "application in database", found
    if not apps:
        return "own code on a general runtime", set()
    return "application not in database", set()


def dispatch(found, vocabulary, image, shape_machines, wants_gpu):
    """Where the chain holds or breaks for one script that names a database application."""
    if not shape_machines:
        return "no machine fits the shape"
    refs = set().union(*(vocabulary[t] for t in found))
    anywhere = both = accelerated = False
    for ref in refs:
        machines, accel = image[ref]
        anywhere |= bool(machines)
        if machines & shape_machines:
            both = True
            accelerated |= accel
    if not anywhere:
        return "no machine fits the container"
    if not both:
        return "shape and container fit different machines"
    if wants_gpu and not accelerated:
        return "runs, but the container cannot use the GPU asked for"
    return "dispatchable"


def jobscripts(args, vocabulary, image):
    tids, matches = template_ids(args.templates), load_matches(args.matches)
    csv.field_size_limit(1 << 24)
    per_repo = Counter()
    with gzip.open(args.shapes, "rt", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            per_repo.update(row["repos"].split())

    out = {b: {"category": Counter(), "category_repo": Counter(), "dispatch": Counter(),
               "dispatch_repo": Counter(), "apps": Counter(), "missing": Counter()}
           for b in ("strict", "loose")}
    total = total_weight = containerized = unmapped = 0
    with gzip.open(args.shapes, "rt", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            # Repository weight as in the shapes analysis: each repository has one vote.
            weight = min(1.0, sum(1.0 / per_repo[r] for r in row["repos"].split()))
            total, total_weight = total + 1, total_weight + weight
            strict = set(row["programs"].split()) | set(row["modules"].split())
            loose = strict | set(row["commands"].split())
            containerized += bool({clean(t) for t in loose} & CONTAINER_RUNTIMES)
            for bound, tokens in (("strict", strict), ("loose", loose)):
                o = out[bound]
                category, found = classify(tokens, vocabulary)
                o["category"][category] += 1
                o["category_repo"][category] += weight
                if category == "application not in database":
                    o["missing"].update(t for t in (clean(t) for t in tokens) if t and not is_runtime(t))
                if not found:
                    continue
                o["apps"].update(found)
                tid = tids.get(template_key(row))
                if tid is None:
                    unmapped += bound == "strict"
                    continue
                verdict = dispatch(found, vocabulary, image, matches.get(tid, frozenset()),
                                   (row["gpus"] or "0") not in ("0", ""))
                o["dispatch"][verdict] += 1
                o["dispatch_repo"][verdict] += weight

    def pct(counter, whole):
        return {k: round(100 * v / whole, 2) for k, v in counter.most_common()}

    result = {"scripts": total, "names_a_container_runtime_pct": round(100 * containerized / total, 2),
              "rows_without_template": unmapped}
    for bound, o in out.items():
        named, named_w = sum(o["dispatch"].values()), sum(o["dispatch_repo"].values())
        result[bound] = {
            "category_pct_of_scripts": pct(o["category"], total),
            "category_pct_repo_weighted": pct(o["category_repo"], total_weight),
            "of_scripts_naming_a_database_application": {
                "scripts": named,
                "pct_of_scripts": pct(o["dispatch"], named or 1),
                "pct_repo_weighted": pct(o["dispatch_repo"], named_w or 1)},
            "dispatchable_pct_of_all_scripts": round(100 * o["dispatch"]["dispatchable"] / total, 2),
            "top_applications_found": o["apps"].most_common(30),
            "top_applications_missing": o["missing"].most_common(40),
        }
    return result


def kubernetes(path, vocabulary, image):
    """Share of Kubernetes workloads whose image is in the container database, by repository path or name."""
    paths = {ref.rsplit(":", 1)[0].split("/", 1)[-1] for ref in image}  # without registry and tag
    csv.field_size_limit(1 << 24)
    total = with_image = by_path = by_name = 0
    found = Counter()
    with gzip.open(path, "rt", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            images = row["images"].split()
            total += 1
            with_image += bool(images)
            hit_path = {i for i in images if i in paths}
            names = {clean(i.rsplit("/", 1)[-1]) for i in images}
            hit_name = {n for n in names if n and not is_runtime(n) and n in vocabulary}
            by_path += bool(hit_path)
            by_name += bool(hit_path or hit_name)
            found.update(hit_path or hit_name)
    return {"workloads": total, "names_an_image_pct": round(100 * with_image / total, 2),
            "image_path_in_database_pct": round(100 * by_path / total, 3),
            "image_path_or_name_in_database_pct": round(100 * by_name / total, 3),
            "top_found": found.most_common(30)}


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--topology", required=True, help="cloud-topology checkout")
    ap.add_argument("--manifests", default=os.path.join(ROOT, "manifests"))
    ap.add_argument("--shapes", default=os.path.join(ROOT, "jobscript-harvester", "experiments", "shapes",
                                                     "data", "shapes.csv.gz"))
    ap.add_argument("--templates", default=os.path.join(HERE, "data", "templates.jsonl"))
    ap.add_argument("--matches", default=os.path.join(HERE, "data", "matches.json"))
    ap.add_argument("--k8s-shapes", default="", help="manifest harvester experiments/shapes/data/shapes.csv.gz")
    ap.add_argument("--out", default=os.path.join(ROOT, "results", "matching-m4-summary.json"))
    args = ap.parse_args()

    vocabulary, image, machine_ids = load_containers(args.topology, args.manifests)
    result = {"images": len(image), "application_tokens": len(vocabulary), "machines": len(machine_ids),
              "jobscripts": jobscripts(args, vocabulary, image)}
    if args.k8s_shapes:
        result["kubernetes"] = kubernetes(args.k8s_shapes, vocabulary, image)
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(result, handle, indent=1)
    print(json.dumps(result, indent=1))


if __name__ == "__main__":
    main()
