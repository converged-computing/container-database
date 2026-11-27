#!/usr/bin/env python3
"""Run validation probes for a list of image refs on this host.

For each ref: pull, probe each application binary recorded in its manifest
(L1/L2 via --version/--help; L3 via an optional smoke table), classify the
outcome by stderr signature, emit one JSONL row per probe, prune the image.

Usage (CPU host):
  python3 experiments/runner.py --refs experiments/samples/cpu.txt \
      --out results/cpu-$(hostname).jsonl
GPU host:
  python3 experiments/runner.py --refs experiments/samples/gpu.txt --gpus \
      --smoke experiments/samples/gpu_smoke.jsonl --out results/gpu-$(hostname).jsonl

Resumable: refs already present in --out are skipped.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import time

# stderr signatures -> (classification, manifest tier it implicates)
SIGNATURES = [
    ("no kernel image is available", "gpu-sass-mismatch", "inferred/code-targets"),
    ("CUDA driver version is insufficient", "gpu-driver-too-old", "environment"),
    ("no CUDA-capable device", "gpu-no-device", "environment"),
    ("HIP error", "gpu-hip-error", "inferred/code-targets"),
    ("error while loading shared libraries", "loader-missing-lib", "measured/needed"),
    (re.compile(r"GLIBC_\d"), "loader-glibc-version", "measured/libc"),
    (re.compile(r"GLIBCXX_\d"), "loader-glibcxx-version", "measured/toolchain"),
    ("exec format error", "arch-mismatch", "measured/arch"),
    ("cannot execute binary file", "arch-mismatch", "measured/arch"),
    ("MPI_Init", "mpi-init-failure", "inferred/mpi"),
    # docker-level init failures: the manifest's binary path is wrong or not
    # an executable -- a selection error, not a dependency one
    (re.compile(r"unable to start container process.*"
                r"(no such file or directory|executable file not found)", re.S),
     "binary-not-found", "selected/binary"),
    (re.compile(r"unable to start container process.*permission denied", re.S),
     "binary-not-executable", "selected/binary"),
]


def probe_path(binary):
    """Executable path from a manifest binary field, which may carry prose
    annotations: 'path (wrapper -> ... via java)' or 'path -> target'."""
    return binary.split(" -> ")[0].split(" (")[0].strip()


def classify(stderr):
    for pat, label, tier in SIGNATURES:
        if isinstance(pat, str):
            if pat in stderr:
                return label, tier
        elif pat.search(stderr):
            return label, tier
    return "", ""


def sh(cmd, timeout=None):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True,
                           errors="replace", timeout=timeout)
        return r.returncode, r.stdout, r.stderr
    except subprocess.TimeoutExpired as e:
        # TimeoutExpired carries bytes even under text=True (cpython quirk)
        def txt(v):
            return v.decode(errors="replace") if isinstance(v, bytes) else (v or "")
        return -9, txt(e.stdout), txt(e.stderr) + "\n[probe timeout]"


def manifest_for(ref, manifests_dir):
    from urllib.parse import urlparse  # noqa: F401  (kept simple: path = ref with tag as dir)
    path = os.path.join(manifests_dir, ref.replace(":", "/"), "manifest.json")
    if os.path.exists(path):
        return json.load(open(path))
    return None


def probe_binary(ref, binary, gpu, smoke_cmd, timeout):
    """Return a list of probe result dicts for one binary."""
    base = ["docker", "run", "--rm", "--network=none",
            "--entrypoint", binary]
    if gpu:
        base.insert(2, "--gpus=all")
        base.remove("--network=none")  # GPU probes may need driver IPC; keep simple
    probes = []
    for level, argv in (("L2-version", [binary, "--version"]),
                        ("L2-help", [binary, "--help"])):
        rc, out, err = sh(base + [ref] + argv[1:], timeout)
        label, tier = classify(err + out)
        probes.append({"probe": level, "rc": rc, "signature": label,
                       "tier": tier, "stderr_tail": err[-1500:],
                       "stdout_tail": out[-400:]})
        # a clean, classified, or timed-out --version makes --help redundant
        # (a binary that hangs on --version will hang on --help too)
        if level == "L2-version" and (rc == 0 or label or rc == -9):
            break
    if smoke_cmd:
        rc, out, err = sh(
            ["docker", "run", "--rm"] + (["--gpus=all"] if gpu else []) +
            ["--entrypoint", "/bin/sh", ref, "-c", smoke_cmd], timeout * 4)
        label, tier = classify(err + out)
        probes.append({"probe": "L3-smoke", "rc": rc, "signature": label,
                       "tier": tier, "stderr_tail": err[-1500:],
                       "stdout_tail": out[-400:]})
    return probes


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--refs", required=True)
    ap.add_argument("--manifests", default=os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "manifests"))
    ap.add_argument("--out", required=True)
    ap.add_argument("--gpus", action="store_true")
    ap.add_argument("--smoke", help="JSONL: {ref or application, cmd}")
    ap.add_argument("--timeout", type=int, default=120)
    ap.add_argument("--keep-images", action="store_true")
    args = ap.parse_args()

    smoke = {}
    if args.smoke and os.path.exists(args.smoke):
        for line in open(args.smoke):
            if line.strip():
                row = json.loads(line)
                smoke[row.get("ref") or row.get("application", "").lower()] = row["cmd"]

    done = set()
    if os.path.exists(args.out):
        for lineno, line in enumerate(open(args.out, errors="replace"), 1):
            if not line.strip().strip("\x00�"):
                continue
            try:
                done.add(json.loads(line)["ref"])
            except (json.JSONDecodeError, KeyError):
                print(f"warning: {args.out}:{lineno} unparseable, "
                      "ignoring (that ref will re-run)", flush=True)
    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)

    refs = [l.strip() for l in open(args.refs) if l.strip()]
    todo = [r for r in refs if r not in done]
    print(f"{len(refs)} refs, {len(todo)} to run", flush=True)

    import platform
    host = {"gpu": args.gpus, "hostname": platform.node(),
            "arch": platform.machine(), "kernel": platform.release()}
    if args.gpus:
        rc, out, _ = sh(["nvidia-smi", "--query-gpu=name,driver_version",
                         "--format=csv,noheader"])
        host["devices"] = out.strip().splitlines() if rc == 0 else ["unavailable"]
        print("devices:", host["devices"], flush=True)

    for i, ref in enumerate(todo, 1):
        started = time.time()
        existed, _, _ = sh(["docker", "image", "inspect", ref])
        existed = existed == 0  # pre-existing image: never remove it below
        rc, _, err = sh(["docker", "pull", ref], timeout=1800)
        record = {"ref": ref, "host": host, "pulled": rc == 0,
                  "started": round(started, 1)}
        if rc != 0:
            record["pull_error"] = err[-300:]
            results = []
        else:
            doc = manifest_for(ref, args.manifests)
            arts = (doc or {}).get("entry", {}).get("artifacts", [])
            results = []
            for a in arts:
                binary = a.get("binary")
                if not binary:
                    continue
                cmd = smoke.get(ref) or smoke.get(
                    (a.get("application") or "").lower())
                for p in probe_binary(ref, probe_path(binary), args.gpus, cmd,
                                      args.timeout):
                    p["binary"] = binary
                    p["application"] = a.get("application")
                    results.append(p)
        record["probes"] = results
        record["seconds"] = round(time.time() - started, 1)
        with open(args.out, "a") as f:
            f.write(json.dumps(record) + "\n")
        # clean exit beats executed-with-nonzero-exit (usage text, no failure
        # signature) beats nothing; 125-127 are docker/shell "could not run"
        def ran(p):
            return p["rc"] == 0 or (p["rc"] > 0 and p["rc"] not in (125, 126, 127)
                                    and not p["signature"])
        if any(p["rc"] == 0 for p in results):
            best = max(p["probe"] for p in results if p["rc"] == 0)
        elif any(ran(p) for p in results):
            best = "L2-exec"
        else:
            best = "none"
        sigs = {p["signature"] for p in results if p["signature"]}
        print(f"[{i}/{len(todo)}] {ref} best={best} sigs={sorted(sigs)} "
              f"({record['seconds']}s)", flush=True)
        # a timed-out probe kills the docker client, not the container:
        # force-remove any leftovers (-a: exited ones pin the image too; -v:
        # reap anonymous volumes) so rmi can succeed and disk isn't leaked
        _, leftover, _ = sh(["docker", "ps", "-aq", "--filter", f"ancestor={ref}"])
        for cid in leftover.split():
            sh(["docker", "rm", "-fv", cid])
        if not args.keep_images and not existed:
            rc, _, err = sh(["docker", "rmi", ref])
            if rc != 0:
                rc, _, err = sh(["docker", "rmi", "-f", ref])
            if rc != 0:
                print(f"  warning: could not remove {ref}: {err.strip()[-200:]}",
                      flush=True)
            sh(["docker", "image", "prune", "-f"])


if __name__ == "__main__":
    main()
