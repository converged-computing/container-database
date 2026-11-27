#!/usr/bin/env python3
"""Verify manifest claims against image contents, without executing anything.

For each ref: pull, `docker create` (the container is never started), and for
every artifact the manifest records, `docker cp` the claimed binary out and
check each claim against the file itself:

  exists       the claimed path is present in the image
  arch         claimed arch vs the ELF machine (readelf -h); a noarch claim
               expects a non-ELF (script/jar/data)
  interpreter  claimed ELF interpreter vs PT_INTERP (readelf -l), or the
               shebang for scripts
  needed       claimed DT_NEEDED set vs the actual one (readelf -d):
               reports missing (claimed but absent) and extra (present but
               unclaimed) separately
  rpath/runpath  claimed vs actual DT_RPATH / DT_RUNPATH

One JSONL row per image; per-claim verdicts are "ok", "refuted", or
"unverifiable" (e.g. the file could not be copied out for a reason other
than absence). Resumable like runner.py: refs already in --out are skipped.

Usage:
  python3 experiments/verify_claims.py --refs experiments/samples/cpu.txt \
      --out results/verify-cpu-$(hostname).jsonl
"""

import argparse
import collections
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts"))
from runner import sh, manifest_for, probe_path  # noqa: E402
from score_feasibility import SM_PAT, GFX_PAT  # noqa: E402

FATBIN_MAGIC = b"\x50\xed\x55\xba"

MACHINE_ARCH = {
    "Advanced Micro Devices X86-64": "amd64",
    "AArch64": "arm64",
    "Intel 80386": "386",
    "PowerPC64": "ppc64",
    "PowerPC64LE": "ppc64le",
    "ARM": "arm",
    "IBM S/390": "s390x",
    "RISC-V": "riscv64",
}


def lib_name(entry):
    """Library soname from a manifest `needed` entry, which may carry prose:
    'libblas.so.3 (-> libopenblas...)' or 'libX11.so.6 (via R_X11.so)'."""
    name = entry.split(" ")[0].strip("(),")
    return name if ".so" in name else ""


def norm_arch(claim):
    c = (claim or "").lower()
    if c.startswith("noarch") or "not an elf" in c or "non-elf" in c:
        return "noarch"
    for k in ("amd64", "x86-64", "x86_64"):
        if k in c:
            return "amd64"
    for k in ("arm64", "aarch64"):
        if k in c:
            return "arm64"
    if c.startswith(("i386", "i486", "i586", "i686", "386")):
        return "386"
    return c.split()[0] if c else ""


def readelf(flag, path):
    rc, out, _ = sh(["readelf", flag, path])
    return out if rc == 0 else ""


def elf_facts(path):
    """None if not an ELF, else {machine, interpreter, needed, rpath, runpath}."""
    with open(path, "rb") as f:
        ident = f.read(6)
        if ident[:4] != b"\x7fELF":
            return None
        little_endian = len(ident) > 5 and ident[5] == 1
    head = readelf("-h", path)
    m = re.search(r"Machine:\s+(.+)", head)
    machine = m.group(1).strip() if m else ""
    if machine == "PowerPC64" and little_endian:
        machine = "PowerPC64LE"
    dyn = readelf("-d", path)
    needed = re.findall(r"\(NEEDED\).*\[(.+?)\]", dyn)
    rpath = sum((v.split(":") for v in
                 re.findall(r"\(RPATH\).*\[(.+?)\]", dyn)), [])
    runpath = sum((v.split(":") for v in
                   re.findall(r"\(RUNPATH\).*\[(.+?)\]", dyn)), [])
    m = re.search(r"interpreter:\s*(\S+)\]", readelf("-l", path))
    return {"machine": MACHINE_ARCH.get(machine, machine),
            "interpreter": m.group(1) if m else "",
            "needed": needed, "rpath": rpath, "runpath": runpath}


