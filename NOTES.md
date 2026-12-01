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
