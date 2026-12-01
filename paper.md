# What Science Asks For: Job Shapes, Containers and Compiled Matching Across HPC and Cloud

*Working title, changed 2026-11-30 from "Manifests as Predictions: Graded Compatibility for Dispatching Scientific Containers Across Clouds".*

**Authors:** Vanessa Sochat (LLNL), [TBD]

**Status:** working draft. Experiments marked [E1]–[E4] are planned; all other
numbers are measured and current as of November 2026. Claim verification
(Section 5.2, all three strata) and the demand-side frontier study
(Section 5.3) are complete.

## Abstract

*Draft for the ISC submission, rewritten 2026-11-30 around three datasets.
The previous container-only abstract is in git history. Items marked [TBD]
wait on experiments that are not finished.*

Scheduling research rarely knows what people actually ask for. We release
three open datasets that say so, and use them to study how scientific
workloads can be matched to hardware across HPC and cloud. The first is
784,203 batch jobscripts from 48.6K public repositories and six
schedulers. The second is 189,665 Kubernetes workloads from 8.9K
repositories. The third is a database of binary-level manifests for 12,868
scientific container images, extracted by a language model agent and
checked by re-inspection (1.9% of 5,975 GPU claims refuted). We write
every request in one form, a Flux jobspec, and find that the two
communities ask for the same things in different amounts: 236 shared
shapes hold 91% of batch requests and 97% of Kubernetes requests, yet 54%
of Kubernetes workloads request nothing and 30% ask for less than one
core. Joining all three against 1,847 instance types on two clouds, the
shape of a request almost never prevents placement; the container does.
Only 7.7% of jobscripts name an application with a pre-built container,
and of those 84% can be dispatched today. Because demand is this
concentrated, matching can be compiled: grouping requests and machines
that no predicate can tell apart turns ecosystem-scale matching into a
lookup, answering a new request with a full priced frontier in 60
microseconds, 40× faster per request than a columnar database and 150×
faster than subgraph isomorphism. We extend the idea from flat instance
types to deep hardware topologies and compare against the Fluxion graph
scheduler [TBD], and measure where a language model agent helps (turning
a request in words into a shape) and where it must stay out of the way
[TBD]. All datasets, tools and benchmarks are public.

## 1. Introduction

A scheduler that spans many clusters or clouds has to answer a question that
single-cluster schedulers rarely ask: can this work run *there* at all, and if
so, how well? Within one cluster the question is settled by construction; the
site built its images against its own hardware. Across sites it is open, and
the information needed to answer it is not where schedulers look. A container
registry will say that an image is `linux/amd64`. It will not say that the
binaries inside carry GPU code only for architectures NVIDIA shipped before
2022, that they link Open MPI and would use EFA if present, or that the glibc
inside sets a floor on what can be composed into the container later.

These facts live in the binaries, and until recently extracting them at
ecosystem scale was not practical: images are large, layouts are idiosyncratic,
and deciding which of the thousands of files in an image *is* the application
takes judgment. Language model agents make the extraction tractable. We used
one (artifact-secretary, driving standard inspection tools inside sealed
containers) to profile 12,868 images drawn from 16,820 references across nine
public registry namespaces, at a median cost of 64 seconds of agent time per
image and 278 compute-hours in total.

That cost is also the paper's central design constraint. An agent that takes a
minute to think cannot sit in a dispatch loop that must answer in
milliseconds; a single such agent saturates below 0.02 jobs per second. So we
take the opposite position from recent work that puts a model in the
scheduler: agents belong at the edges, turning unstructured reality into
structured facts offline, repairing and enriching those facts nearline, and
advising on exceptions asynchronously. Dispatch itself is a lookup.

The second idea organizing this paper is that **a manifest is a set of
predictions**. "This binary needs an sm_70 through sm_90 NVIDIA device" is a
claim the world can check at two costs: cheaply, by reopening the image and
reading the same binary with independent tooling; and at full strength, by
launching on a given instance type and observing the predicted tier. We do
the first at scale in this paper (Section 5.2) and reserve launches for what
only they can measure — the throughput of degraded modes [E2]. This turns
validation of agent-derived data, usually an awkward afterthought, into the
paper's experimental engine, and it turns the deployed system into a
self-calibrating predictor, because every dispatch outcome scores a
prediction.

We make four contributions:

1. **An open database** of binary-level manifests for 12,868 scientific
   container images, with a validation taxonomy that separates what an agent
   *measured*, what it *selected*, and what it *inferred*, and a failure
   taxonomy from profiling 16.8K references.
2. **A feasibility study** of this ecosystem against a real two-cloud topology
   of 1,847 instance types, quantifying placement debt by cohort, hardware
   generation, and vendor — and, on the demand side, a priced study of
   784,203 HPC jobscripts from 48.6K repositories matched against the same
   fleet, measuring what specificity costs in dollars.
3. **A dispatch architecture** that compiles both sides into equivalence
   classes and a memoized matrix of graded verdicts, reducing placement to a
   hash lookup plus a policy choice on a cost/urgency curve, with a graph
   search strategy (templates, pruning, residual traversal) that avoids the
   scaling limits of per-request graph matching.
4. **Validation by claim verification**: a static audit that re-opens a
   stratified sample of images and checks every checkable manifest claim
   against the binaries, yielding per-claim error rates, a taxonomy of the
   failure modes (tag drift, linkage confusion, summarization), and the
   finding that the manifests are precise but deliberately low-recall —
   plus planned launches that calibrate the graded verdicts [E2–E3].

