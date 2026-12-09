#!/usr/bin/env python3
"""Build compact JSON data for the docs/ static site from manifests/.

Usage: python3 scripts/build_site_data.py [--manifests manifests] [--out docs/data/containers.json]

Output schema (compact, lookup-table encoded):
{
  "generated": "<iso date>",
  "os": [...], "accel": [...], "mpi": [...], "apps": [...],
  "libc": [...], "compiler": [...],
  "rows": [[path, ref, os_i, nartifacts, accel_i, mpi_i, fabric_mask,
            [app_i...], libc_i, compiler_i], ...]
}
fabric_mask bits: 1=efa, 2=libfabric, 4=verbs
path is relative to manifests/, without the trailing /manifest.json
"""

import argparse
import json
import os
import re
import sys
from datetime import date


class Interner:
    def __init__(self):
        self.table = {}
        self.values = []

    def __call__(self, value):
        if value not in self.table:
            self.table[value] = len(self.values)
            self.values.append(value)
        return self.table[value]


COMPILER_FAMILIES = [
    ("nvhpc", re.compile(r"nvhpc|nvc\+\+|pgi", re.I)),
    ("nvcc", re.compile(r"nvcc|cuda", re.I)),
    ("intel", re.compile(r"\bicc\b|\bicx\b|\bifort\b|intel|oneapi|dpc\+\+", re.I)),
    ("rocm/hip", re.compile(r"hipcc|rocm|amd\s*clang|aocc", re.I)),
    ("clang", re.compile(r"clang|llvm", re.I)),
    ("gcc", re.compile(r"\bgcc\b|\bg\+\+\b|gnu|gfortran", re.I)),
    ("go", re.compile(r"\bgo(lang)?\b|gc \(go", re.I)),
    ("rust", re.compile(r"rust", re.I)),
]


def compiler_family(text):
    if not text or text.lower() in ("unknown", "n/a", ""):
        return "unknown"
    # nvcc evidence usually rides on a GCC host compiler; prefer the GPU toolchain
    for name, pat in COMPILER_FAMILIES:
        if pat.search(text):
            return name
    return "other"


REASON_GROUPS = [
    ("container died before inspection (busybox sleep / wrong arch)",
     re.compile(r"could not copy inspector")),
    ("docker pull failed", re.compile(r"pull failed|pull denied|pull error", re.I)),
    ("no usable python3 in image", re.compile(r"no usable python3", re.I)),
    ("image is non-amd64 only", re.compile(r"image provides linux/(arm|ppc|s390|riscv)", re.I)),
    ("exited without writing a manifest", re.compile(r"no manifest written", re.I)),
]


def group_reason(reason):
    for name, pat in REASON_GROUPS:
        if pat.search(reason or ""):
            return name
    return "other"


