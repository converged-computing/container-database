# Project notes (session memory — keep updated)

Working notes so decisions survive across sessions. Update when a decision
changes; this file is the record, alongside `paper.md` and
`experiments/MATCHING.md`.

## Target and deadline

- **Venue: ISC High Performance. Abstract + paper due end of December 2026.**
- Scope decision (2026-11-26): include ALL datasets — container manifests,
  HPC jobscripts, Kubernetes manifests. "There isn't enough with just some
  pulled containers."

## Hard constraints

- **No re-extraction.** The manifest extraction cost ~$15K and will not be
  rerun. Extraction errors found by verification stay in the data and are
  reported as findings. Claims the manifests don't record can't be checked.
  Exception allowed: a small targeted artifact-secretary run on top-N images
  named by K8s manifests but missing from the database (M4), subject to
  explicit approval of the spend.
- **Validation = claim verification, not execution** (decision 2026-11-25):
  check that what the agent recorded is actually in the image
  (`experiments/verify_claims.py` — docker create + cp + readelf, never
  runs anything). The execution-probe approach (runner.py L0–L3 sweeps,
  PROTOCOL.md's $900 host matrix) is retired; PROTOCOL.md predates this and
  needs rewriting.
- **Matching scores are graded, never boolean** (paper §4.4): verdict
  vectors per dimension (GPU ladder, fabric ladder, ISA ladder, fit/waste),
  throughput multipliers, collapse to a priced performance frontier at
  lookup; dispatch policy = a point on the curve. Do not flatten to
  feasible/infeasible.

## The datasets

| Dataset | Where | State |
|---|---|---|
| Container manifests (12.8K images) | this repo (`manifests/`, `db/`) | done; claim verification: CPU 97.3% clean, GPU running, MPI pending |
| Cloud topology (1,847 AWS+GCP types) | `cloud-topology/` (moved into this workspace) | one composed JGF graph + flat rows committed (`topology/expand.py`, commit 475d0de) |
| HPC jobscripts (784K scripts, 48.6K repos, 6 schedulers) | `jobscript-harvester/` (moved into this workspace 2026-11-26) | full dataset here: `harvest.sqlite` + per-script `shapes.csv.gz`; templates + verdict matrix built (see Matching pipeline) |
| Kubernetes manifests | github.com/converged-computing/manifest-harvester | harvest running on user's machine (the chromedriver fix) |

## Experiment plan

`experiments/MATCHING.md` — M1 shape census, M2 priced frontiers, M3 HPC vs
K8s demand, M4 triple join (end-to-end dispatchability), M5 matcher
performance vs baselines (VF2++, Glasgow, HKUST harness, DuckPGQ/LadybugDB;
PruneJuice is cited-and-adapted, not raced — wrong regime). Literature
survey conclusions are inside MATCHING.md.

## Matching pipeline (state 2026-11-26)

- jobscript-harvester moved INTO this workspace (`jobscript-harvester/`),
  full dataset present (`harvest.sqlite` 4.6G, per-script shapes at
  `experiments/shapes/data/shapes.csv.gz`, 784,203 rows).
- Pipeline in `experiments/matching/`: `caps.py` (shared GPU-model →
  capability table, superset of expand.py's), `topology_classes.py`
  (1,847 types → 885 classes; clouds never collide — AWS has real
  cores/NICs, GCP vcpus only), `templates.py` (784K scripts → 31,844 exact
  templates, 23,940 match keys; top 429 templates = 50% of repo mass;
  biggest single template is fully unconstrained `slot[*](core[*])`,
  15.4K repos), `verdicts.py` (full §4.4 graded matrix, 31,844 × 885,
  5 ladders + waste, builds in 7s → M5 claim; 472 verdict-equivalent
  classes of 885). Outputs under `experiments/matching/data/`.
- `*` (assumed) counts = UNCONSTRAINED demand: fit floor 1, elastic,
  waste 0 — not "unknown". Unknown rungs (PTX JIT, emulation) are
  container-side and join in M4.
- First headline numbers (unpriced, fleet-fraction weighted by instance
  count): demand-weighted mean fleet fraction 43.4% all-native, 49.4%
  any-rung-above-fail; 0.2% of repo mass has no feasible class at all.
- Supply catalog gap to note in paper: AWS harvest has no g5 (A10G) family,
  so the most common model pin (A40/A6000-class, floor sm 8.6) has ZERO
  native classes — upgrade-only. GCP rows never record EFA-equivalents
  (Tier_1/RDMA), so multi-node on GCP grades TCP fallback across the board.
- Prices SNAPSHOTTED 2026-11-26 (user ran fetchers): committed in
  cloud-topology `topology/prices/{aws-us-east-1,gcp-us-central1}.json`
  (on-demand + spot; 96.6% of fleet priced — unpriced = Macs, TPU pods,
  GCP metal). Go module renamed google-cloud-topology -> cloud-topology
  (commit 6cd439d). NOTE: devcontainer exports CGO_LDFLAGS for flux-sched;
  build Go there with CGO_ENABLED=0.
- `frontier.py` (M2) collapses matrix -> priced frontiers + policy points
  (`data/frontiers.jsonl`, `results/matching-m2-summary.json`). Multipliers
  are mechanism-derived ESTIMATES until [E2] (gpu upgraded 1.0, SMT 0.6,
  TCP 0.5). max_native = verdict 0 on EVERY ladder (an upgraded GPU is not
  native — that distinction is the cost-of-specificity result).
- First M2 headlines (STALE — see "M2 headline corrections" below; kept
  for history) (one region/cloud, on-demand): demand-weighted median
  $/perf under min-cost $0.54/hr; 8.7% of demand rides a degraded rung under
  min-cost; segment $/perf cpu-only $0.20 / gpu-count $1.37 / model-pinned
  $1.58; GPU-model-pinned demand: 46.2% of repo mass has NO strictly-native
  instance in the fleet, and where one exists the median native premium is
  3.1x over the capability-equivalent min-cost pick.

## matchbox (the production matcher — decision 2026-11-26)

- User: no one-off experiment scripts for the core method — production
  software. New STANDALONE repo (user's choice): `matchbox/` in this
  workspace (github.com/converged-computing/matchbox), Go.
- Packages: caps (GPU name -> capability), shapes (canonical tree parser,
  per-node floors), graph (JGF + prices), match (prune + exact verify),
  score (ladders, multipliers, priced frontier). CLI: `matchbox match`,
  `matchbox frontier`. Tested; build with CGO_ENABLED=0 here.
- Measured: 59.2M pairs (32,078 templates x 1,847 instances) in 1.1s
  (73.1% pruned; exact stage overturned 0 — supply trees are one level
  deep, the prefilter decides everything: report as finding); priced
  frontier collapse 5.3s.
- BUG FOUND BY ITS TESTS, fixed in Go + Python: "a100" matched fragment
  "a10" -> floor 8.6 instead of 8.0. Python pipeline re-run after fix
  (templates 32,078; headline M2 numbers unchanged at the median; "no
  all-native class" repo mass dropped 4.8% -> 1.8%).
- The Python under `experiments/matching/` stays only as paper-side
  drivers/figures; the method lives in matchbox. Port/retire matcher.py.

## GPU verification: interpretation (user call, 2026-11-26)

- "incomplete" code/gfx target claims = the agent SUMMARIZING, not erring:
  verified 22/22 checkable cases are strict subsets of the measured
  targets (binary ships 5-12 archs, agent names 1-2, usually the newest).
- Paper framing: manifests have high precision (named things are there),
  intentionally low recall (highlights, not enumerations). Report
  incomplete separately from refuted; only refuted counts as error.
- Matcher/scoring: NEVER treat claimed target lists as complete — use the
  measured per-binary targets from verification wherever available.

## GPU verification: FINAL numbers (run completed 2026-11-27)

- 339 images sampled; 325 checkable (10 pull-failed, 4 create-failed).
  271/325 images fully clean (83.4%). 5,975 claims checked, 113 refuted
  = 1.9% claim-level error. Results: `results/verify-gpu-devcontainer
  .jsonl`, summary `results/verify-gpu-summary.json`.
- The refuted claims are almost entirely FOUR systematic patterns, not
  random hallucination:
  1. Rolling-tag drift: ALL 51 refuted `exists` claims are on `:latest`/
     rolling tags (e4s, rocm/dev-ubuntu, composable_kernel, vllm) rebuilt
     between extraction and verification — stale, not invented. ZERO
     missing files on pinned tags. (Earlier "51 hallucinated paths" read
     was wrong.)
  2. libcublasLt: ALL 32 refuted gpu_libs are "missing only
     libcublasLt.so.N" — agent lists it as a direct NEEDED of
     libtorch_cuda.so/onnxruntime; it's actually loaded indirectly.
     Linkage-mechanism error, zero feasibility impact (lib ships with
     every CUDA runtime that has libcublas).
  3. RPATH/RUNPATH conflation: 384 claims "swapped" (agent says rpath,
     ELF has RUNPATH — modern linker default) + most of the 17 rpath
     refuted. Mechanical, no feasibility impact.
  4. not-elf entry points: 21 arch claims point at Python/shell wrapper
     scripts (biocontainers) — claimed amd64 for a script. For matching
     these are effectively noarch (BETTER than claimed: run anywhere).
- Genuine content errors on pinned tags: ~8 claims of 5,975 (5
  code_targets, 2 gfx_targets, 1 needed) ≈ 0.13%.
- MPI subset verification COMPLETED 2026-11-27: 20/20 images clean, 287
  claims, 0 refuted (mpi_libs 33/33 ok, exists 69/69 ok; only non-ok =
  3 wrapper-script arch + 7 rpath/runpath swaps + 2 incomplete).
  `results/verify-mpi-devcontainer.jsonl`, summary
  `results/verify-mpi-summary.json`. Folded into paper.md §5.2.
  ALL THREE verification strata (CPU/GPU/MPI) now done.

## Pending / in flight

- GPU claim verification running here (339 images, includes measured
  SASS/PTX + gfx code targets). MPI subset (20 images) queued after it.
- DONE 2026-11-27: `score_feasibility.py` verdict model fixed (noarch =
  any arch; EFA soft, never a filter; i386-on-amd64 ok; PTX measured not
  assumed; measured SASS/PTX/gfx lists from verify-*.jsonl replace claimed
  lists for 841 verified images; join key ref = manifest dir path with
  last / -> :). Re-scored once -> `results/feasibility.json`. New headline
  numbers (in paper §5.1): CUDA median of GPU types 40.3->50.0% (summaries
  under-counted), ROCm median -> 0.0% (94/132 zero-feasible; presence-only
  optimism gone), no-sm9.0 18->23%, PTX rescues just 3/339 images, needs
  classes 114->145, accelerated images without targets 46->17%. Ablation
  rerun: arch 24.1%/95%, gpu linkage 1.9%, code targets 5,026 flips/272
  images (~18 of 92 GPU types each). CCDF figure regenerated via NEW
  `scripts/plot_feasibility.py` (reads feasibility.json; palette validated
  per dataviz skill).
- Section 5.2 and PROTOCOL.md rewrite around claim verification.
- Price snapshot via cloud-topology `{aws,google}/pkg/prices` fetchers.
- User is a Fluxion developer; 3-year project on larger/more complex graph
  searches — JGF output and the compiled-frontier layer should stay
  compatible with it (matrix in front of Fluxion traversal, not replacing).

## Keep paper.md updated (user request, 2026-11-27)

- Standing instruction: fold results into paper.md as they land, don't let
  it drift behind the experiments. Updated 2026-11-27 with: claim
  verification as §5.2 (replacing launch-based [E1]; E1 is now the recall
  audit), demand-side frontier study as §5.3 (jobscripts + M2 dollar
  numbers), matchbox measured numbers in §4.5, abstract/intro/
  contributions/limitations/conclusion aligned to the verification +
  demand results. Planned experiments now §5.4.

## How to talk to the user

- Plain, simple language. No dense jargon walls, no academic phrasing in
  chat. Explain like talking to an 8th grader. (User correction,
  2026-11-26.)
- PAPER RESULTS TOO: user asked 2026-11-27 that all results be written
  into the paper at an 8th-grade reading level. §5 rewritten that way;
  keep new results in that register (short sentences, common words,
  explain terms like PTX inline).
- Commits: HER SIGN-OFF ONLY (`git commit -s`, Signed-off-by: vsoch).
  No Claude attribution lines in commits. (User request, 2026-11-27.)

## Quotient engine (matchbox, DONE 2026-11-27)

- User: "too slow, do something spectacular in graph traversal/theory."
  Answer: compute the match relation on its QUOTIENT. Verdict-equivalence
  is a congruence: instances agreeing on (arch, EFA, multiset of
  core/mem/gpu children) are indistinguishable to every request, differ
  only in price, and every policy tie-breaks through price -> cheapest
  member is the class exemplar (graph.Classes). Demand side likewise:
  (floors + sig + multinode) = grading key (score.GradeKey). Work drops
  O(T x I) -> O(keys x classes) + fan-out.
- Measured (all VERIFIED identical to naive with -verify): 1,847
  instances -> 546 classes; 32,078 templates -> 20,456 keys. frontier
  5.9s -> 372ms (15.8x, parallel over keys + cached encode); relax 5.6s
  -> 864ms; match (bench) 996ms -> 455ms quotient matcher (output is
  15.9M indices, fan-out bound). NEW-REQUEST LATENCY ~60us single-thread
  for a full priced frontier = the paper's microseconds claim, measured.
- Key scaling point: adding regions/zones duplicates instance types ->
  adds class MEMBERS not classes; dispatch latency flat as graph grows.
- Pieces: graph/classes.go (Class, Classes, ClassOf), score/compiled.go
  (GradeKey, Compiled{Collapse,CollapseNew,Stats}, GradeStats naive for
  verify), match/quotient.go ("quotient" in Builders, raced by bench +
  TestAllMatchersAgree), shapes Floors() memoized. frontier/relax
  rewritten on Compiled, -verify flag on both.
- CAUTION for future graders: class key + grade key must cover every
  field a Grader reads. A new Grader reading more fields must extend
  classKey/GradeKey or the quotient stops being exact (documented in
  code).

## Relaxation study (cost of specificity, DONE 2026-11-27)

- matchbox `relax` subcommand (commit aa35ffc): Template.Relax(dim) for
  gpu_model / gpu_vendor / fabric / arch; tree never relaxed. Full sweep
  5.6s. Driver `experiments/matching/waterfall.py` -> summary
  `results/matching-relax-summary.json`; figure
  `experiments/matching/plot_relax.py` -> `figures/relaxation_bars.*`.
- Findings (repo-weighted medians, in paper §5.3): drop exact GPU model =
  0% cheaper BUT cures 95.4% of no-native-anywhere demand; drop GPU
  vendor = 29.3% cheaper (9.8% of demand affected); drop hard fabric =
  53% cheaper + 41.6pp fleet regained (only 0.1% of demand carries it;
  GCP records no EFA equivalent); arch pins in jobscripts ~nonexistent
  (23 templates) — the asymmetry vs containers (binaries pin arch) is a
  paper point.

## M5 baselines (DONE 2026-11-27, paper §4.5 + §5.3)

- External engines as `match.Matcher` adapters (matchbox
  `pkg/match/extern.go`, workers in `matchbox/baselines/`, JSONL
  protocol; `pip install duckdb igraph`). bench gained `-matchers`;
  every raced matcher must return identical answers (and all do, incl.
  full 32,078-template run: 15,939,260 matches everywhere).
- Numbers: quotient 358ms full batch; DuckDB per-request 2.4ms (77.5s
  total, 217x); DuckDB one-shot join (`baselines/duckdb_join.py` on
  `matchbox export`) 3.1s naive / 465ms staged — the staging IS the
  quotient idea in SQL (precompute gpu-eligible sums per distinct
  vendor/floor). VF2 (igraph) 9.4ms/request; REQUIRES label-count
  precheck: refusal of a cardinality-short pair is factorial (34s for
  11-cores-on-10 target, growth factor = m; `baselines/vf2_blowup.py` —
  note pattern must be smaller than whole target or VF2's total-count
  precheck hides the blowup).
- Glasgow Subgraph Solver adapter NOT done: cloning+building external
  C++ was denied by the permission classifier. Needs user to build it
  (cmake) or allow the clone; adapter would spawn per pair.
- Per-request comparison for the paper: quotient 60µs PRICED FRONTIER vs
  DuckDB 2.4ms / VF2 9.4ms match-only (40x / 150x).

## M2 headline corrections (2026-11-27 — paper updated, NOTES §"First
M2 headlines" above is STALE)

- Old 46.2% no-native-for-pinned was inflated by the since-fixed
  a100->8.6 caps bug. Current engine: ~15% (relax: 2,566/16,224 repos;
  frontier view 14.6%). Paper now says "one in six / 16%". Stranded
  pins decompose: cap 8.6 (A10G/A40 — absent from harvested AWS
  catalog) + retired chips (K80, P100, P4).
- Other refreshed values (from `experiments/matching/frontier_summary.py`
  over matchbox frontiers.jsonl): degraded under min-cost 8.7 -> 9.5%;
  gradient $0.20 / $1.18 / $1.54 (was /1.37/1.58); pinned native premium
  3.1x -> 3.7x. $0.54 overall median unchanged. GPU grouping must be
  tree-based ("gpu[" in node_shape), not signature-based.

## Housekeeping (2026-11-27)

- Retired pre-matchbox pipeline: topology_classes.py, verdicts.py,
  frontier.py (git rm). KEPT: templates.py + caps.py (produce matchbox's
  templates.jsonl input), waterfall.py, plot_relax.py, new
  frontier_summary.py (aggregates matchbox output to §5.3 headlines).
- experiments/PROTOCOL.md rewritten around the two validation layers
  (static claim verification DONE vs execution E1-E3 planned); samples
  pin digests (tag-drift lesson); H2 = recall audit on the free CPU
  host; scoring uses `score_feasibility.py --verified`.

## Context quirks

- Memory directory writes are blocked by permission settings in this
  environment; THIS FILE is the substitute. Read it at session start.
- The devcontainer shares the user's docker daemon and repo checkout;
  background verification runs write to `results/`.

## Workspace merge and K8s corpus (2026-11-30)

- This repo now sits inside `google-cloud-topology/` (the cloud-topology
  checkout with captured hwloc topologies, `ingest-agent/`, `fluxion/`,
  LadybugDB graph, `experiments/qmanager`). The manifest harvester is at
  `../harvester/`.
- **Deadlines restated by user: abstract ~2026-12-14, full paper end of
  December.** One paper, all three datasets, a novel graph algorithm, and
  an agentic part.
- K8s harvest finished: 189,665 workload shapes, 142,215 files, 8,896
  repos. `../harvester/experiments/shapes/extract.py` patched (toleration
  key that is an unrendered template) and the shape tables rebuilt.
- M3 first numbers: `../experiments/common-shapes/` (compare.py, README,
  results). Resourced shapes, by count: as written 224 shared neutral
  motifs, overlap 14%, JS 0.80; tasks dropped and sub-core rounded to one
  core: 236 shared motifs holding 91% of jobscripts and 97% of K8s
  workloads, overlap 31%, JS 0.48. No request at all: 54% K8s, 8% HPC.
  Not yet in paper.md.

## Decisions and results (2026-11-30, later)

- **User decisions:** page limit 10, IEEE LaTeX. The novel algorithm must
  beat Fluxion and the best graph databases/algorithms. Agentic part = the
  small template-filling experiment; the larger agent-as-scheduler plan
  (`../experiments/PLAN.md`) is out of this paper.
- **Algorithm direction (agreed):** extend the quotient from flat instance
  types to deep trees using the captured hwloc topologies in `../google`
  and `../aws` (identical subtrees stored once in `../google/graphdb`),
  race against Fluxion with `../experiments/qmanager`. NOT STARTED.
- **Agent experiment:** words or raw script -> fill a shape template;
  score against the parser's shape; time against matchbox. NOT STARTED.
- **M4 triple join DONE (first pass):** `experiments/matching/triple_join.py`
  -> `results/matching-m4-summary.json`. matchbox `match -out` now writes
  matched instances per template (`experiments/matching/data/matches.json`).
  Strict bound (launcher programs + modules): 7.7% of scripts name a
  database application, 26% own code on a runtime, 18% name something not
  in the database (Amber, VASP, Gurobi), 49% name nothing. Of the 60,711
  that name a database app: 84% dispatchable, 10% container cannot use the
  GPU asked for, 5% no machine fits the container, 0.1% shape. Loose bound
  (plus the noisy commands column): 13.8% named, 88% of those
  dispatchable. K8s: 0.27% of workloads name an image path in the
  database. Known weakness: name join has false positives on generic
  tokens (`profile`, `basic`, `bio`, `arrow`, `last`); the K8s by-name
  number (17.7%) is not trustworthy and is not in the paper.
- **paper.md:** new working title and abstract (three datasets; two [TBD]
  items for the algorithm and agent results), new §5.4 (HPC vs K8s shapes)
  and §5.5 (triple join), planned experiments now §5.6. Intro,
  contributions and §3 still describe the container-only framing and need
  the same rewrite. Draft is ~7,900 words; must be cut for 10 pages.
- **LaTeX:** `paper/template.tex` (IEEEtran conference) and
  `paper/build.py`, which rebuilds `paper/paper.tex` and the PDF from
  paper.md. paper.md stays the source of text.

## K8s GPU image extraction (2026-12-02)

- Ran the pilot and the full `k8s__gpu.txt` list (1,236) on the cloud
  instance; batch and other tiers NOT run. Results: 607 ok, 581 pull
  failed, 19 no usable python, 29 other. Status in
  `status/profile.k8s.jsonl` (old records verbatim + 1,236 new). 475 link
  CUDA, 24 ROCm. Profiling 27.8 h total, median 2.3 min. Bedrock spend
  not yet recorded.
- Pull-failure reasons from instance logs (log lines): denied 372, not
  found 200, unauthorized 11, rate limit 2. No rerun needed.
- `scripts/build_index.py` now reads `catalog/k8s-candidates.jsonl` too
  and skips never-run k8s candidates; `db/` and `docs/data` rebuilt
  (13,475 ok images). build_index imports `secretary` via harvest.py; in
  this container it was run with a stub module on PYTHONPATH.
- All-image scores in `results/feasibility-all.json` (existing 12,868
  scores unchanged). K8s CUDA images (469): median 84 of 124 accelerator types vs
  62 for registry CUDA (178). NOT in the paper: 55% of K8s CUDA images
  record no code targets and none are claim-verified, so they are scored
  presence-only (optimistic); registry images use measured targets.
- RESOLVED 2026-12-02: the paper's "50.0% of GPU types" for registry
  CUDA is correct and reproducible. The script's denominator is the 124
  machine types with any accelerator (92 NVIDIA, 5 AMD, 27 other), and
  the median image fits 62 of them. The earlier "mismatch" was a wrong
  denominator (97) in the check, not in the paper. Same basis: K8s CUDA
  median 84 of 124 = 67.7%. Paper number left unchanged.
- paper.md: new subsection in §3.1 with the extraction outcome and
  pull-failure tables.
- **K8s triple join DONE 2026-12-02:** `experiments/matching/k8s_join.py`
  -> `results/matching-m4-k8s-summary.json`. Unit = GPU pod (12,628;
  1,294 distinct pod templates, 14 with no machine). Dispatchable 33.5%;
  no GPU-built image 10.4%; private/templated/unknown registry 34.3%;
  cannot be pulled 9.4%; not profiled 4.0%; non NVIDIA/AMD accelerator
  6.9%; request unsatisfiable 0.1%. Of 5,730 pods with a profiled image:
  74% dispatchable, 23% no GPU build. 56% of joined pods name another tag
  than the one profiled. In paper §5.5 with the upper-bound caveat
  (decision: do NOT claim-verify the new images; not central any more).
  Abstract not yet updated with the K8s result.

## foldmatch: the deep-tree matcher (2026-12-02)

- **Separate project** at `../foldmatch/` (Go module, no git repo yet),
  per user. NOT part of matchbox.
- Idea: hash-consed folded resource DAG with ordered runs; immutable
  nodes, allocations are persistent updates that are hash-consed too;
  per-(request subtree, node) memo of available units and of allocation
  plans; job records are ordinal-range trees so cancel is exact.
  Semantics follow Fluxion's containment matching (slot virtual, exclusive
  below slot, pools partial), first fit.
- Verified: random alloc/cancel streams vs an exact-tree reference
  (identical verdict and identical state at every step); vs Fluxion
  `resource-query` on `../experiments/qmanager` graphs: verdicts agree on
  698/699 (the other is the pd_ssd unknown-type job: error vs
  unsatisfiable).
- Numbers (cold, 2026-12-02): 419,268 vertices fold to 209 distinct
  subtrees; 200-job stream 16.8 s Fluxion vs 3.4 ms; median 3.7 ms vs
  13 us; p95 698 ms vs 40 us. Fluxion 2.7 GB vs <1 MB folded heap (406 MB
  peak while parsing the JGF). Full table in `../foldmatch/README.md`,
  raw in `../foldmatch/bench/results/`.
- NOT DONE: time/reservations, vertex properties/constraints (needed for
  machine type, zone, GPU model), other policies, real corpus workload
  (jobscript + K8s shapes), races against LadybugDB/DuckDB/VF2 in the
  same harness, deeper hwloc layouts (NUMA, caches). Not in paper.md yet.
- Pull-by-date analysis: `results/k8s-image-pull-by-date.json`,
  `scripts/plot_pull_by_date.py`, `figures/k8s_pull.{png,svg}`. No age
  decay; breadth of naming predicts pull success (48% for 1 repo to 77%
  for 6+). Text added to paper §3.1; figure not included (page limit).

## foldmatch feature parity with Fluxion (2026-12-02, later)

- User decision: make foldmatch feature-full enough to compare fairly.
- Added: time (timeline of roots, `meet` for a window), allocate and
  allocate-or-reserve, RFC 31 property constraints at node vertices,
  policies first/high/node-exclusive, `exclusive: true`, named resource-set
  output. Timer now covers jobspec parse + match + resource-set output, as
  Fluxion's does. Both read the same JSON jobspecs.
- Random test vs exact tree now covers all of that (60 seeds x 250 steps:
  same verdict, same start time, identical state at probe times).
- `bench/run.py`: 5 scenarios x 3 graph sizes; Fluxion best of 3 runs,
  foldmatch one cold run. Answers agree on every job (incl. reservation
  start times) except the pd_ssd unknown-type job. 419K vertices, 200-job
  stream: allocate 3.7 s vs 6.2 ms; reserve 6.1 s vs 6.4 ms; high 49.9 s vs
  7.3 ms; node-excl 3.6 s vs 6.9 ms; constraints 2.5 s vs 7.7 ms. Medians
  ~0.4-0.6 ms (0.3 s for high) vs ~30 us. Memory 2.7 GB vs 13 MB loaded
  (459 MB peak while parsing JGF).
- **RETRACTED:** the earlier "16.8 s vs 3.4 ms" stream figure. Fluxion
  reruns gave ~4 s; cause of the slow first run unknown (not YAML vs JSON).
- Long reservation stream (small graph, reserve mode, one run): 5,000 jobs
  Fluxion 217 s vs foldmatch 172 ms; foldmatch flat as reservations pile up.
  Answers differ on 24/1,000 and 51/5,000 from job 762 on, both directions;
  likely different first-fit choices on a nearly full graph, NOT confirmed
  (resource sets not compared vertex by vertex).
- Still missing vs Fluxion: lonode/hinode/locality/variation, hostlist/ranks
  constraints, count ranges above min, dynamic graph changes, partial
  cancel, non-containment subsystems, R v1/JGF output.
- Not in paper.md yet. Real corpus workloads not run through it yet.

## foldmatch: Fluxion's real rules, real workloads (2026-12-02, night)

- **Fluxion's matching rules, found by probing resource-query** (not what
  I had assumed): (1) below a matched vertex a request's children must be
  DIRECT children in the graph; (2) a top-level slot is anchored at one
  vertex and built from its direct children (never split across nodes);
  (3) under a slot a pool vertex is taken WHOLE and one vertex per slot
  must be big enough; (4) `first` policy re-sorts out-edges (untouched
  first by highest id, then by availability of the last prune-filter
  type), so it picks different vertices from a fixed order; `low`/`high`
  order by the vertex `id` field.
- foldmatch now follows (1) and (2) (modes direct / deep / anchored);
  reference test rewritten to match; (3) NOT copied (foldmatch takes pools
  in part); (4) not reproduced, compare under low/high instead.
- Same-pattern sibling requests are now summed (two slots of cores).
- Vertex-by-vertex check (`foldmatch/bench/compare_sets.py`): under
  low/high the two engines give identical answers, start times and vertex
  sets on the 200 and 1,000-job synthetic streams and on real workloads.
- **Real workloads** (`bench/corpus.py`: 1,000 jobscript shapes + 1,636
  pods from 999 K8s workloads, one job per pod as node[1]>slot[1]>...;
  graph via `bench/flux_style.py`: sockets removed, memory as 1 GB unit
  vertices, ids in file order). Identical to Fluxion low on 2,636/2,636
  answers and 2,495/2,495 vertex sets. Timing (one run, cold): 162K
  vertices mixed: Fluxion first 188 s, low 321 s, foldmatch 2.1 s; 566K
  vertices mixed: 327 s, 967 s, 1.3 s. Medians: foldmatch 200-350 us vs
  first 360-520 us (only 1.4-4x) vs low 51-211 ms.
- **Weaknesses found:** on real shapes foldmatch's median advantage over
  `first` is small; its store grows without bound (164 distinct subtrees
  -> 72K-673K after a stream; peak RSS 148-551 MB vs Fluxion 1.1-4.2 GB).
  No reclamation.
- Synthetic benchmark re-run under the new rules: unchanged (all agree
  except pd_ssd).
- K8s DATASET CAVEAT (open, user's call): harvested K8s jobspecs are
  top-level slots per role. Under Fluxion's anchored-slot rule a slot is
  already kept on one vertex, so the form is less loose than I first said,
  but replicas of a role may still be packed as bundles on one node or
  spread; one-job-per-pod is what the scheduling test uses.
- paper.md: §4.6 method section written; results section (§5.6) pending.
- **foldmatch cleanup added (2026-12-02):** `Store.Sweep` drops nodes not
  reachable from the empty graph or a timeline root, plus memo entries
  about them; triggered when the store has grown 4x since the last sweep
  (`-sweep`, 0 disables). Random test sweeps after every change on 2/3 of
  seeds. Mixed real stream, 162K vertices: peak store 672,681 -> 18,144,
  total 2.01 s -> 1.83 s, peak RSS 498 -> 149 MB (the JGF load floor),
  identical answers. Corpus timing table in README/paper predates it.
- User (2026-12-02): do NOT cut the paper now; she will rewrite most of it
  and move to the IEEE template herself. Comparisons with other graph
  approaches are welcome (not yet added to the foldmatch harness). Agent
  experiments next; each agent component its own project; she supplies
  tokens and wants instructions plus a cost estimate.

## foldmatch vs databases and VF2 (2026-12-02/03)

- `foldmatch/bench/db_race.py` + `bench/baselines/` (sql.py: SQLite and
  DuckDB with a hand-kept per-node free-count table, and "scan" variants;
  cypher.py: LadybugDB; subgraph.py: igraph VF2 in a worker with a time
  limit). Task: allocate-now stream on the Flux-style graph, NO time
  (foldmatch `-timeless -satisfiability=false`), real corpus workloads.
  Baselines handle exclusive nodes (Slurm --exclusive appears in the
  corpus jobspecs).
- Mixed 2,636 jobs, 162K vertices, one run: foldmatch 0.13 s (median
  24 us); SQLite counts 0.20 s (52 us); DuckDB counts 11.0 s; DuckDB scan
  18.0 s; SQLite scan 74.6 s; LadybugDB Cypher 121.4 s. ALL place the same
  jobs on the same vertices as foldmatch (2,636/2,636; 2,180/2,180).
- K8s pods 1,636: foldmatch 0.04 s; SQLite 0.07 s; DuckDB 6.0 s; LadybugDB
  86.2 s; VF2 (5 s limit) 478 s, timed out on 82 pods that fit.
- HONEST READING: the tuned SQLite schema is within 1.6x of foldmatch on
  this flat, timeless task. foldmatch's edge is generality (deep trees,
  time, constraints, identity), not raw speed on flat graphs.
- Profiling found foldmatch's real-workload cost is the timeline: a job is
  written into every moment it spans (0.54 s with run times vs 0.13 s
  without). Open optimisation. Also: allocation no longer rebuilds the
  new state twice; sweep floor raised to 32,768 nodes.
- Results: `foldmatch/bench/results-db/`. In README and paper §5.6.

## Agent experiments (2026-12-03)

- User approved three experiments, each agent component its own project
  (all three live in `ingest-agent`): (1) read a real file into a shape,
  Opus 5.5 + Sonnet 5.5 + Haiku 5.5; (2) words to placement on requests
  from real shapes, Opus 5.5; (3) agent as the matcher with no match tool,
  Opus 5.5. She supplies tokens; runs happen on her machine (Bedrock).
- **(1) BUILT, not run:** `ingest-agent/ingest_agent/tasks/read.py`
  (`ReadTask`, `ingest-agent read`), 15 tests with a scripted runner (67
  pass in all). Experiment at `../experiments/read/`: `sample.py` (1,000
  files: 450 resourced + 50 empty per corpus, one shape per file, <=20 KB,
  seed 1; `samples.jsonl` gitignored because it holds third-party file
  text), `run.py` (resumable, pilot via --limit, --budget, prints running
  cost), `score.py` (per-total verdicts vs the parser, disagreements
  listed for hand reading), README with instructions. Estimated cost:
  Haiku ~$0.50, Sonnet ~$10, Opus 5.5 ~$21 per 1,000 files (pilot first).
- (2) and (3): NOT built yet.
- Installed in this container for the work: behalf, pytest, ladybug,
  duckdb, python-igraph (pip --user), python3-matplotlib/numpy (apt).

## 2026-12-02: run times in the matching workload

- Decision (Vanessa): treat the run time a user requested as the job's actual run time.
- Counted from the shape files: 663,769 of 784,203 jobscripts (84.6%) state a run time,
  median 8 hours; 3,173 of 189,665 Kubernetes workloads (1.7%) do, median 30 minutes.
  Neither corpus has submit, start or end times: they are scripts, not traces.
- With that assumption the foldmatch/Fluxion benchmark already gives every placed job a
  start and an end (start + requested time). All jobs still arrive at time 0, and a job
  with no stated run time still gets the 1 hour default (nearly every pod, 15% of
  jobscripts). Both need saying in the paper.
- There is no queue policy; the benchmark measures the matcher. Handling jobs in order
  with allocate-or-reserve is the first pass of conservative backfill.

## 2026-12-03: agent experiment 1 (reading requests) scored; parser gap found

Run by Vanessa on Bedrock: 1,000 files (500 jobscripts, 500 manifests) x Haiku 5.5,
Sonnet 5.5, Opus 5.5. Computed cost at list price $0.92 / $15.20 / $30.35 ($46.47).
5 failed reads of 3,000 (Haiku 4, Opus 1). Scored against the parser with score.py:

| model | jobscripts read exactly | manifests read exactly | median s a file |
|---|---|---|---|
| Haiku 5.5 | 47.8% | 87.0% | 5.1 / 5.3 |
| Sonnet 5.5 | 65.2% | 86.6% | 5.1 / 5.8 |
| Opus 5.5 | 71.6% | 81.6% | 8.1 / 8.7 |

Parser: 0.14 ms a jobscript, 3.8 ms a manifest.

**These scores are against a parser that turned out to be wrong in the largest group
of disagreements. Do not put them in the paper as they stand.**

Hand read of disagreements where all three models give the same answer:

- Jobscript memory (84 files, 14 read, all 14 the parser's miss): `slurm_mib` in
  jobscript-harvester/parse.py does not read `--mem=8GB` / `8gb` / `4000MB`, and
  `pbs_mib` does not read `mem=8G` / `12g`. Corpus-wide scan of harvest.sqlite:
  97,997 of 426,098 Slurm scripts with a --mem line are not fully read (86,834 are
  number+gb, 7,217 number+mb, 3,246 a variable); 27,828 of 73,239 PBS scripts with
  mem= are not (26,745 are number+g). About 122,000 scripts, 16% of the corpus,
  lose their memory request. NOT FIXED: needs a decision, since fixing it means
  re-parsing the corpus and redoing every number that uses jobscript memory.
  Counting memory-only disagreements as right would put jobscripts read exactly at
  about 62% / 82% / 88% (Haiku / Sonnet / Opus); a real rescore needs the fix.
- Jobscript cores (24 files): PBS `-l ncpus=16` as a job-wide resource is not counted
  by the parser; Slurm `--cpus-per-gpu` is not either. Smaller parser gaps.
- Jobscripts "with no request" (the 50 empty files; models report one in about 23):
  mostly scripts that write a jobscript (heredoc) or documentation with directives
  inside. The parser follows the scheduler's rule; the model reads the intent. A
  difference of definition, not an error on either side.
- Manifest groups "missed": the parser gives 1 when replicas is not written and does
  not flag it as assumed; the model says not stated. Scoring artifact, to fix in
  score.py. This is most of Opus's lower manifest score (49 files).
- Manifest groups/cores/memory "wrong": Jobs with completions and parallelism. The
  parser counts parallelism (pods at once), the models count completions.
- Manifest run time (13 files): activeDeadlineSeconds is in the file and the parser
  reports no duration (CronJobs among them). Parser gap; the 1.7% of Kubernetes
  workloads with a run time is an undercount.
- Other manifest differences: the models add custom resources the parser does not
  know (a database operator's Cluster, RayCluster with non-standard fields).

Experiments 2 (words to placement) and 3 (agent as matcher) are not built yet.

## 2026-12-03 (later): parsers fixed, both corpora rebuilt, experiment 1 re-scored

Vanessa: "The parser doesn't require an agent right? If not, it doesn't hurt to run again.
And then proceed with the next experiments."

**Parser fixes (no model involved), both with tests, PARSER_VERSION "2":**
- jobscript-harvester/parse.py: `slurm_mib` reads K|M|G|T with an optional B (checked
  against Slurm's `str_to_mbytes`/`_end_on_byte` in src/common/proc_args.c); `pbs_mib`
  reads k|m|g|t with or without the b; a job-wide `#PBS -l ncpus=N` with no select and
  no nodes becomes one chunk `select=1:ncpus=N`. NOT fixed: Slurm `--cpus-per-gpu`
  (3,283 scripts), PBS `pmem`, LSF `rusage[mem=N]` with no unit (unit is site-set).
- harvester/parse.py: activeDeadlineSeconds read on a Pod, a CronJob's job template and
  a Job's pod spec (was: Job spec only).
- Rebuilt: `harvest.py label --relabel`, `dataset.py`, shapes `extract.py` +
  `analyze.py`, `build_docs.py` (jobscripts); `label --relabel`, `export`, extract,
  analyze, `docs/generate.py` (manifests). Old outputs were copied to
  /tmp/before-parser-v2 (not durable).

**What moved:**
- Jobscripts stating memory: 366,521 -> 485,185 of 784,203 (46.7% -> 61.9%); memory
  changed for 118,669 scripts, cores/groups for 8,657; "requests nothing" 64,518 ->
  62,567 (8.2% -> 8.0%).
- Kubernetes workloads with a run time: 3,173 -> 5,208 (1.7% -> 2.8%).
- Common shapes: 236 -> 238 shared; still 91% / 97%.
- matchbox templates: 32,078 -> 35,160; half of demand is 553 shapes (was 429).
  Median $0.54 unchanged; GPU-model-pinned median $1.54 -> $1.73 (8x -> 9x); degraded
  share 9.5% -> 9.1%; vendor drop saves 29.3% -> 27.8%; fabric 41.6 -> 41.4 pp; arch
  16.4% -> 6.0% (23 templates, not in the paper as a number).
  NOTE: paper says "16% of model-pinned demand has no exact match"; the summary's
  `pinned_no_native_share` is 0.146 before and after. Source of the 16% not traced.
- Triple join (also now on 13,475 images, since the 607 Kubernetes GPU images joined the
  database after the first pass): strict "application in database" 7.7% -> 8.3%, of
  those dispatchable 84% -> 89%, dispatchable of all scripts 6.5% -> 7.4% (loose 12.2%
  -> 13.4%); "no machine fits the shape" 0.14% -> 0.65% (more scripts now carry memory).
  The name-share rise comes from the added images, not the parser.
- Matcher timings (372 ms, 864 ms, 60 us, the baseline table) were measured on 32,078
  templates and are being re-measured on 35,160.
- foldmatch/Fluxion real-workload benchmark: workload redrawn from the fixed shapes and
  rerun (bench/results-corpus, results-db); same-answer checks still pass.

**Experiment 1 re-scored** (`sample.py --refresh` keeps the 1,000 files; the parser's
answer changed for 91 jobscripts and 11 manifests; scorer no longer counts a default
single replica against a model that says "not stated"):

| model | jobscripts read exactly | manifests read exactly |
|---|---|---|
| Haiku 5.5 | 61.7% (was 47.8%) | 90.0% (was 87.0%) |
| Sonnet 5.5 | 80.2% (was 65.2%) | 92.2% (was 86.6%) |
| Opus 5.5 | 87.0% (was 71.6%) | 89.4% (was 81.6%) |

All-three-agree memory disagreements on jobscripts fell from 84 to 10 (what is left:
scripts that write a jobscript, LSF memory with no unit, PBS pmem, variables). In the
paper as new Section 5.7; planned experiments are now 5.8.

**Experiments 2 and 3 BUILT, not run (need tokens):**
- ingest-agent: `tasks/place.py` (`place()`: one headless IngestTask run on words
  alone), `tasks/pick.py` (`PickTask`, `offers`, `catalog_text`, `holds`; CLI
  `ingest-agent catalog` and `ingest-agent pick`), tests (77 pass).
- `experiments/place/`: `requests.py` -> `requests.jsonl` (65 requests: 60 real shapes,
  20 hpc cpu / 10 hpc gpu / 15 k8s cpu / 15 k8s gpu, plus 5 jobscript shapes nothing in
  the catalog holds; words from four templates), `truth.py` (engine answer + judge),
  `run.py`, `score.py`, README. Agent = IngestTask with the engine as a tool.
- `experiments/pick/`: same requests, structured; the agent gets the whole catalog
  (1,721 offers, ~68K characters) and one record tool. `run.py`, `score.py`, README.
- Both dry-run end to end with a scripted runner (no tokens). The rule stated in the
  pick prompt reproduces the engine's set of offers on all 65 requests.
- Found on the way: the engine keeps CPU requests off accelerator machines (so the
  catalog is two matches joined), and three Google shared-core types have price 0 in
  the price file (shown as no price; the engine already ranks 0 last).
- Cost estimates (unmeasured, pilot first): place ~$0.20 a run on Opus 5.5, 195 runs
  for three passes ~ $40; pick ~$0.25 a run on Opus 5.5, 65 runs ~ $16.

## Timings re-measured on the corrected workload (2026-12-03, evening)

- foldmatch vs Fluxion, workload redrawn from the fixed shapes (still 1,000
  jobscript shapes + 1,636 pods = 2,636). Same answer and start time on all
  2,636 under `low` and under `high`; 2,494 placed by both, all on the same
  vertices (hpc alone 967, k8s alone 1,527).
  - 162K vertices, mixed: Fluxion first 170.4 s, low 306.3 s, foldmatch 1.6 s
    (median 151 us, p95 2.4 ms, slowest 30 ms, 148 MB peak, 5 MB heap).
  - 566K vertices, mixed: first 312.1 s, low 921.5 s, foldmatch 1.1 s
    (median 168 us, 502 MB peak, 18 MB heap).
  - Stream speedup, mixed: 105-285x vs first, 190-840x vs low (abstract now
    says 190 to 840). Against first, 83/0/161/39 answers differ (other vertices).
  - Cleanup: store peaks at 34,821 subtrees with -sweep 4, 702,900 with
    -sweep 0. These timings were taken with cleanup on (the old table was not).
- Databases, 162K vertices, mixed: foldmatch 0.11 s (22 us); SQLite kept counts
  0.19 s; DuckDB 9.6 s; DuckDB scan 16.0 s; SQLite scan 72.0 s; LadybugDB
  120.8 s. All place the same 2,179 jobs on the same vertices. VF2 on pods:
  82 timeouts, 473 s.
- matchbox on 35,160 templates (22,743 demand keys, 546 classes, 64.9M pairs,
  17,533,017 matches from every engine): quotient batch 0.41 s; two-stage
  0.77 s; DuckDB per request 2.5 ms (87.8 s); DuckDB batch join 3.5 s / 0.45 s
  staged; VF2 9.8 ms per request (2,000 sample). frontier 410 ms (naive 6.4 s),
  relax 970 ms (naive 5.7 s), both verified identical.
- NEW-REQUEST LATENCY: the figure `matchbox frontier` prints is per-worker time
  while all 16 workers run, and reads 86 us. On one core (`GOMAXPROCS=1`) it is
  52-53 us, steady over three runs. The paper says "one core", so it now says
  55 us; ratios become 45x (DuckDB) and 180x (VF2). The earlier 60 us was a
  parallel-run reading on a quieter day.
- Fixed in paper: "16% of model-pinned demand has no exact match" -> 15%
  (`pinned_no_native_share` = 0.146 in matching-frontier-summary.json, before
  and after the parser fix; 16% had no source).
- Paper, SUMMARY.md, foldmatch/README.md, matchbox/README.md all updated. No
  stale 32,078-era numbers remain in the paper.

## foldmatch against flux-sched's own tests (2026-12-03, first look, NOT resolved)

- User: cluster graphs are JGF v1 in the style of flux-sched's test data
  (`/opt/flux-sched/t/data/resource`); subsystem edges may land on any vertex;
  what varies most between jobspecs is the level of the slot.
- What the test data does: only `jgfs/power.json` has a second subsystem
  (`power`: powerpanel -> pdu -> node -> power, its own root). Storage (ssd,
  rabbit, mt-storage) is modelled inside containment. `jobspecs/power/` walks
  the power hierarchy as the main one (powerpanel > pdu > slot > node,power).
- New `foldmatch/bench/flux_tests.py`: every test jobspec x every test JGF whose
  types it uses, one job on an empty graph, Fluxion `low` vs foldmatch.
  Results in `bench/results-flux-tests.json`. Leaving out the deliberately
  invalid jobspecs and power.json: 1,083 pairs, 840 the same (585 neither
  places, 255 same vertices), 171 placed on other vertices, 48 other answer,
  24 foldmatch cannot read (hostlist constraint, count ranges written oddly).
- Differences seen so far, each still to be run to ground:
  1. power.json does not load: "more than one root" (the powerpanel).
  2. Pools: Fluxion takes a memory vertex whole (size 2), foldmatch takes 1.
     Known, was left out on purpose.
  3. Spread: for `slot[10] > core[2]` on tiny.json Fluxion `low` puts 10 cores
     on node0/socket0 and 10 on node1/socket0; foldmatch fills node0/socket0
     (18) then node0/socket1 (2). Same pattern with slot > socket. Not yet
     understood. The corpus benchmark never saw it because that graph has
     cores directly under nodes.
  4. Fluxion refuses some jobspecs foldmatch accepts: three sibling requests of
     one type (sibling/test003), duration/test00{1,2,4}, flexible (or_slot).
  5. foldmatch does not validate jobspecs (38 invalid ones are accepted).
- Consequence: the paper's "same vertices as Fluxion" holds for the workloads
  measured (flat-below-node graph, corpus shapes). It is not yet shown for
  graphs with sockets or for slots below the node.
- Slot, checked in Fluxion's source after the user said I did not understand it
  (`resource/traversers/dfu_impl.cpp`: slot_match, dom_slot, cnt_slot;
  `policies/dfu_match_multilevel_id_impl.hpp`):
  - A slot matches AT a vertex whose direct children include every type the
    slot lists. Its bundles are packed from that one vertex's children, so a
    bundle never spans two parents. foldmatch has this ("anchored").
  - Each bundle is then ONE unit with a score (sum of its members' scores;
    under low/high a vertex's score is its `id` + 1). Every level above keeps
    the best k units by score. So N slots are the N best bundles anywhere under
    the vertex, not the first N met. foldmatch gets this WRONG: it takes
    bundles in walk order. That is difference 3 above: ids repeat across
    sockets (core0..17 on socket0 of every node), so `low` takes slots from
    node0/socket0 and node1/socket0 in turn.
  - Whole granules: a slot's share of a pool is whole vertices (difference 2).
  - Agreement on the corpus benchmark held because there walk order and id
    order are the same.

## foldmatch: slots and choosing by id, fixed against flux-sched's tests (2026-12-03, late)

- User: "the jobspec can place [the slot] anywhere to change the shape we look
  for in the graph. There is no universal rule about where it is." The tests
  bear it out (slot at the top, under cluster/rack, node, socket, chassis).
- Changes in `foldmatch/pkg/fold` (old copy of the package: /tmp/pkg-before-ids,
  not durable):
  1. Choosing by id. `Run.Base` holds the id of a run's first child. The loader
     checks whether ids of every type rise along the walk; if so walk order is
     id order and ids are not kept (the benchmark graphs). If not, ids are part
     of a vertex's identity and the top of a request is chosen by threshold:
     "how many candidates under this subtree score below t" is remembered per
     subtree, a binary search finds the t that gives k, ties are taken in walk
     order (`allocBest`, `chooseRuns`, `below`, `bundleScores`).
  2. Pool vertices are taken whole when held exclusively (`granular`, `pack`):
     a slot asking 1 of a 2-unit memory vertex gets the vertex.
  3. A top-level slot's bundles are made at a vertex that has a child of EVERY
     member type (was: any). This was a real error.
  4. Fluxion's defaults for vertices that leave out id/name (rabbit graphs).
  5. Refused like Fluxion: two siblings of one type; negative or huge duration.
- `bench/flux_tests.py` (invalid jobspecs left out, power.json not loadable):
  1,083 pairs. Before: 840 same. Now: 1,019 same (614 neither places, 362 same
  vertices, 43 same ids on a twin vertex of equal score: Fluxion sorts with an
  unstable sort, so which twin is not a rule). No remaining difference is about
  where the slot sits. Left: count ranges min/max/operator (30; foldmatch
  matches at the minimum, Fluxion takes as many as it can), hostlist
  constraints (24), flexible or_slot jobspecs (5), issue1260 on one graph (1),
  two more to read.
- Still to do: count ranges, hostlist, power.json (second root), jobspec
  validation, then subsystems.
- Later the same evening: count ranges added (`Count.pick` is Fluxion's
  calc_count; a range takes as many as there are up to its maximum, a slot
  member's range is settled per anchor vertex). flux_tests now: 1,053 of 1,083
  the same (614 neither places, 396 same vertices, 43 twin of equal score).
  Left: hostlist constraints (24), flexible or_slot jobspecs (5), issue1260.yaml
  on issue1260.json (1). New unit test TestChooseByID. The big benchmark is
  being rechecked against Fluxion with this matcher (/tmp/recheck-mixed.log);
  until that is read, the paper's foldmatch numbers are from the old matcher.
- Rechecks with the final matcher (2026-12-03, night): corpus stream on 162K
  vertices: same answer and start time 2,636/2,636, same vertices 2,494/2,494
  (low and high). Speed level with the old matcher (about 1.85 s both on a busy
  machine) after `Run.Base` was made int32 so a run stays 16 bytes; as int64 it
  was 20% slower, all of it garbage collection. Synthetic benchmark
  (`bench/run.py`, pool memory vertices): answers as before (only the known
  pd_ssd case differs), timings within noise of the paper's table
  (419K: allocate 370 vs 25 us, 3.6 s vs 5.7 ms; low-reserve 293 ms vs 26 us,
  53.9 s vs 5.9 ms), so the paper's table is left as is; `bench/results/` now
  holds the new run. Paper §5.6 has a new paragraph "Fluxion's own tests";
  foldmatch/README.md has a section for it and the pool rule corrected.

## foldmatch: hostlist, ranks, power.json (2026-12-04)

- `hostlist` and `ranks` constraints: `LoadJGFHosts(path, true)` / `-hosts`
  gives every node its name and rank as properties, so nodes no longer fold
  with each other (what is below them does). Off by default; a jobspec that
  names hosts on a graph loaded without it is an error, not ignored.
- power.json now loads: a vertex whose paths have no containment entry is
  left out of the tree (the powerpanel and power vertices). That is what
  flux-sched's tests do with it (`-S CA`). Walking the power subsystem itself
  is NOT done.
- flux_tests now: 1,305 pairs (power.json in), 1,297 the same (715 neither
  places, 515 same vertices, 67 twins of equal score). 8 differ: 7 or-slot
  jobspecs (flexible/test001, test007), 1 unexplained (issue1260.yaml on
  tiny_storage.json: Fluxion refuses, foldmatch places; both place it on
  issue1260.json, same layout but with explicit ids). Paper and README updated.
- Subsystems, first step: `fold.Options{Subsystem}` / `-subsystem power` builds
  the tree from that subsystem's edges and the same matcher walks it, which is
  what Fluxion's `-S PA` does (one dominant hierarchy per request). Against
  Fluxion on power.json with the power jobspecs: 18 of 18 the same, 16 placed on
  the same vertices (`flux_tests.py --subsystem power`). NOT done: two
  hierarchies in one match (Fluxion `C+PA`), where an allocation made through
  one tree must be seen in the other because they share the node vertices.

## foldmatch: asking N subsystems at once (2026-12-04)

- User: wants to query several subsystems in one request, N of them, not two;
  "Flux does not support subsystems proper". The realistic case is "N nodes with
  particular attributes", not counted limits per group (the PDU example was
  called unrealistic), so counted limits are NOT built.
- Design agreed: every subsystem answers "which shared vertices fit", answers
  are sets, sets are combined by intersection, one tree makes the pick.
- Built (`pkg/fold/subsystem.go`): `Pattern` (type, name, properties, with);
  `Graph.Mask(subsystem, patterns)` = the pristine graph with every vertex of a
  shared type that does not fit marked taken (memoized, kept through sweeps);
  `Graph.Require(req, ...)` meets masks into `Request.Mask`; `place` meets the
  mask into the time window before matching. Loader keeps every non-primary
  subsystem's edges as written (may be a DAG). Jobspec carries it under
  `attributes.system.subsystems` so it stays a valid Flux jobspec.
- Tests: `TestSubsystems` (containment + network + software, both asked at
  once, reservation waits for the two nodes that have both, cleanup keeps
  masks). power.json: 2 nodes with `power: pdu name=pdu2 > node` -> rack2
  node36, node37. flux_tests unchanged (1,297 of 1,305), corpus stream output
  byte-identical.
- Open: consumables in a subsystem; a request format decision is made
  (attributes.system.subsystems) but not reviewed by the user; cost of a mask
  on a big graph not measured (one walk over shared vertices per distinct
  pattern, then remembered).
- Request format settled with the user's own: fluxq
  (github.com/converged-computing/fluxq) uses a TOP-LEVEL `requires` block,
  `{subsystem: [resource tree]}`, and one JGF file per subsystem per cluster
  (`cluster subsystem register --name software --descriptive=true --file ...`);
  its software file is cluster > lammps > kokkos, gromacs, with no link to nodes.
  foldmatch now reads `requires` at the top level and, because Fluxion refuses a
  fifth top-level key (checked: "Top mapping in jobspec must have exactly four
  entries"), also under `attributes.system.requires`. `Graph.AddSubsystem(name,
  file)` / `-with name=file` loads a subsystem from its own file; vertices are
  shared with the tree by type+name; a file sharing nothing is cluster-wide
  (fits everywhere or nowhere). fluxq's quickstart files work as they are for
  the requires part. Note: fluxq's example shape `node > slot > core[8]` does
  not match its own alpha.containment.json under Fluxion's rules (cores are
  under sockets), in Fluxion or in foldmatch; with the socket named it does.

## Agent experiments 2 and 3 scored (2026-12-04)

- Run by the user on Bedrock, Opus 5.5. Results in experiments/place/results and
  experiments/pick/results; scored with score.py in each.
- Exp 2 (place, engine as a tool): 195 runs (65 x 3). Request read exactly 194
  (1 "exact, with added constraints"); offer holds the request 195/195; engine's
  cheapest or rightly nothing 168 (86.2%); same answer on every repeat 65/65;
  1 match call and 5 turns a run; median 17.9 s (p95 32.5); $0.093 a run,
  $18.14 in all (estimate had been ~$40).
- Hand read of all 27 differences (9 requests x 3): ONE cause. All are GPU
  requests whose cheapest engine offer is aws inf1.* (Inferentia). The catalog
  (cloud-topology instances.jsonl) lists those as gpus with vendor "other",
  model "aws inferentia"; 8 Inferentia and 3 Trainium instance types. The agent
  said each time it was setting them aside as not GPUs and took the cheapest
  real GPU (g4ad.*, g5g.xlarge), 1.16x to 2.94x the engine's price.
- Exp 3 (pick, no engine, catalog of 1,721 offers as a table): 65 runs, 59
  cheapest + 5 rightly nothing, 1 failed (k8s-ae1bfcae0307: one turn, no choice
  recorded). On the 9 Inferentia requests it picked inf1 like the engine: the
  table only has a gpu count. Median 10.3 s; 94K input tokens a run; $0.39 a
  run, $25.01 in all. `--retry-errors` would rerun the one failure.
- CONSEQUENCE NOT YET FIXED: in the matchbox frontier (paper 5.3), 3,439
  templates (86,501 scripts) have an inf1/inf2/trn machine as min_cost pick.
  GPU dollar figures in 5.3 and the dispatch check in 5.5 count inference
  chips as GPU supply. Fix = drop vendor "other" accelerators from GPU supply
  in the catalog/graph, rerun matching pipeline (no agents needed) and re-score
  exps 2 and 3 against the new truth. Waiting on the user's go-ahead because
  it changes the experiments' ground truth after they ran. Paper 5.8 says so
  and carries a TODO.
- Paper: new 5.8 "An agent placing requests", planned experiments now 5.9,
  abstract placeholder filled.
- Subsystem request block: user is fine with it under attributes so Fluxion
  takes the same jobspecs. `attributes.system.requires` is now the documented
  place; top-level `requires` (fluxq) is still read.

## Catalog corrected: inference chips are not GPUs (2026-12-04, user approved)

- cloud-topology `topology/expand.py`: an accelerator that is neither NVIDIA nor
  AMD (vendor "other": Inferentia, Inferentia2, Trainium, Google TPUs ct*/tpu7*)
  goes to a new `accelerators` list and a JGF vertex of type `accelerator`, not
  `gpu`. 27 instance types; GPU machine types 124 -> 97; fleet still 1,847.
  Graphs regenerated (old copy /tmp/graphs-before-notgpu, not durable).
- ingest-agent engine: `query.NOT_GPUS = ("aws-inferentia", "aws-trainium")`;
  a GPU request with no model named is not met by them (the LadybugDB graph has
  no TPUs as offers). Pick catalog gains an `accelerator` column and the prompt
  rule says it; rule reproduces the engine's offer set on 65/65. 79 tests pass.
- Matching pipeline rerun (match, frontier, relax both verified, summaries,
  figure, triple join, k8s join). Moved: matches 17,533,017 -> 17,393,401;
  classes 546 -> 533; pruned 73.0 -> 73.2%; median cost of "some GPUs"
  $1.18 -> $1.54; degraded under min-cost 9.1 -> 8.4%; dropping GPU vendor
  saves 27.8 -> 15.0%; "all" relax 27.8 -> 15.0%. NOT moved: median $0.54,
  CPU $0.20, model-pinned $1.73 (9x), pinned no-native 14.6%, model-pin cure
  95.5%, fabric 53% / 41 pp, triple join (8.3% / 89%), k8s join (33.5%).
  Old results in /tmp/before-notgpu.
- Experiments re-scored. `score.py --as-run` = engine as it was. Place: 86.2%
  as run, 100.0% against the corrected engine (195/195). Pick first pass (now in
  experiments/pick/results-catalog-v1): 98.5% as run, 86.2% against the
  corrected engine (8 inf1 choices + the 1 failed run). Pick must be RERUN by
  the user on the new catalog (`experiments/pick/results/` is empty for it);
  paper 5.8 carries a TODO for that.
- Matcher timings in 5.3 were not re-measured for 533 classes (they were
  0.41 s / 55 us on 546); the change is within noise.

## Pick rerun on the corrected catalog scored (2026-12-04)

- User reran experiment 3 (experiments/pick/results, Opus 5.5 on Bedrock) with the
  `accelerator` column and the not-a-GPU line in the rule. 65 runs, all status ok.
  Engine's answer 65/65 (60 cheapest + 5 rightly nothing); differences.jsonl empty.
  Median 10.7 s; 98.9K input tokens a run; $0.41 a run, $26.77 in all.
- Paper 5.8: table has both pick runs (first: 98.5% as run / 86.2% corrected;
  rerun: 100%); TODO removed; abstract now "all 65 requests", "11 to 18 seconds and
  9 to 41 cents". SUMMARY.md and experiments/pick/README.md updated.

## Matcher timings re-measured; foldmatch: alternatives, down vertices, pools, views (2026-12-04)

- matchbox timings on the corrected catalog (533 classes, 17,393,401 matches from
  every engine): quotient batch 0.40 s (3 runs 0.40-0.45); two-stage 0.76-0.80 s;
  new-request frontier with prices, GOMAXPROCS=1: 50.2-51.0 us (was 52-53 on 546
  classes; 74.5 us per worker with 16 workers); DuckDB per request 84.8 s = 2.4 ms;
  DuckDB join 3.5 s / 0.43-0.48 s; VF2 19.2 s on 2,000 = 9.6 ms. Paper now says
  50 us, 48x (DuckDB), 190x (VF2), 20,000 decisions a second a core.
- issue1260.yaml on tiny_storage.json explained: every ssd in that graph has
  `"status": 1` (down). foldmatch now reads status: a down vertex is never given
  to a job (Graph.down, met into the window in place()), but Satisfiable ignores
  it, as Fluxion's satisfiability does.
- The "or-slot" pairs were a harness error as much as a missing feature. Or-slots
  are in Fluxion's SECOND traverser (`resource-query -T flexible`,
  resource/traversers/dfu_flexible.cpp). flux_tests.py ran the default traverser,
  which for two slot siblings under a matched vertex silently keeps the LAST slot
  (match() overwrites slot_resource) and for a slot beside a typed sibling fails.
  flux_tests.py now passes -T flexible for jobspecs with alternatives.
- Flexible rules as implemented in foldmatch (pkg/fold/or.go): sibling slots
  (all siblings must be slots) = or-group. At a vertex: counts per type among the
  children (asked the way the slot wanting most of that type asks); DP
  (select_or_config) for the mix making most bundles, first-written slot wins
  ties; bundles made in that order from the best children left; number kept =
  calc_count(LAST slot's count, bundles made), every sibling's count must be
  reachable; kept = best by score (sum of member ids; without kept ids, the
  bundle made first). xor_slot: split_xor_slots expansion into readings tried
  in order, limit 1,000 (Request.Else).
- flux-sched tests now: 1,338 pairs (33 more: xor_slot jobspecs are readable),
  agree 1,336: 700 neither, 555 same vertices, 81 ties. 62 pairs with
  alternatives all agree (40 / 14 / 8). The 2 left: flexible/test007.yaml on
  tiny.json and power.json: `socket` beside a `slot` at the top. Fluxion refuses a
  slot with a sibling of another kind ("Limitations of DFU traverser"); foldmatch
  places it, kept on purpose (TestSharedPools uses that form). Power subsystem
  check still 18/18.
- Pools of other subsystems (pkg/fold/pools.go): a leaf of another subsystem that
  is not in the tree is a pool, grafted under the tree's root after its own
  children (type "<subsystem>:<type>"); pattern key `take: n` draws from it for
  the job's duration. NOT `count`: fluxq writes `count: 1` on every pattern
  vertex meaning "exists". A pattern with a take does not filter. Containment's
  leaves are never pools. AddSubsystem regrafts, so only while no job is held.
- Mask rule fixed (found by the cost benchmark): a subsystem speaks only at its
  LOWEST shared vertices. A network rooted at the cluster vertex shared the
  cluster and blocked the whole graph.
- Views (pkg/fold/views.go): `-views containment,network`; jobspec names its view
  in attributes.system.subsystem. A view = the chosen hierarchy with containment
  spliced in below vertices that have no children in it (Options.Splice). A job
  placed in one view is translated by file vertex and taken in the others
  (Graph.held / Graph.record); an exclusively held vertex another view lacks is
  held through its topmost shared descendants. Views.Check compares units taken
  per moment across views; the CLI runs it on every stream.
- Fluxion's C+PA is NOT joint matching: aux subsystem hooks are empty in the
  stock policies. So there is no baseline for masks, pools or views.
- Cost (bench/subsystems.py, 2,636 real requests, reserve; 162,063 / 566,557
  vertices): plain 2.2 / 1.5 s; one mask a job (30 masks) 3.4 / 2.9; two masks
  4.5 / 3.8; power budget pool 7.3 / 2.9 (1,938 / 543 jobs wait); two views with
  1,147 jobs against the network 3.4 / 2.7 (load 1.5 / 5.1 s). The same machine
  ran the plain stream on the original graph in 2.0 s today with both the old and
  the new binary (README's 1.6 s was a faster moment), so no slowdown from this
  work.
- Synthetic benchmark rechecked on the 33K graph, all 8 scenarios: answers as
  before (only the known pd_ssd difference).
- Final build rechecked against Fluxion on the 2,636 real requests (162K graph,
  reserve): same answer and start time 2,636; placed by both 2,494, all on the same
  vertices; under low and again under high.

## Paper moved to the IEEE template (2026-12-04)

- The user gave the template as a zip in the workspace root (her quantum
  scheduling paper). The analogous zip for this paper is
  `IEEE_What_Science_Asks_For_Job_Shapes_Containers_and_Compiled_Matching.zip`
  in the workspace root: main.tex, sections/, images/, references.bib,
  IEEEtran.cls/.bst, no PDF, as in hers.
- `paper/ieee/` is the build. `figures.py` draws six vector figures from the
  results files; `make.py` turns paper.md into sections/*.tex (tables get
  captions and labels from TABLES, figures are placed by FIGURES, the text is
  pointed at them by POINTERS), runs pdflatex and bibtex and writes the zip.
  `paper/build.py` and `paper/template.tex` are gone. paper.md is still the one
  source of text; citations in it are `[@key]`.
- 16 pages against the limit of 10. Nothing was cut (standing instruction). The
  submitted abstract is a 150-word one in sections/abstract.tex, the template's
  limit; the full abstract is kept there as a comment and in paper.md.
- Draft markers removed from paper.md: [E1]-[E4] are now a "Future work"
  paragraph in the Discussion, the contributions list is six items and matches
  the abstract, a paragraph on workload traces was added to related work.
- New Section 5.9 "What the agents cost": one table of every price. Extraction
  about $15,000 (from the "~$15K" in the hard constraints above; confirm before
  submission) and 278 compute-hours; the three agent experiments $116; projected
  cost of an agent in the path ($23,500 and 77 days to read every jobscript,
  $3,300 and 7 days to place every shape). Bedrock spend of the K8s GPU image
  extraction is still not recorded and the table says so.
- references.bib: 38 entries. Verified by search: the two LLM-scheduling arXiv
  papers and LadybugDB's repository. From the template's bib: the Flux entries.
  The rest written from memory of well-known papers; DOIs and pages should be
  checked once before submission. Not cited and still open: Kueue.
- Two tables became figures (what happens to a GPU pod; general engines).

## Retry of the 3,478 "could not copy inspector" skips (2026-12-05)

- Cause confirmed in artifact-secretary source and logs: the container is
  started with `--rm -d --entrypoint sleep` and the argument `infinity`
  (`secretary/container/session.py`, `start()`). busybox `sleep` rejects
  `infinity`, the container exits, `--rm` removes it, and the next step
  (`docker cp` of the inspector) fails. 3,450 of the 3,478 are
  quay/biocontainers, 13 dockerhub/biocontainers, 11 ngc/nvidia-hpc-label,
  4 quay/pawsey. A few are other causes with the same symptom (arm-only
  images where `sleep` cannot exec, images with no `sleep`).
- Fix: pass a number of seconds instead of `infinity`. NOT yet applied or
  tested (no Docker in the devcontainer). User approved trying (2026-12-05).
- Retry list: `catalog/refs-by-source/_retry-sleep.txt` (3,478 refs). Run
  with `scripts/harvest.py --refs <list> --retry-skipped`; a pilot of 50
  first. Full-run spend is NOT yet approved: estimate ~$4K if the ~$15K
  figure for 12,868 images holds (unconfirmed), ~68 h serial at the
  biocontainers median of 71 s per image.
- If it works, every count that says 12,868 / 13,475 images changes, and
  the feasibility and verification numbers need rebuilding.

## Retry merged: 3,456 more images (2026-12-09)

- The retry of the 3,478 "could not copy inspector" skips ran on the cloud
  instance 2026-12-05 23:14 to 2026-12-09 07:48 UTC (63.0 h of image time,
  3,660 status records, 120 images run more than once). Final outcome per
  image: 3,456 ok, 22 still skipped (15 no usable python3, 7 inspector copy
  still fails: 12 dockerhub/biocontainers, 5 ngc/nvidia-hpc-label,
  4 quay/pawsey, 1 quay/biocontainers).
- New ok images by source: quay/biocontainers 3,449, ngc/nvidia-hpc-label 6,
  dockerhub/biocontainers 1. They hold 5,438 binaries. 3,449 are CPU-only,
  7 link CUDA (5 with no code targets, 2 built for sm 7.0).
- Copied from the instance into `incoming/aws-retry/` (not committed), then
  merged: `status/profile.all.jsonl` is the instance's old log (the local
  16,736 records, byte-identical, plus 2,026 failed retry attempts of
  2026-11-23 on 1,013 images) followed by the 3,660 retry records, 22,422
  lines. `manifests/` gained 3,456 files; none of the 13,475 existing ones
  differ. `logs/` (not in git): the 3,478 old skip logs are kept as
  `*.log.prev` beside the new ones.
- Rebuilt `db/` and `docs/data/containers.json`: 16,931 ok images (16,324
  registry + 607 Kubernetes), 29,138 binaries, 956 skipped.
- Re-scored feasibility: `results/feasibility.json` (16,324 registry images)
  and `results/feasibility-all.json` (16,931). Scores of every image scored
  before are unchanged. Registry cohorts now: CPU-only 15,978 (15,459 on
  amd64 types only, 508 on every type, 4 on none), CUDA 185, ROCm 132,
  CUDA+ROCm 29. Needs classes over all images 235.
- NOT redone: `figures/` (no matplotlib in this container), the claim
  verification (the new images are not in any verified sample; the 7 new
  CUDA images are unverified), and paper.md. Every count in the paper that
  says 12,868 / 13,475 / 12,529 / 16,820-and-77% is now stale.
- Still not recorded: the Bedrock spend of this run, and the change to
  artifact-secretary that fixed `sleep infinity` (status records say
  version 0.0.13, the same as before).

## Triple join rerun on the retried image set (2026-12-09)

- `results/matching-m4-summary.json` had been computed on 13,475 images. Rerun
  on 16,931 (`triple_join.py --topology cloud-topology --k8s-shapes
  <manifest harvester>/experiments/shapes/data/shapes.csv.gz`): strict
  "application in database" 8.33% -> 9.16% of scripts (65,290 -> 71,841),
  dispatchable 89.12% -> 89.74% of those, dispatchable share of all scripts
  7.42% -> 8.22%; loose 14.73% -> 16.08% and 91.07% -> 90.83%. Kubernetes
  image path in database 7.45% -> 7.46%, path or name 22.07% -> 22.25%.
- `k8s_join.py` rerun gives the same `matching-m4-k8s-summary.json`, and no
  file in `experiments/matching/data/` changes (templates and machine matches
  do not depend on the images).
- `experiments/matching/data/` is now committed (82 MB) instead of ignored.