def cuda_targets(local):
    """(sass set, ptx set, had_device_code) from a binary's fat binaries.

    Walks the embedded fatbin containers directly (magic 0xBA55ED50): each
    entry's header carries kind (1=PTX, 2=SASS cubin) and arch in the clear,
    even when the payload is compressed. cuobjdump is not used: it dies with
    'Memory allocation failure' on many fatbins, including NVIDIA's own
    toolkit libraries. Validated against known-target libraries (libcufft
    11.8: SASS 35-90, PTX 86/90).
    """
    import struct
    data = open(local, "rb").read()
    sass, ptx = set(), set()
    pos = data.find(FATBIN_MAGIC)
    while pos != -1:
        try:
            _, _, hdr_size, size = struct.unpack_from("<IHHQ", data, pos)
            end = min(pos + hdr_size + size, len(data))
            off = pos + hdr_size
            while off + 0x20 <= end:
                kind, _, thdr_size, tsize, _, _, _, _, arch = (
                    struct.unpack_from("<HHIQIIHHI", data, off))
                if kind not in (1, 2) or thdr_size == 0:
                    break
                (ptx if kind == 1 else sass).add(str(arch))
                off += thdr_size + tsize
        except struct.error:
            pass
        pos = data.find(FATBIN_MAGIC, pos + 4)
    return sass, ptx, bool(sass | ptx)


def gfx_targets(local):
    """gfx ISA names embedded in a HIP/ROCm binary's offload bundles."""
    with open(local, "rb") as f:
        data = f.read()
    return {m.decode() for m in
            re.findall(rb"gfx(\d{3,4}[a-z]?)", data)}


def check_code_targets(art, local, checks):
    """Compare the manifest's sm/gfx code-target claims with the fat binary."""
    text = json.dumps(art)
    claimed_sm = set(SM_PAT.findall(text))
    claimed_gfx = set(GFX_PAT.findall(text))
    accel = (art.get("capability") or {}).get("accelerator", "none")
    if accel in ("none", "") and not (claimed_sm or claimed_gfx):
        return
    if accel in ("cuda", "mixed") or claimed_sm:
        sass, ptx, has_code = cuda_targets(local)
        wrong = sorted(claimed_sm - sass - ptx)
        checks["code_targets"] = {
            "claimed_sm": sorted(claimed_sm), "actual_sass": sorted(sass),
            "actual_ptx": sorted(ptx),
            # no device code in this file: the fatbin may live in a linked
            # library, so absence refutes nothing
            "verdict": ("unverifiable" if not has_code else
                        "refuted" if wrong else
                        "ok" if claimed_sm == sass else "incomplete")}
    if accel in ("rocm", "mixed") or claimed_gfx:
        gfx = gfx_targets(local)
        wrong = sorted(claimed_gfx - gfx)
        checks["gfx_targets"] = {
            "claimed": sorted(claimed_gfx), "actual": sorted(gfx),
            "verdict": ("unverifiable" if not gfx else
                        "refuted" if wrong else
                        "ok" if claimed_gfx == gfx else "incomplete")}