def build_coverage(status_paths, catalog_path):
    """Summarize profiling coverage: the latest status record of each image, against the catalog."""
    latest = {}
    for status_path in status_paths:
        if not os.path.exists(status_path):
            continue
        with open(status_path) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                rec = json.loads(line)
                prev = latest.get(rec["ref"])
                if prev is None or rec.get("finished", 0) >= prev.get("finished", 0):
                    latest[rec["ref"]] = rec
    if not latest:
        return None
    counts = {"ok": 0, "skipped": 0, "failed": 0}
    reasons = {}
    for rec in latest.values():
        status = rec.get("status", "")
        if status == "ok":
            counts["ok"] += 1
        elif status.startswith("skipped"):
            counts["skipped"] += 1
            g = group_reason(rec.get("reason"))
            reasons[g] = reasons.get(g, 0) + 1
        else:
            counts["failed"] += 1
    catalog = set()
    if os.path.exists(catalog_path):
        with open(catalog_path) as f:
            catalog = {json.loads(line).get("ref") for line in f if line.strip()}
    counts["pending"] = len(catalog - set(latest))
    counts["catalog"] = len(catalog | set(latest))
    counts["skip_reasons"] = sorted(
        reasons.items(), key=lambda kv: -kv[1]
    )
    return counts


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifests", default="manifests")
    ap.add_argument("--status", nargs="+",
                    default=["status/profile.all.jsonl", "status/profile.k8s.jsonl"],
                    help="status files; an image's latest record across them counts")
    ap.add_argument("--catalog", default="catalog/candidates.jsonl")
    ap.add_argument("--out", default="docs/data/containers.json")
    args = ap.parse_args()

    os_i = Interner()
    accel_i = Interner()
    mpi_i = Interner()
    apps_i = Interner()
    libc_i = Interner()
    comp_i = Interner()

    rows = []
    bad = 0
    for dirpath, _dirnames, filenames in os.walk(args.manifests):
        if "manifest.json" not in filenames:
            continue
        fpath = os.path.join(dirpath, "manifest.json")
        try:
            with open(fpath) as f:
                data = json.load(f)
        except (json.JSONDecodeError, OSError) as exc:
            print(f"skipping {fpath}: {exc}", file=sys.stderr)
            bad += 1
            continue

        entry = data.get("entry") or {}
        rel = os.path.relpath(dirpath, args.manifests)
        ref = (entry.get("reproduce") or {}).get("reference") or ""
        if not ref:
            parts = rel.split("/")
            ref = "/".join(parts[:-1]) + ":" + parts[-1] if len(parts) > 1 else rel

        plat = entry.get("platform") or {}
        os_label = " ".join(
            x for x in (plat.get("os_id"), plat.get("os_version_id")) if x
        ) or "unknown"
        libc = " ".join(
            x for x in (plat.get("libc_flavor"), plat.get("libc_version")) if x
        ) or "unknown"

        artifacts = entry.get("artifacts") or []
        accels, mpis, fabric = set(), set(), 0
        app_ids, comps = [], set()
        seen_apps = set()
        for art in artifacts:
            cap = art.get("capability") or {}
            acc = cap.get("accelerator") or "none"
            if acc != "none":
                accels.add(acc)
            mpi = cap.get("mpi") or "none"
            if mpi != "none":
                mpis.add(mpi)
            if cap.get("fabric_efa"):
                fabric |= 1
            if cap.get("fabric_libfabric"):
                fabric |= 2
            if cap.get("fabric_verbs"):
                fabric |= 4
            app = (art.get("application") or "").strip()
            if app and app.lower() not in seen_apps:
                seen_apps.add(app.lower())
                app_ids.append(apps_i(app))
            comps.add(compiler_family((art.get("provenance") or {}).get("compiler")))

        accel = "none" if not accels else ("mixed" if len(accels) > 1 else accels.pop())
        mpi = "none" if not mpis else ("mixed" if len(mpis) > 1 else mpis.pop())
        comps.discard("unknown")
        comp = "unknown" if not comps else ("mixed" if len(comps) > 1 else comps.pop())

        rows.append([
            rel,
            ref,
            os_i(os_label),
            len(artifacts),
            accel_i(accel),
            mpi_i(mpi),
            fabric,
            app_ids,
            libc_i(libc),
            comp_i(comp),
        ])

    rows.sort(key=lambda r: r[0])
    out = {
        "generated": date.today().isoformat(),
        "coverage": build_coverage(args.status, args.catalog),
        "os": os_i.values,
        "accel": accel_i.values,
        "mpi": mpi_i.values,
        "apps": apps_i.values,
        "libc": libc_i.values,
        "compiler": comp_i.values,
        "rows": rows,
    }
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w") as f:
        json.dump(out, f, separators=(",", ":"))
    size = os.path.getsize(args.out)
    print(f"wrote {args.out}: {len(rows)} rows, {size/1e6:.1f} MB ({bad} bad files)")


if __name__ == "__main__":
    main()
