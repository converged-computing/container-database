# Matching experiments (M1–M4): jobspec shapes × cloud topology

Design for the ISC paper's matching section. Inputs: jobspec shapes from
[jobscript-harvester](https://github.com/converged-computing/jobscript-harvester)
(783K scripts, 48.6K repos, shapes already extracted as canonical Flux
jobspecs, RFC 14), Kubernetes manifests from
[manifest-harvester](https://github.com/converged-computing/manifest-harvester)
(harvest in progress), the container manifest database (this repo), and the
cloud-topology catalog (1,847 AWS+GCP instance types).

## Problem formulation (the paper's claim to novelty #1)

Jobspec-to-instance selection as **batched labeled tree matching with numeric
constraints**: N deduplicated jobspec templates (patterns: node → slot →
core/gpu/memory trees with counts and attribute predicates such as "gpu with
sm ≥ 80") matched against M instance-type topologies (data graphs: instance →
socket → core / gpu-with-sm / NIC-with-EFA). This generalizes Fluxion's
single-cluster graph matching (SC-W 2023) across the cloud ecosystem, and is
a regime the matching literature does not cover: many small patterns × many
small graphs, with numeric range predicates (no standard benchmark has
either). We release the workload as a public benchmark.

## Method (claim #2): canonicalize, prune, compile

1. **Two-sided canonicalization.** Shapes are rooted labeled trees: AHU
   canonical encoding (linear time), with the numeric-constraint vector
   folded into the key — dedup key is (tree canonical form, constraint
   signature). The harvester's `binned` key already approximates this; we
   make it exact. Expect 30K+ distinct shapes → a few hundred template
   classes, and 1,847 instance types → tens of topology classes (cross-check
   with 1-WL hashes; confirm collisions with exact canonical forms).
   Precedent: WL-dedup of SAT instances (SAT 2026), nauty/Traces.
2. **PruneJuice-style constraint decomposition, vectorized.** Decompose each
   template into local constraints (per-level label + count + numeric
   predicates: "≥ c cores per slot", "≥ g GPUs with sm ≥ s", "EFA present")
   evaluated as columnar/bitset operations over all topology classes at once;
   survivors get exact verification (Glasgow solver or VF2++). Most jobspec
   trees are decided entirely by the prefilter. This transfers the SC18
   trillion-edge pruning idea (Reza et al.) to ecosystem-scale scheduling —
   cite as ancestor, not head-to-head baseline (wrong regime: one huge graph,
   one query, MPI).
3. **Compiled verdict matrix — graded, not boolean (paper §4.4).** Each
   template × topology-class cell is a verdict *vector*, one ordered ladder
   per dimension, exactly as the container matrix grades images:
   - GPU: requested model/capability native; same-major forward; PTX JIT
     (now *measured* per image by verify_claims code targets, no longer
     assumed); fail. Requests that pin a model grade exact-model vs
     capability-equivalent separately.
   - Fabric: EFA native; TCP fallback (runs, scales worse); fail only on a
     hard requirement.
   - ISA: native; emulation; fail.
   - Size/fit: exact; oversubscribed (SMT threads serving core requests);
     overprovisioned (slack cores/GPUs/memory — the waste ratio is recorded).
   Unknown stays a first-class verdict with strict/optimistic bounds.
4. **Scoring = collapse to a priced frontier (paper §4.4, Fluxion match
   policies generalized).** Each degraded mode carries a throughput
   multiplier (mechanism-derived); each instance type a price (cloud-topology
   has price fetchers under {aws,google}/pkg/prices; we snapshot on-demand
   and spot prices once). A template's match result is then a curve: fleet
   fraction available at each minimum performance level, priced — and a
   dispatch policy (min cost, min waste, max native, urgency-weighted
   cost/throughput) is a point chosen on that curve at lookup time. The
   compiled matrix stores the policy-independent verdict vectors and fit
   metrics; policies are applied at O(1) lookup, so one matrix serves every
   policy. Graph search proper (paper §4.5) remains the residual solver for
   what the matrix cannot decide: multi-node placement within a zone,
   adjacency, quota packing.
   Optional ablation: SUFF-style cross-template sharing (order templates by
   subsumption; a stricter template's failure prunes its relaxations).

## Baselines (all code-available, fit the regime)

| Baseline | Why | Notes |
|---|---|---|
| networkx VF2++ | floor | trivial to run |
| Glasgow Subgraph Solver | strong exact CP solver, labels | numeric ranges via compatibility-list preprocessing |
| RapidsAtHKUST SubgraphMatching harness (+VEQ, GuP if time) | recognized academic SOTA | needs label discretization — the blowup is itself a finding |
| DuckPGQ and/or LadybugDB (Kùzu successor; Kùzu archived 2025-10) | WCOJ graph DB, native numeric predicates | fairest general-purpose baseline |
| PruneJuice / HavoqGT | courtesy datapoint at most | single-node run on composed ecosystem graph; cite-and-adapt is the primary use |

Skip GPU matchers (graphs far too small; STMatch caps queries at 7 vertices).

## Experiments: questions, measurements, expected learnings

The matching target is ONE composed graph over both clouds
(cloud-topology `topology/graphs/cloud-jgf.json`: cluster0 -> cloud ->
instance type -> resources), not per-instance queries.

- **M1 — the shape census: what does demand look like?**
  Canonicalize every script's shape (AHU form + constraint signature),
  count template classes repo-weighted.
  *Measures:* rank-frequency curve of templates; constraint prevalence (how
  many requests pin GPU count, GPU model, memory, fabric, exact vs binned
  counts); per-manager differences.
  *Learnings:* how concentrated demand is ("K templates cover 90% of
  repositories" — if K is small, dispatch is compilable and the verdict
  matrix is tiny: the systems result); which communities over- or
  under-specify; how much of demand is unconstrained enough to run anywhere.

- **M2 — demand meets supply: the priced frontier for real requests.**
  Graded verdict matrix (template × topology class), demand-weighted,
  collapsed under named policies.
  *Measures:* per-template frontier curves (fleet fraction vs minimum
  performance level, priced); $/effective-unit under min-cost vs max-native
  vs min-waste policies; the cost-of-specificity waterfall (marginal fleet
  and dollar loss per added constraint: arch, GPU count, GPU model pin vs
  capability floor, memory-per-core, EFA); relaxation ladders (frontier
  gained by dropping one constraint); waste ratios of the best-scoring
  placement; AWS-vs-GCP frontiers per motif class.
  *Learnings:* the demand-side mirror of the container placement-debt claim,
  in dollars as well as fleet share — e.g. "pinning a GPU model costs the
  median request Nx the $/throughput of its capability-floor equivalent";
  which cloud serves which community; how much of demand rides the degraded
  (TCP/JIT/emulated) edge of the frontier under a min-cost policy.

- **M3 — HPC vs cloud-native demand, one canonical form.**
  Kubernetes manifests (manifest-harvester) rendered into the same RFC 14
  shapes (requests/limits, GPU resource counts, node selectors) — K8s
  becomes a "seventh manager" in the existing shapes machinery.
  *Measures:* Jensen-Shannon divergence between motif distributions per
  manager pair (now including K8s); resource magnitude quantiles; structure
  (hierarchical node/slot trees vs flat per-pod requests); GPU pinning
  idioms (Slurm gres / PBS select vs K8s nodeSelector); application overlap
  (jobscript program tokens vs K8s image names).
  *Learnings:* whether "cloud-native" and HPC communities ask for different
  shapes or the same shapes in different dialects; which demand profile the
  public clouds' fleets actually fit better; what Fluxion-style hierarchical
  matching must support to serve both.

- **M4 — the triple join: end-to-end dispatchability.**
  jobspec program tokens <-> container database applications <-> verdict
  matrices (container needs AND jobspec shape against the same instance).
  *Measures:* for the top applications by demand weight: does a prebuilt
  container exist; do its hardware claims intersect the instances the shape
  allows; the end-to-end dispatchable fraction of demand and where it
  breaks (no container / container-instance mismatch / shape-instance
  mismatch / both).
  *Learnings:* the paper's closing number — what fraction of observed
  scientific demand could be dispatched today, cross-cloud, with no human
  in the loop; and which layer owes the most debt.
  Images named by K8s manifests but missing from the container database:
  artifact-secretary on the top-N only (hundreds at most, subject to
  approval of the spend).

- **M5 — matcher performance (the systems evaluation).**
  Full ecosystem matrix on the composed graph: wall time and answers/s for
  the compiled pipeline vs each baseline; ablations (no dedup, no
  prefilter, no sharing); the label-discretization blowup general matchers
  need for numeric constraints.
  *Learnings:* compiled verdicts answer the whole ecosystem in seconds on
  one node — the quantitative case that this layer belongs in front of
  traversal-time scheduling (Fluxion) rather than replacing it.
  *Status (2026-11-27): largely done, in `matchbox` (paper §4.5/§5.3).*
  Ablations = the exhaustive/twostage/quotient race. External baselines
  racing as `match.Matcher` adapters with exact-agreement checks: DuckDB
  (per-request 2.4 ms and one-shot join 3.1 s naive / 0.47 s staged) and
  igraph VF2 (9.4 ms/request; the label-discretization blowup is
  measured — factorial refusal, 34 s for one 11-on-10-core pair,
  `matchbox/baselines/vf2_blowup.py`). Glasgow Subgraph Solver adapter
  still open (needs a local build). DuckPGQ superseded by plain DuckDB
  SQL (the relation is one join; no path queries needed).

## Assets to release

Benchmark bundle: deduplicated shape templates + constraint signatures with
weights, expanded instance topologies, verdict matrices, and the harness for
all baselines.