def check_artifact(cid, art, tmpdir, image_basenames):
    """Claim -> verdict dict for one manifest artifact."""
    claimed_path = probe_path(art.get("binary") or "")
    local = os.path.join(tmpdir, "f")
    if os.path.isdir(local):
        shutil.rmtree(local)
    elif os.path.exists(local):
        os.remove(local)
    rc, _, err = sh(["docker", "cp", "-L", f"{cid}:{claimed_path}", local],
                    timeout=300)
    checks = {}
    if rc != 0:
        absent = ("No such container:path" in err or
                  "Could not find the file" in err or
                  "no such file or directory" in err.lower())
        checks["exists"] = {"verdict": "refuted" if absent else "unverifiable",
                            "claimed": claimed_path,
                            "detail": err.strip()[-200:]}
        return checks
    if os.path.isdir(local):
        # the path exists but is not a file: a selection error, not a
        # hallucinated path
        checks["exists"] = {"verdict": "is-directory", "claimed": claimed_path}
        return checks
    checks["exists"] = {"verdict": "ok", "claimed": claimed_path}

    facts = elf_facts(local)
    claimed_arch = norm_arch(art.get("arch"))
    if facts is None:
        _, ftype, _ = sh(["file", "--brief", local])
        checks["arch"] = {
            "claimed": art.get("arch"), "actual": "not-elf: " + ftype.strip(),
            # an ELF-arch claim on a script/jar: labeling error, but no ELF
            # machine is wrong -- kept distinct from a wrong-machine refutation
            "verdict": "ok" if claimed_arch == "noarch" else "not-elf"}
        if art.get("interpreter"):
            with open(local, "rb") as f:
                shebang = f.readline(200)
            ok = art["interpreter"].encode() in shebang
            checks["interpreter"] = {
                "claimed": art["interpreter"],
                "actual": shebang.decode(errors="replace").strip()[:120],
                "verdict": "ok" if ok else "refuted"}
        return checks

    checks["arch"] = {"claimed": art.get("arch"), "actual": facts["machine"],
                      "verdict": "ok" if claimed_arch == facts["machine"]
                      else "refuted"}
    if art.get("interpreter"):
        checks["interpreter"] = {
            "claimed": art["interpreter"], "actual": facts["interpreter"],
            "verdict": "ok" if art["interpreter"] == facts["interpreter"]
            else "refuted"}
    claimed_needed = {n for n in map(lib_name, art.get("needed") or []) if n}
    actual_needed = set(facts["needed"])
    not_direct = sorted(claimed_needed - actual_needed)
    extra = sorted(actual_needed - claimed_needed)
    # manifests record the load closure ('libblas.so.3 (via libR.so)'), so a
    # claimed lib not in direct DT_NEEDED is still a true claim if the lib
    # exists anywhere in the image; only a lib absent from the image outright
    # is a false claim. An unclaimed direct dep is only incompleteness.
    in_image = image_basenames()
    indirect = [n for n in not_direct if in_image and n in in_image]
    missing = [n for n in not_direct if n not in indirect]
    checks["needed"] = {
        "claimed": sorted(claimed_needed), "actual": sorted(actual_needed),
        "missing": missing, "indirect": indirect, "extra": extra,
        "verdict": ("refuted" if missing and in_image else
                    "unverifiable" if missing else
                    "indirect" if indirect else
                    "incomplete" if extra else "ok")}
    check_code_targets(art, local, checks)

    # capability lib lists (gpu_libs/mpi_libs): claimed lib linked directly,
    # present in the image, or absent outright
    cap = art.get("capability") or {}
    for key in ("gpu_libs", "mpi_libs"):
        claimed = {n for n in map(lib_name, cap.get(key) or []) if n}
        if not claimed:
            continue
        not_direct = sorted(claimed - actual_needed)
        in_image = image_basenames() if not_direct else set()
        missing = [n for n in not_direct if n not in in_image]
        checks[key] = {
            "claimed": sorted(claimed),
            "missing": missing,
            "indirect": [n for n in not_direct if n in in_image],
            "verdict": ("refuted" if missing and in_image else
                        "unverifiable" if missing else
                        "indirect" if not_direct else "ok")}

    claimed_rp = {k: [v.split(" (")[0].strip() for v in art.get(k) or []]
                  for k in ("rpath", "runpath")}
    actual_rp = {k: facts[k] for k in ("rpath", "runpath")}
    if any(claimed_rp.values()) or any(actual_rp.values()):
        c_union = set(claimed_rp["rpath"] + claimed_rp["runpath"])
        a_union = set(actual_rp["rpath"] + actual_rp["runpath"])
        if claimed_rp == actual_rp:
            verdict = "ok"
        elif c_union == a_union:
            verdict = "swapped"  # right values, rpath/runpath slot confusion
        elif c_union <= a_union:
            verdict = "incomplete"  # e.g. same list in both slots, cited once
        else:
            verdict = "refuted"  # claims a search path the binary lacks
        checks["rpath"] = {"claimed": claimed_rp, "actual": actual_rp,
                           "verdict": verdict}
    return checks


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--refs", required=True)
    ap.add_argument("--manifests", default=os.path.join(
        os.path.dirname(HERE), "manifests"))
    ap.add_argument("--out", required=True)
    ap.add_argument("--keep-images", action="store_true")
    ap.add_argument("--min-free-gb", type=float, default=25,
                    help="stop before a pull if free disk drops below this")
    args = ap.parse_args()

    done = set()
    if os.path.exists(args.out):
        for line in open(args.out, errors="replace"):
            if line.strip().strip("\x00�"):
                try:
                    done.add(json.loads(line)["ref"])
                except (json.JSONDecodeError, KeyError):
                    pass
    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)

    refs = [l.strip() for l in open(args.refs) if l.strip()]
    todo = [r for r in refs if r not in done]
    print(f"{len(refs)} refs, {len(todo)} to verify", flush=True)
    host = {"hostname": platform.node(), "arch": platform.machine(),
            "kernel": platform.release()}

    def free_gb():
        st = os.statvfs("/")
        return st.f_bavail * st.f_frsize / 2 ** 30

    for i, ref in enumerate(todo, 1):
        if free_gb() < args.min_free_gb:
            # only dangling layers; never someone's tagged images
            sh(["docker", "image", "prune", "-f"])
            if free_gb() < args.min_free_gb:
                print(f"stopping: {free_gb():.0f} GB free is below "
                      f"--min-free-gb {args.min_free_gb}; run is resumable",
                      flush=True)
                sys.exit(3)
        started = time.time()
        existed, _, _ = sh(["docker", "image", "inspect", ref])
        existed = existed == 0
        rc, _, err = sh(["docker", "pull", ref], timeout=1800)
        record = {"ref": ref, "host": host, "pulled": rc == 0,
                  "started": round(started, 1), "artifacts": []}
        if rc != 0:
            record["pull_error"] = err[-300:]
        else:
            rc, cid, err = sh(["docker", "create", ref])
            cid = cid.strip()
            if rc != 0:
                record["create_error"] = err[-300:]
            else:
                doc = manifest_for(ref, args.manifests)
                arts = (doc or {}).get("entry", {}).get("artifacts", [])
                tmpdir = tempfile.mkdtemp(prefix="verify-")
                cache = {}

                def image_basenames():
                    """Basenames of every file in the image (lazy, once)."""
                    if "files" not in cache:
                        rc2, out2, _ = sh(
                            ["bash", "-c", f"docker export {cid} | tar -t"],
                            timeout=600)
                        cache["files"] = ({os.path.basename(p.rstrip("/"))
                                           for p in out2.splitlines()}
                                          if rc2 == 0 else set())
                    return cache["files"]

                try:
                    for a in arts:
                        if not a.get("binary"):
                            continue
                        record["artifacts"].append({
                            "binary": a["binary"],
                            "application": a.get("application"),
                            "checks": check_artifact(cid, a, tmpdir,
                                                     image_basenames)})
                finally:
                    shutil.rmtree(tmpdir, ignore_errors=True)
                sh(["docker", "rm", "-v", cid])
        record["seconds"] = round(time.time() - started, 1)
        with open(args.out, "a") as f:
            f.write(json.dumps(record) + "\n")
        verdicts = collections.Counter(
            c["verdict"] for a in record["artifacts"]
            for c in a["checks"].values())
        print(f"[{i}/{len(todo)}] {ref} {dict(verdicts)} "
              f"({record['seconds']}s)", flush=True)
        if not args.keep_images and not existed:
            if sh(["docker", "rmi", ref])[0] != 0:
                sh(["docker", "rmi", "-f", ref])
            sh(["docker", "image", "prune", "-f"])


if __name__ == "__main__":
    main()