We scope this paper to the cloud case: the request is a container to run, the
targets are Kubernetes clusters built from cloud instance types we have quota
for. Section 6 discusses the general case, where a request is an intent ("run
LAMMPS") that may resolve to existing software on a site rather than an image.

## 2. Background and Related Work

**Multi-cluster and cloud scheduling.** Sky computing and SkyPilot dispatch
work across clouds using instance catalogs: what a cloud offers and at what
price. Our work is complementary and sits one level deeper: catalogs describe
the infrastructure side, and we add the application side at binary resolution,
so that feasibility is computed rather than assumed. Flux Framework and its
scheduler Fluxion model resources as graphs and match jobspecs against them by
traversal. We start from that style of thinking but do not adopt per-request
graph traversal, which does not scale to graphs the size of two public clouds;
Section 4.5 describes how we compile most of the problem away first.

**Container introspection and compatibility.** Image scanners (for
vulnerabilities, SBOMs) enumerate packages but stop short of linking binary
capabilities to hardware. Compatibility specifications such as compspec and
the OCI image-compatibility working group define vocabularies for declaring
what an image needs; our manifests can be seen as a way to *derive* such
declarations from the binaries when nobody wrote them, which in public
registries is nearly always.

**Agents for systems tasks.** A growing literature places language models
inside systems loops, including scheduling. Our measurements argue for the
opposite decomposition on latency grounds, while still using agents heavily:
of the six stages in our pipeline, five involve agents and none is on the
dispatch path.

**Ecosystem studies.** Prior work has characterized container ecosystems
through Dockerfiles, package manifests, and build reproducibility
[CITE: prior ecosystem thread, including our own]. We differ in studying
*pre-built* images as they exist in registries, through their binaries, and in
auditing the extracted claims against those binaries.

## 3. A Database of Container Manifests

### 3.1 Collection

We enumerated nine public namespaces oriented toward HPC and scientific
computing (quay.io and Docker Hub biocontainers, Intel, E4S, ROCm, AMD
Infinity Hub, Pawsey, and two NVIDIA NGC groups), taking one tag per
repository: 16,820 references. For each, the profiling agent pulls the image,
starts it sealed (no network, capabilities dropped), copies an inspection
toolkit inside, and explores: it finds candidate application binaries, reads
their ELF structure, dynamic dependencies, rpaths, and embedded strings, and
writes a manifest recording the application artifacts, what they link against
(GPU runtime, MPI flavor, fabric libraries), their provenance (compiler, build
system, evidence), and the image platform (OS, libc flavor and version).

The run completed 12,868 manifests (77% of references). The remainder is
itself informative. 3,478 skips shared one cause we initially misread as an
environment problem: the harness held containers open with `sleep infinity`,
busybox's sleep does not accept `infinity`, and 2016–2017-era biocontainers
are built on a busybox base, so their containers died before inspection and
the tooling reported a misleading error. A further 178 references refused
anonymous pulls, 71 ship no amd64 variant, and 52 images cannot host the
inspector at all. We report this taxonomy because robustness of containerized
introspection is a result: naive assumptions about what a container can do
(sleep, run a shell, host a Python) fail on a measurable fraction of the real
ecosystem, concentrated in its oldest and most minimal images.

### 3.2 What a manifest claims, and how much to trust it

The fields of a manifest are not one kind of claim, and they should not be
validated one way. We distinguish three tiers:

- **Measured** fields transcribe tool output: dynamic dependencies, rpaths,
  interpreter, libc version, OS release. The tools are ground truth; the only
  error is transcription. These validate deterministically, by re-running the
  same inspection and diffing.
- **Selected** fields record judgment about scope: which of the thousands of
  ELF files are "the application," what it is called, how variants group.
  Tools cannot answer this; it is why an agent is involved at all. Errors of
  *recall* (a missed binary) leave no trace in the manifest, so validation
  requires independently enumerating every executable in a sample of images
  and checking the agent's selection against the full inventory.
- **Inferred** fields interpret evidence: compiler family, build system,
  "this is CUDA-accelerated," the agent's own confidence. Every tool call can
  be real and the inference still wrong.

In our data, 98.6% of artifacts carry "high" confidence, so confidence alone
is nearly uninformative; the meaningful calibration question is the error rate
*within* high-confidence claims, per tier. Section 5.2 answers it for the
measured tier by re-inspecting a stratified sample of images and checking
every checkable claim against the binaries: 97.3% of CPU-only images and
83.4% of GPU-linked images verify completely clean, 1.9% of individual GPU
claims are refuted, and nearly all refutations decompose into four systematic
causes rather than invented facts. We already have one small concrete example
of a selected-tier defect: free-text architecture values ("noarch (Java
bytecode); JVM is amd64/x86-64") that required normalization before matching,
and that inflated the count of distinct requirement signatures threefold
until cleaned.

### 3.3 The ecosystem at a glance

The 12,868 images divide into a large homogeneous majority and a small
heterogeneous minority, and the split is exactly the split between where the
container abstraction holds and where it leaks. 12,529 images (97%) link no
GPU runtime and no MPI: single-tool bioinformatics builds, overwhelmingly
Debian (glibc 2.36 and 2.28 account for 91%). The minority links CUDA (178),
ROCm (132), both (29), and MPI (528, almost all Open MPI); 57 images link
libfabric or verbs, and exactly one references EFA. Observed glibc spans 2.17 through 2.43,
a decade of ABI surface. GCC dominates provenance (9,458 images), with the
long tail (clang, Intel, ROCm/HIP toolchains, Go, Rust) concentrated in the
accelerated minority.

## 4. From Manifests to Dispatch

### 4.1 Overview

The architecture has a fast path and three slow loops. The fast path is a
lookup: an image resolves to a *needs class*, the needs class indexes a row of
precomputed verdicts against *capability classes* of instance types, and a
policy picks a point on the resulting curve. The slow loops are where agents
live: ingest (profiling images into manifests), compilation and enrichment
(normalizing both sides into classes, mapping product names to device
architectures), and reconciliation (triaging mispredictions, filling unknown
verdicts, tracking drift). Nothing on the fast path waits for a model.

### 4.2 Compiling needs

A deterministic normalizer reduces a manifest to a requirement vector:
instruction set, GPU stack and its code targets (sm values recovered from
fatbin evidence; gfx ISAs for ROCm), MPI flavor, fabric linkage, and the
toolchain surface (glibc, C++ runtime, OS family). Hashing the vector yields
the needs class. Across all 12,868 images there are only 145 needs classes,
because the ecosystem is stamped from molds: bioconda builds share a handful
of toolchains, and GPU images cluster around a few CUDA release lines. Agents
enter only at the ragged edge, when a field does not normalize or evidence is
missing (155 of 339 accelerated images carried no recoverable code targets at
extraction; the verification pass of Section 5.2 re-inspects those binaries
and recovers full fatbin target lists and PTX presence where the image is
still obtainable, and the scorer uses measured lists in place of claimed ones
wherever they exist).

The toolchain surface deserves a note, because it looks like it should not
matter: the container brings its own libc, so why record it? It matters
because images are composed with host-side and deploy-time components. GPU
container runtimes inject driver userspace libraries into the container; the
Flux Operator injects a Flux installation into pods at startup so that
arbitrary images can join a Flux cluster. Injected components are built
somewhere else, against some toolchain, and they must run against the image's
libc and C++ runtime: inject a Flux built on a newer glibc or GCC runtime than
the image carries and it fails to start. So the manifest's platform and
provenance fields are not interior detail; they are the contract for anything
the orchestration layer wants to add to the container on the fly, and
Kubernetes-era deployment adds things constantly.

### 4.3 Compiling capabilities

The infrastructure side comes from cloud-topology, a catalog of the machine
types our accounts can actually request: 1,244 AWS types and 603 Google Cloud
types, with architecture, accelerator models and counts, and network
capability (EFA support on AWS) per type, plus zone and quota data. A
normalizer maps these to capability vectors, folding product names to device
architectures (H100 → sm 9.0, L4 → sm 8.9, Radeon Pro V520 → gfx1011). The
1,847 types collapse to 27 capability classes. This mapping is agent-assisted
in the same offline way as needs compilation: when a new SKU appears, an agent
proposes the catalog entry with evidence, and review accepts it.

### 4.4 The verdict matrix: graded, not boolean

A needs class against a capability class yields a verdict *vector*, one entry
per dimension, each graded on an ordered ladder rather than pass/fail:

- **GPU code path:** native SASS match; same-major forward compatibility
  (sm_80 code on an sm_86 device); PTX JIT on a newer architecture (works only
  if PTX is embedded, with startup cost and possible performance loss); CPU
  fallback where the image ships CPU variants; fail.
- **Fabric:** native EFA through libfabric; TCP fallback (runs, scales
  worse); fail only where a binary hard-requires a fabric device at startup.
- **Instruction set:** native; emulation (an order of magnitude slower, which
  is still sometimes the right answer for a short job); fail.
- **Composition:** the image's toolchain surface versus what deploy-time
  injection requires (Section 4.2): compatible, marginal, incompatible.

Each entry carries provenance and confidence, and **unknown is a first-class
verdict** with explicit optimistic and strict bounds, never a guess. The
collapse to a scalar happens last: each degraded mode has an estimated
throughput multiplier, so a row reads as expected performance per instance
class. Multipliers come from three sources in increasing cost: mechanism
knowledge encoded once (CUDA compatibility rules, emulation overheads),
measurement [E2], and agent investigation of residual odd cells.

A job's options are therefore a curve: the fraction of the fleet available at
each minimum acceptable performance level, priced. Dispatch is choosing a
point on that curve given cost and urgency: an urgent job pays for the native
corner; a patient one rides the cheap degraded edge; a risk-tolerant one
gambles on an unknown-leaning cell. We believe this frontier, not a feasible
set, is the right object for a hyper-scheduler to reason about, and the right
interface between it and site-level schedulers.

### 4.5 Searching efficiently

Matching a request against a resource graph by traversal, in the style of
Fluxion, is exact and expressive, but it is work per request and it scales
with graph size; two clouds of instance types across regions and zones, times
thousands of images, is far past where per-request traversal is comfortable.
Our approach is to compile most of the problem away before any search runs,
in three steps.

First, **canonicalization**: both sides collapse into equivalence classes
(145 × 27 here), and the full verdict matrix is a few thousand memoized
cells. The lookup is constant time, and the matrix only changes when a class
appears or a fact changes, not per request.

Second, **templates**: most requests are instances of a few shapes, because
the needs classes themselves are few. A template is a partially evaluated
query: with the needs class fixed, everything static is resolved at compile
time, and what remains at dispatch is a small residual query over the only
live inputs, price, quota, and current load.

Third, **pruning**: hard impossibilities never enter the search. An
amd64-only image prunes every ARM class; a CDNA ROCm image prunes both clouds
outright (Section 5); within what remains, capability classes dominated by a
cheaper equivalent for this needs class are dropped.

What is left after these steps is a small subgraph, and it is only there that
graph search proper needs to run: placing a multi-node job within a zone,
reasoning about network adjacency, packing against quota. A Fluxion-style
traversal is a good residual solver at that scale. The design point is that
graph matching is the last resort, not the front door, and the compile
pipeline is what lets the front door answer in microseconds.

We implemented the matching stage as *matchbox*, an open-source Go library
and CLI with pluggable matcher, grader, and policy interfaces. Its
baseline matcher is two-stage: local per-resource predicates vectorized
over all instances (prune), then an exact embedding of the request's
per-node tree into the instance's containment subtree, with slots packed
as virtual bundles in the Flux sense (verify). On the full demand-side
workload of Section 5.3 — 32,078 request templates against 1,847 instance
types, 59.2 million pairs — the prefilter eliminates 73.1% of pairs and
the exact stage overturns zero survivors, because cloud instance trees are
one level deep and local predicates decide everything; that flatness of
the supply side is itself a finding, and the exact stage earns its keep
only when supply graphs gain depth (racks, zones, on-prem topologies).

The production engine goes one step further, and the step is the whole
compile-first thesis in miniature. Every predicate and every grading rule
reads only a few fields from each side. Two instance types that agree on
those fields are *indistinguishable*: no request can ever tell them
apart, so they can only differ in price — and every dispatch policy
breaks ties by price, so the cheapest one can answer for the whole group.
The same holds on the demand side: two requests with the same floors and
signature get identical verdicts everywhere. So the matching relation
collapses, exactly and provably, onto a quotient: equivalence classes of
machines times equivalence classes of requests. matchbox computes on the
quotient and fans answers back out to the members. The fleet of 1,847
instance types collapses to 546 classes; the 32,078 request shapes
collapse to 20,456 keys. Work stops scaling with the size of either side
and scales with the number of *genuinely different* cases instead. A
welcome side effect: growing the fleet by adding regions and zones
duplicates machine types, which adds class members, not classes — so
dispatch latency stays flat while the graph multiplies. Correctness is
not taken on faith: a `-verify` mode re-runs the naive per-pair engine
and requires exact agreement, and the registered matchers (quotient,
two-stage, exhaustive) are raced against each other on every benchmark.

Fast compared to what? To answer that, we wired two established engines
into the same matcher interface and made them solve the identical
problem, under the rule that every matcher must return exactly the same
answers (the benchmark fails loudly if any two disagree — which also
cross-checks our code against implementations that share nothing with
it). The first baseline is a relational database: DuckDB, with the match
relation written as SQL over instance and GPU-child tables. The second is
subgraph isomorphism, the formalism behind traversal-style matchers:
each request–machine pair becomes a labelled-star embedding problem
solved by VF2 (igraph's C implementation). Porting the problem to a
subgraph solver is itself revealing. Everything countable has to be
expanded into vertices, and everything ordered — capability floors,
architecture wildcards, memory amounts — has to be pre-resolved into
labels, because isomorphism can only test labels for equality. And VF2
cannot refuse a request that is one core too big in reasonable time: all
the core vertices look alike, so it retries every ordering of them, and
refusal time grows factorially (34 seconds to refuse an 11-core request
on a 10-core machine, measured). It needs the label-counting shortcut
that stronger solvers build in before it can run at all. Section 5.3
reports the measured gaps.

### 4.6 Where the agents are

To make the division of labor explicit, the life of one container
(`nvcr.io/hpc/lammps:patch_15Jun2023`, CUDA with SASS for sm 6.0–9.0, Open
MPI, no hard fabric requirement):

| Stage | Timescale | Agent role |
|---|---|---|
| 0. Ingest: image → manifest | minutes, once per digest | the instrument: explores, selects, infers |
| 1. Compile needs → class | milliseconds | repairs the normalizer's edge cases |
| 2. Compile topology → classes | on fleet change | maps product names to architectures, watches for new SKUs |
| 3. Fill verdict matrix | memoized | resolves `unknown` cells by re-inspection or micro-launch |
| 4. Dispatch: lookup + policy | microseconds | **none** |
| 5. Reconcile outcomes | minutes, nearline | triages mispredictions, routes fixes to the right stage |
| 6. Exceptions | asynchronous | advises (e.g., "a rebuild targeting sm_90 unlocks 38 classes"); never holds the dispatch lock |

Stage 5 is what makes the system self-calibrating: every launch outcome
scores a stage-0 prediction, and the running mis-dispatch rate *is* the
measured prediction error of the manifests.

## 5. Evaluation

### 5.1 Placement debt, measured (current results)

We scored every image against every instance type — 12,868 × 1,847 — and
asked a strict question each time: does this binary carry code that this
machine can run as-is? The scorer plays fair in both directions. It uses
the measured code-target lists from Section 5.2 for the 841 verified
images, because the manifests' own lists are summaries. It lets "noarch"
artifacts (scripts and bytecode) run on any CPU. It lets 32-bit x86 run on
amd64 machines. And it treats a missing fast network as a slowdown, never
as a rejection.

| Cohort | n | Median % of fleet | Median % of GPU types |
|---|---|---|---|
| CPU-only | 12,529 | 74.3% | — |
| CUDA | 178 | 3.4% | 50.0% |
| ROCm | 132 | 0.0% | 0.0% |
| CUDA+ROCm | 29 | 4.5% | 67.7% |

Using measured code targets instead of claimed ones moved the numbers in
both directions, and each move teaches something. The CUDA number went up:
the median image now reaches half the GPU types, up from 40%, because
binaries carry code for more GPU generations than their manifests bother
to name. The ROCm number fell to zero: 94 of the 132 ROCm images (71%)
cannot land anywhere at all. Before, an image with an unreadable target
list got the benefit of the doubt on any AMD device. Measurement removed
the doubt, and the benefit went with it.

Three findings stand out. First, a quarter of the fleet is ARM machines,
and an amd64-only binary cannot land on any of them. That missing quarter
is the measured price of not building multi-arch images. Second, among
CUDA images whose code targets we can read (now 89% of the cohort, up from
54% before verification), 23% carry no code for sm 9.0 or newer — the
H100 class of GPU that clouds now buy. The supposed escape hatch is PTX,
an intermediate form that the driver can re-compile for a newer GPU at
startup. Now that we measure PTX instead of assuming it, the escape hatch
turns out to be nearly a myth: exactly 3 of 339 accelerated images are
saved by it. Third, ROCm images carry code for AMD's data-center GPUs
(gfx942, gfx908, gfx906), but the only AMD GPU for rent on either cloud
is a workstation part from a different family. AMD-targeted HPC containers
have almost nowhere to land on AWS or Google Cloud. Anyone planning cloud
burst capacity for an AMD-based site should know this before they need it.

![Feasibility of the ecosystem across the fleet. (a) Share of each cohort's
images that can land on at least a given fraction of all 1,847 instance
types: the cpu-only cliff at 74% is the ARM share of the fleet, and the
accelerated cohorts live below 5% of the total fleet. (b) The accelerated
cohorts against the 92 GPU-bearing types: ROCm images are gone by 6%, CUDA
images hold above 90% of GPU types until the sm 9.0 generation boundary
cuts the cohort to about a quarter, and images that ship both stacks fare
best.](figures/feasibility_ccdf.png)

The compression that Section 4.5 relies on is also an empirical result: 145
needs classes and 27 capability classes, from 12,868 images and 1,847 types
(the count rose from 114 when measured target lists replaced claimed ones —
truth is slightly more diverse than summaries).

**What each field is worth, without launching anything.** Because the
scorer is cheap, we can ask: if we blind it to one manifest field, how many
of the 23.8 million image-by-machine decisions flip? Hiding the CPU
architecture flips 24% of all decisions and touches 95% of images — it is
the field that protects everyone, by keeping amd64-only binaries off the
ARM quarter of the fleet. Hiding GPU linkage flips only 1.9% of decisions,
but it ruins all 339 accelerated images, wrongly admitting each to about
three quarters of the fleet. Hiding the GPU code targets flips the fewest
decisions (5,026), but each one lands on a GPU machine — about 18 of the
92 GPU types per affected image — and those are the expensive mistakes,
because GPU machines cost ten times what CPU machines do. So each field
matters to a different group, and the costly errors sit exactly where
registry metadata says the least.
What launches add to this picture [E3] is ground truth about which side of
each flip was correct.

### 5.2 Verifying the manifests' claims

The first question anyone asks about agent-extracted data is: did the
agent make things up? We answer it the direct way. We re-open the image,
find each claimed binary, and check every claim we can check, using
independent tools and never running anything (`docker create` and `cp` to
pull files out, then `readelf`, `file`, and fatbin parsing). This checks
that the file exists, its CPU architecture, the libraries it links, its
GPU and MPI linkage, its search paths, and the GPU code baked inside it.

The results, by stratum. CPU-only images: 97.3% verify completely clean.
MPI-linked images (20 sampled across MPI flavors): all 20 clean — 287
claims, zero wrong. Every claimed MPI library is there, linked exactly as
recorded. GPU-linked images are the hard case: of 339 sampled (325 still
pullable), 271 (83.4%) are completely clean, and of 5,975 individual
claims, 113 (1.9%) are refuted. Those 113 are the interesting part,
because they are not random. Almost all of them come from four causes:

1. **The image moved, not the agent.** All 51 "file does not exist"
   failures are on rolling tags like `:latest`, where the image was
   rebuilt after we profiled it and the install paths changed. On pinned
   tags, zero claimed files are missing. The fix is free: record digests,
   not tags.
2. **One library mix-up, 32 times.** Every refuted GPU-library claim is
   the same mistake: listing `libcublasLt` as a direct dependency when it
   is actually loaded indirectly. The library is present in every affected
   image. Nothing about placement changes.
3. **Two names for the same thing.** 384 claims say "rpath" where the
   binary actually uses RUNPATH, the modern default for the same job. The
   paths themselves are correct, so we count these as swapped, not wrong.
4. **Scripts called binaries.** 21 architecture claims point at Python or
   shell launcher scripts and call them amd64. A script runs anywhere, so
   the truth is less restrictive than the claim — an error in the safe
   direction.

Take those out, and the genuinely wrong facts on pinned tags come to about
8 claims out of 5,975 — 0.13%.

The other side of the coin is what the manifests leave out. Where we can
read a binary's full list of GPU code targets, 62% of the manifests' lists
name only part of it: the binary carries code for five to twelve GPU
generations, and the manifest names one or two, usually the newest. In
every case we could check, the named targets are really there. So the
agent summarizes; it does not invent. That gives a simple rule for anyone
using this data: trust what a manifest names, never assume its lists are
complete, and use measured lists where they exist — which is exactly what
our scorer does.

### 5.3 The demand side: what specificity costs

Containers show what software needs. To see what people *ask for*, we join
a second dataset: 784,203 HPC jobscripts from 48,601 public repositories,
across six schedulers, each reduced to a canonical resource-request tree
(RFC 14 jobspec semantics). The deduplication is dramatic: 784K scripts
collapse into 32,078 distinct request shapes, and the 429 most common
shapes cover half of all repository-weighted demand. The single biggest
shape is the request that asks for nothing specific — some cores on some
node — from 15.4K repositories. Asking for nothing specific is the most
common request in public computational science. We treat unstated counts
as flexible (they fit anywhere and waste nothing), never as unknowns.

We matched every request shape against the two-cloud fleet (Section 4.5)
and priced every match with the November 2026 on-demand snapshot (96.6% of
the fleet priced). This is the first dollar-denominated picture of what
being specific costs:

- The median request costs **$0.54 per performance-adjusted node-hour** to
  satisfy under a cheapest-choice policy, and 9.5% of demand runs in some
  degraded mode (shared CPU threads, slower networking) even under the
  cheapest choice.
- Being specific is expensive. The median cost is **$0.20 for CPU-only
  requests, $1.18 for requests that ask for some GPUs, and $1.54 for
  requests that pin an exact GPU model** — an 8× jump from "some cores"
  to "this exact chip."
- Pinning a model sometimes cannot be honored at all: **16% of
  model-pinned demand has no exactly-matching instance anywhere in the
  1,847-type fleet.** The stranded pins tell two stories: chips the
  clouds no longer rent (K80, P100, P4 — pins outliving the hardware),
  and the A10G-class family (compute capability 8.6), which the
  harvested AWS catalog lacks entirely; in both cases a
  newer-than-requested GPU is the only option. Where an exact match does
  exist, it costs a **median 3.7× more** than the cheapest machine that
  is just as capable.

The frontier is what makes these statements possible. "No exact match
exists" and "an exact match exists at 3.7× the price" are different points
on the same curve; a yes/no matcher would collapse them into the same
answer. The degraded-mode multipliers are still estimates until [E2], but
the dollar findings above compare exact-match choices and do not depend on
them.

**What each pin costs, one at a time.** Because requests are structured,
we can drop one constraint at a time and measure what comes back —
machines, exact-match options, and dollars (`matchbox relax`, 864 ms
for all 32,078 shapes). Each dropped constraint tells a different story:

![What you get back when you drop one constraint from a request.
(a) Median savings per performance-hour. (b) Median percentage points of
the 1,847-type fleet regained. Dropping the exact GPU model saves no money
under a cheapest-choice policy — but it is the pin that decides whether an
exact match exists at all.](figures/relaxation_bars.png)

- **Dropping the exact GPU model saves no money at the median (0%), but it
  un-strands demand.** Of the model-pinned demand that has no exact match
  anywhere in the fleet, dropping the pin cures 95%. The pin's cost is not
  dollars; it is the difference between "native" and "nothing."
- **Dropping the GPU vendor saves 29% of the bill.** Vendor loyalty, not
  the model pin, is where the money is: once any capable accelerator with
  enough devices qualifies, the cheapest choice gets 29% cheaper at the
  median (10% of repository-weighted demand is affected).
- **A hard fabric requirement is the single most expensive constraint:
  dropping it saves 53% of the bill and regains 42 percentage points of
  the fleet.** Machines with EFA-class networking are rare (Google Cloud's
  catalog records none), so requiring the fabric shrinks the world more
  than any other single word in a jobscript. Very few scripts say it
  (0.1% of demand) — the ones that do pay heavily.
- **Pinning a CPU architecture is almost unheard of in jobscripts** (23
  shapes), unlike in container images, where the binary pins it for you.
  That asymmetry is the point of joining the two datasets: scripts
  under-specify exactly the things binaries hard-code.

**How fast the compiled path is.** All of the numbers above come out of
the quotient engine of Section 4.5, and its speed is itself a result,
because speed is the architecture's promise. Scoring and pricing all
32,078 request shapes against the full fleet takes 372 ms; the
constraint-dropping sweep (six scenarios per request) takes 864 ms; both
outputs are verified identical to the one-pair-at-a-time engine, which
takes 5.9 and 5.6 seconds. The number that matters for dispatch: a
request the system has *never seen* gets its complete priced frontier —
graded against all 546 machine classes, curve built, three policies
chosen — in about **60 microseconds on one core**. That is roughly
16,000 brand-new dispatch decisions per second per core, before any
caching, on a fleet spanning two clouds. The agent that produced the
facts needs a minute per image; the lookup that spends them needs
microseconds. That gap is the paper's argument in one measurement.

The baselines of Section 4.5 put those numbers in company. Every engine
below returns the identical 15,939,260 matches; only the time differs:

| Engine | One new request | All 32,078 requests |
|---|---|---|
| quotient (ours) | **60 µs, priced frontier** | **0.36 s** |
| two-stage per-instance (ours) | ~31 µs, match only | 1.0 s |
| DuckDB, query per request | 2.4 ms, match only | 77.5 s |
| DuckDB, one batch join | — | 3.1 s (0.47 s hand-tuned) |
| VF2 subgraph isomorphism | 9.4 ms, match only | (projected ~5 min) |

Two honest observations. A columnar database handed the *whole batch* at
once, plus the sensible hand optimization, lands within a factor of two
of our batch time — but that optimization is precisely the quotient idea
rediscovered in SQL (precompute the GPU-eligibility sums once per
distinct constraint combination), and the join only answers yes/no; it
does not grade, price, or pick. And per request — the number dispatch
lives on — the database is 40× slower than our complete priced answer,
and the subgraph solver 150× slower, both while doing strictly less
work. The subgraph route also required us to hand it the counting
shortcut it lacks (Section 4.5); general graph matching is not just
slower here, it is the wrong shape for the problem. That is the point of
Section 4.5 stated with measurements: traversal and general solvers
belong *after* compilation, on the small residual problems, not in front
of every request.

### 5.4 HPC and Kubernetes: the same shapes, in different amounts

Our third dataset is the cloud-native side of demand: 189,665 workloads
from 142,215 Kubernetes manifest files in 8,896 public repositories,
covering 25 kinds of workload, from plain Deployments and Jobs to MPIJob,
PyTorchJob, RayCluster, JobSet and the Flux MiniCluster. We collected them
with the same harvester as the jobscripts and wrote every workload in the
same form: a request tree, where a pod plays the part a node or a PBS
chunk plays in a batch script. That lets us put a Slurm script and a
Deployment side by side and ask whether the two communities want the same
things.

The first difference is whether they ask at all. **54% of Kubernetes
workloads request no resources**, against 8% of jobscripts. A batch
scheduler makes you say what you need; Kubernetes lets you say nothing and
take what is left. The second difference is size. **30% of Kubernetes
workloads ask for less than one core**, something a batch script cannot
even write down. Half of the Kubernetes workloads that ask for anything
want one pod with at most one core; only 11% of jobscripts are that small.
Jobscripts spread across 3 to 64 cores and ask for a GPU much more often
(38% against 13%). The kinds built for training and MPI look like HPC
again: 72% of PyTorchJobs and 58% of MPIJobs ask for GPUs.

Now the similarity. Compare the two at the level of totals (how many
groups, cores and GPUs), leave out the task count that Kubernetes rarely
states, and round a part-core up to one core. Then **236 shapes appear in
both datasets, and they hold 91% of the jobscripts and 97% of the
Kubernetes workloads that ask for anything**. Almost nothing either
community asks for is foreign to the other. What differs is how often:
only 31% of the two distributions line up one to one (Jensen-Shannon
divergence 0.48 bits, where 0 is identical and 1 is no overlap). Both are
concentrated: 26 shapes cover 80% of jobscripts and 11 cover 80% of
Kubernetes workloads.

This is the result the matching design rests on. One small set of request
templates serves both worlds; only the weights change with the source.

### 5.5 The triple join: can today's demand be dispatched?

The three datasets meet in one question. Take a real jobscript. Does it
name an application we hold a pre-built container for? If so, is there a
cloud machine that fits both the shape the script asks for and the
hardware the container needs? We join by name (a program or module in the
script against a container's name or its application binaries) and then
by machine (the instance types matchbox says fit the shape, crossed with
the instance types the container's manifest allows). Names are messy, so
we give two bounds: a strict one that only trusts programs started through
a launcher such as `srun` and loaded modules, and a loose one that also
reads other commands in the script.

- **Most scripts do not name a packaged application.** Under the strict
  bound, 49% name nothing we can identify, and 26% run their own code on a
  general runtime such as Python. Only **7.7% name an application in the
  database** (13.8% under the loose bound). 5.5% already call a container
  runtime themselves.
- **The applications we are missing are the licensed ones.** 18% of
  scripts name something specific that is not in the database, and the
  list is led by Amber, VASP and Gurobi: software nobody is allowed to
  publish an image of.
- **When the container exists, the chain mostly holds.** Of the 60,711
  scripts that name a database application, **84% can be dispatched
  today**: a machine exists that fits the shape and runs the container.
- **When it breaks, the container breaks it, not the shape.** For 10% the
  script asks for a GPU but the only containers that fit are CPU builds,
  so the job would run and leave the GPU idle. For 5% no machine on either
  cloud can run the container at all. The shape is the problem for 0.1%.

Put together, between 6.5% (strict) and 12.2% (loose) of all public
jobscripts could be sent to a cloud today with no person in the loop. The
shape is almost never what stops a job. What stops it is that there is no
container, or the container was built for other hardware.

The Kubernetes side tells the same story from the other direction.
Kubernetes workloads name an image in 92% of cases, but **only 0.27% name
an image we hold a manifest for**. The scientific registries and the
images people run on Kubernetes are almost separate worlds.

### 5.6 Planned experiments

- **[E1] Selected-tier recall.** The claim verification of Section 5.2 audits
  precision; recall (did the agent find all the application binaries?)
  requires independently enumerating every executable in a sample of images
  and checking the agent's selections against the full inventory.
- **[E2] Calibrating the ladders.** For pairs that run degraded (PTX JIT, TCP
  fallback, emulation), measure achieved throughput against native pairs and
  compare with the mechanism-predicted multipliers.
- **[E3] What each field buys, grounded.** Section 5.1 already measures how
  many decisions flip when a field is masked; launches on sampled flipped
  pairs determine which side of each flip was right, converting flip counts
  into true mis-dispatch rates per field.
- **[E4] Dispatch latency and the agent boundary.** Partially done: the
  compiled path is measured against a relational engine and a subgraph
  solver on identical workloads (Section 5.3). What remains is (a) an
  agent-in-the-loop dispatch baseline and (b) behavior under sustained
  request rates rather than single-shot latency.

## 6. Discussion

**Scope, and the general ingest.** We assumed the request names a container.
In the system we are building toward, ingest is an intent, often written in
plain language: "run LAMMPS at this scale by Friday." That request may resolve
to a container (profile it if unseen, then proceed as here), but it may
equally resolve to software that already exists on some site, in which case
the thing to match is the site's software subsystem, not an image. The
architecture extends naturally: intents compile to the same requirement
vectors, software subsystems are another capability source beside instance
catalogs, and the agent's translation of intent to structured request is one
more offline compile step. We scoped this paper to the container-on-Kubernetes
case to keep claims testable, and we flag the general case as the setting
where the agent-as-translator becomes essential rather than convenient.

**Limitations.** One tag per repository understates per-repository variety,
and recording tags rather than digests lets rolling images drift out from
under their manifests — the single largest source of refuted claims in
Section 5.2, and the first thing we would change in a future extraction.
Requirement extraction is incomplete where evidence is missing (no recoverable
code targets for 46% of accelerated images at extraction time, reduced to 17%
after the verification pass measured targets directly), which we handle as
bounded unknowns
rather than guesses, but bounds are only as useful as they are tight. The
manifests' deliberate low recall means absence of a claim is never evidence
of absence, which constrains every downstream consumer. The degradation
multipliers are estimates until [E2] lands, though the dollar-gradient
findings of Section 5.3 compare native rungs and do not depend on them.
The jobscript corpus is public GitHub, which over-represents tutorial and
template scripts and under-represents closed industrial workloads. Quota and
spot dynamics are joined at dispatch but not modeled in this paper. And our
two clouds are a sample of the hyper-scheduler's world; on-prem sites bring
subsystems (fabrics, filesystems, licensed software) this topology does not
exercise.

**The invitation.** The database, the dashboard, the manifest schema, and the
scoring tools are public. A site can score its own capability vector against
the ecosystem and see what it can host and why images fall out; a registry can
profile its catalog and publish manifests; both grow the instrument. The
interesting version of this work is the one where the predictions and their
scoreboards accumulate across many hands.

## 7. Conclusion

Binary-level manifests turn container compatibility from folklore into
predictions, and predictions into a scheduling instrument. The scientific
container ecosystem, measured this way, is already carrying placement debt,
invisible at the registry level and sharp at the binary level; the demand
side, measured from 784K jobscripts, shows what that debt costs in dollars
and how much of it comes from specificity that the fleet cannot natively
satisfy at any price. Auditing the agent-extracted facts against the
binaries shows they can be trusted the way a careful summary can: what they
name is there, what they omit must be measured, and what they get wrong is
mostly the world moving underneath a mutable tag. A hyper-scheduler can
spend these facts in microseconds if they are compiled into graded verdicts
ahead of time, and language model agents are the right tool for
manufacturing and maintaining the facts, precisely because they are the
wrong tool for the dispatch loop itself.

## Acknowledgments

[TBD]

## References

Confirmed (format for the venue later):

- Z. Yang, Z. Wu, M. Luo, W.-L. Chiang, R. Bhardwaj, W. Kwon, S. Zhuang,
  F. S. Luan, G. Mittal, S. Shenker, I. Stoica. "SkyPilot: An Intercloud
  Broker for Sky Computing." NSDI 2023.
- I. Stoica, S. Shenker. "From Cloud Computing to Sky Computing." HotOS 2021.
- D. H. Ahn, J. Garlick, M. Grondona, D. Lipari, B. Springmeyer,
  M. Schulz. "Flux: A Next-Generation Resource Management Framework for
  Large HPC Centers." ICPP Workshops 2014.
- D. H. Ahn et al. "Flux: Overcoming Scheduling Challenges for Exascale
  Workflows." Future Generation Computer Systems, 2020.
- B. Burns, B. Grant, D. Oppenheimer, E. Brewer, J. Wilkes. "Borg, Omega,
  and Kubernetes." CACM 59(5), 2016.
- F. da Veiga Leprevost et al. "BioContainers: an open-source and
  community-driven framework for software standardization." Bioinformatics
  33(16), 2017.
- V. Sochat, A. Culquicondor, A. Ojea, D. Milroy. "The Flux Operator."
  F1000Research, 2024.
- NVIDIA. "CUDA Compatibility." Developer documentation (SASS/PTX
  compatibility rules). https://docs.nvidia.com/deploy/cuda-compatibility/
- OCI Image Compatibility Working Group.
  https://github.com/opencontainers/wg-image-compatibility
- compspec. https://github.com/compspec
- artifact-secretary.
  https://github.com/converged-computing/artifact-secretary
- cloud-topology. https://github.com/converged-computing/cloud-topology

To add (verify exact citations before submission):

- [TODO] The author's prior container-ecosystem analysis paper (which one —
  needed for Section 2 "including our own").
- [TODO] E4S reference (paper or URL).
- [TODO] 2–3 representative "LLM/agent inside the scheduler or systems loop"
  papers to contrast with in Sections 1–2.
- [TODO] A container introspection / SBOM-scanner citation (e.g., Syft or an
  academic scanner study) for Section 2.
- [TODO] Kueue, or whichever Kubernetes batch layer we name when the
  Kubernetes scoping is made concrete in Section 6.
