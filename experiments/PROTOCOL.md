# Validation protocol (E1–E3)

Execution-grounded validation of the manifests-as-predictions claim. This
document is the operational companion to `paper.md` Section 5.2: what we
launch, where, what we record, and how outcomes map back to the paper's
claims. Scripts live beside it: `select_sample.py` chooses what to run,
`runner.py` runs a sweep on one host and emits results.

## Hypotheses under test

- **H1 (E1):** manifests predict runnability. For a sampled image × instance
  pair, the manifest-derived verdict (feasible at tier T / infeasible /
  unknown) agrees with the launch outcome.
- **H2 (E1):** errors concentrate by tier. Measured fields (dependencies,
  libc) err less than selected fields (which binaries are the application)
  which err less than inferred fields (accelerator, provenance).
- **H3 (E2):** degraded modes run at mechanism-predicted throughput (PTX JIT,
  TCP-fallback MPI, emulation).
- **H4 (E3):** masking a manifest field induces the mis-dispatch the dry
  ablation predicts (paper Section 5.1); launches on flipped pairs determine
  which side of each flip was correct.

## Outcome ladder (what "runs" means)

Recorded per (image, binary, host) probe, strictly ordered:

| Level | Meaning | How measured |
|---|---|---|
| L0 | container starts | image runs any process |
| L1 | binary loads | dynamic linker resolves; no `GLIBC_*`/missing-`.so`/`exec format` error |
| L2 | binary executes | `--version`/`--help` (or smoke command) exits without loader/ABI failure |
| L3 | does real work | smoke workload completes; for GPU, a kernel actually executes on the device |

L3 is the level that tests GPU code-target claims: an sm mismatch typically
survives L2 and fails only at kernel launch ("no kernel image is available
for execution on the device"), so GPU verdicts are scored at L3. CPU verdicts
are scored at L2 (L3 for a curated subset). `runner.py` classifies failures
by stderr signature (loader error, glibc version, exec format, CUDA
no-kernel-image, driver insufficient, no device, MPI init), so most
discordant outcomes self-attribute to a manifest tier; the remainder are
triaged by hand or by an agent reading the logs.

## Samples (emitted by `select_sample.py`)

1. **CPU sample, n≈400** (`samples/cpu.txt`): stratified over needs class ×
   libc version, proportional with a minimum of 3 per stratum, from the
   12,529 CPU-only images. Gives ±2% CI on prediction accuracy at the
   observed ~95% level. Probes: L1/L2 per recorded application binary.
2. **Accelerated census, n=339** (`samples/gpu.txt`): every CUDA/ROCm/mixed
   image — small enough to test exhaustively, and the cohort where claims
   are riskiest and placement errors cost most. Probes: L2 everywhere, L3
   via a per-application smoke table (`samples/gpu_smoke.jsonl`, curated
   once; an agent can draft it from the manifests, we review).
3. **MPI subset, n≈20** (`samples/mpi.txt`): Open MPI images spanning
   registries, for two-node fabric-ladder tests (H3): EFA-enabled pair vs
   the same pair TCP-only.
4. **Predicted-infeasible pairs:** every device in the matrix below is run
   against images predicted infeasible on it (that is what makes this
   validation rather than demonstration). These come free with the census:
   each image meets all six devices regardless of prediction.

## Host matrix

One cheap representative per device generation; the sweep host pulls many
images serially, so cost scales with instance-hours, not launches.
(Prices approximate on-demand us-east-1 / us-central1; re-check before runs;
spot cuts most of these 60–70%.)

| Device (sm) | Instance | ~$/hr | Role |
|---|---|---|---|
| none (CPU, amd64) | existing profiling host | 0 (running) | CPU sample |
| none (CPU, arm64) | c7g.xlarge or t4g | 0.15 | arch-claim spot checks |
| V100 (7.0) | p3.2xlarge | 3.06 | oldest sm still in fleet |
| T4 (7.5) | g4dn.xlarge | 0.53 | cheap, old-mid |
| A10G (8.6) | g5.xlarge | 1.01 | Ampere consumer |
| L4 (8.9) | g6.xlarge / g2-standard-4 | 0.80 | minor-forward cases |
| A100 (8.0) | a2-highgpu-1g (GCP) | 3.67 | Ampere datacenter |
| H100 (9.0) | a3-highgpu-1g (GCP) | ~11 | the decay claim |
| B200 (10.0) | optional, spot only | — | PTX-JIT frontier [E2] |
| EFA pair | 2× c6in/c5n with EFA | ~4/node | fabric ladder [E2] |

Sweep hosts need 300–500 GB of disk (NGC images are large) and images pruned
between pulls (`runner.py` does this).

## Budget

| Piece | Instance-hours | ~Cost |
|---|---|---|
| CPU sample (existing host) | — | $0 |
| arm64 spot checks | ~6 | $1 |
| GPU census × 6 devices (~8 min/image incl. pull) | ~45 h/device | $900 |
| EFA / TCP two-node runs | ~10 h × 2 nodes | $80 |
| Slack, storage, egress | | $150 |
| **Total** | | **≈ $1,100–1,500** |

The H100 host is half the GPU budget; running it on spot or capacity blocks
roughly halves the total.

## Procedure

1. `python3 experiments/select_sample.py` → writes `experiments/samples/`.
2. Curate `gpu_smoke.jsonl` (per-application L3 commands; agent-drafted,
   human-reviewed).
3. CPU first, on the existing profiling host (no new cost):
   `python3 experiments/runner.py --refs experiments/samples/cpu.txt --out results/cpu-<host>.jsonl`
4. Per GPU device: provision the instance (NVIDIA driver + container
   toolkit AMI), run `runner.py --refs samples/gpu.txt --gpus --smoke samples/gpu_smoke.jsonl`,
   copy the results JSONL back, terminate.
5. EFA pair runs last (manual MPI launch wrappers; small n).
6. Score: join results against predictions (`score_feasibility.py` verdicts)
   → confusion matrix overall, per tier, per device; discordant pairs get a
   triage label (which tier was wrong, or model-gap e.g. PTX present).

Every result row records image digest, host, driver version, and probe
output, so the whole thing is re-runnable and auditable.

## What feeds back where

- Confusion matrix + tier attribution → paper Section 5.2 [E1], and the
  calibration claim in Section 3.2.
- Degraded-pair throughput (PTX on H100/B200, TCP vs EFA) → ladder
  multipliers in Section 4.4 [E2].
- Outcomes on ablation-flipped pairs → converts Section 5.1 flip counts
  into mis-dispatch rates [E3].
- Discordant pairs route back as fixes: manifest re-extraction (stage 0),
  normalizer vocabulary (stage 1), or verdict-model gaps (stage 3).
