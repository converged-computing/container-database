# Census: what people run, and how

This counts what the two request datasets say about the software people run and the
way they start it. Everything is read from files we already hold, with fixed rules.
No model is used and nothing is downloaded.

```bash
python3 experiments/census/census.py               # about 1 minute on 16 cores
python3 experiments/census/census.py --samples 20  # also prints matches to check by eye
```

Results are in `results/jobscripts.json` and `results/kubernetes.json`. Every table
below is a cut of those two files.

**Two ways to count.** A few repositories hold thousands of near-copies of one script,
so we give two numbers: the share of scripts, and the share of repositories that have
at least one such script. Where they disagree, the repository share is the safer one.

## Jobscripts

784,203 scripts (one per script and scheduler) from 48,647 repositories.

### What they run

The four groups of Section 5.5, by the same rule (`triple_join.py`): look only at
programs started through a launcher and at loaded modules.

| A script... | Scripts | Repositories |
|---|---|---|
| names nothing we can identify | 48.5% | 60.0% |
| names only a general runtime (Python, a compiler, MPI, CUDA, a container runtime) | 25.9% | 37.8% |
| names something that is not in the container database | 17.2% | 29.1% |
| names an application in the container database | 8.3% | 14.8% |

Looking at every command in the script, not only launched ones:

| The script calls | Scripts | Repositories |
|---|---|---|
| Python (`python`, `python3`, `torchrun`, `accelerate`, `jupyter`, `uv`) | 46.5% | 59.0% |
| R | 2.2% | 3.9% |
| MATLAB | 0.9% | 1.9% |
| Julia | 1.0% | 1.8% |
| Java | 0.6% | 1.6% |

For 39.3% of scripts (48.4% of repositories) Python is the only program we can
identify. Of the scripts that ask for a GPU, 62.3% call Python.

Programs started through a launcher, by repositories (shell tools left out):
`python` 5,355, `apptainer` 704, `torchrun` 690, `singularity` 604, `ray` 374,
`julia` 198, `gmx_mpi` 196, `accelerate` 192, `lmp` 174, `pw.x` 156, `vasp_std` 154,
`uv` 147, `shifter` 127, `a.out` 120, `rscript` 99.

Applications named (launched program or module, runtimes and libraries left out), by
repositories: samtools 1,040, pytorch 670, nextflow 490, fastqc 414, bwa 397,
bcftools 390, bedtools 329, gromacs 313, tensorflow 242, bowtie2 237, star 227,
ffmpeg 220, gatk 215, picard 213, lammps (`lmp` 174, `lammps` 155), vasp (`vasp` 160,
`vasp_std` 156), quantum espresso (`pw.x` 156).

Modules loaded, by repositories: python 6,367, cuda 6,228, gcc 4,356, openmpi 2,603,
anaconda3 2,177, singularity 1,377, intel 1,350, cudnn 1,040, samtools 1,033,
cmake 998, anaconda 955, conda 950, matlab 799, apptainer 706, pytorch 670.

| Module family | Scripts | Repositories |
|---|---|---|
| Compiler: GCC | 9.2% | 10.3% |
| Compiler: Intel | 3.5% | 3.9% |
| Compiler: PGI / NVIDIA HPC | 0.3% | 0.8% |
| MPI: Open MPI | 4.5% | 5.5% |
| MPI: Intel MPI | 0.7% | 1.4% |
| MPI: Cray MPICH | 0.6% | 0.6% |
| CUDA | 8.4% | 13.7% |
| ROCm | 0.2% | 0.6% |

**Licensed software.** 4.6% of scripts and 2.9% of repositories name a program
nobody may publish an image of (strict rule; 5.2% and 3.8% reading every command).
The order depends on how you count:

| Product | Scripts | Repositories |
|---|---|---|
| MATLAB | 7,034 | 824 |
| VASP | 2,763 | 235 |
| Amber | 20,061 | 109 |
| Gaussian | 277 | 107 |
| Gurobi | 2,474 | 99 |
| ORCA | 1,177 | 84 |
| Ansys | 95 | 48 |
| Abaqus | 819 | 42 |

Amber leads by scripts only because a few repositories hold thousands of Amber
scripts. By repositories MATLAB and VASP lead.

### How they run it

| | Scripts | Repositories |
|---|---|---|
| Sets a time limit (median 8 hours; middle half 2 to 24 hours) | 84.6% | 78.7% |
| Loads a module | 44.4% | 52.1% |
| Activates conda or a Python venv (conda 26.7%, venv 9.1%) | 35.6% | 44.1% |
| Asks for a GPU | 34.7% | 46.2% |
| Uses a parallel launcher | 17.9% | 34.3% |
| Sets `OMP_NUM_THREADS` | 11.6% | 17.7% |
| Is a job array | 8.9% | 17.5% |
| Calls a container runtime | 5.4% | 13.3% |
| Calls a workflow tool | 1.3% | 7.1% |

Launcher, share of scripts, by scheduler:

| Launcher | All | Slurm | PBS | LSF | Flux | Cobalt |
|---|---|---|---|---|---|---|
| none | 82.1% | 81.3% | 84.0% | 90.7% | 73.8% | 50.2% |
| `srun` | 11.7% | 14.4% | 0.1% | 0.2% | 0.7% | 0.2% |
| `mpirun` | 4.9% | 3.9% | 10.9% | 1.9% | 0.8% | 18.0% |
| `mpiexec` | 1.0% | 0.5% | 3.5% | 0.8% | 0.1% | 6.6% |
| `aprun` | 0.3% | 0.0% | 1.6% | 0.1% | 0.0% | 26.1% |
| `jsrun` | 0.2% | 0.0% | 0.0% | 5.1% | 0.2% | 0.4% |
| `flux run` and friends | 0.1% | 0.0% | 0.0% | 0.0% | 25.4% | 0.1% |

Of GPU scripts, 18.2% use a launcher. Of scripts that call Python, 14.5% do.

Container runtime called (scripts; repositories): Singularity 2.8%; 7.0%. Apptainer
2.1%; 4.2%. Docker 0.2%; 1.8%. A Slurm or Shifter option (`--container-image`,
`#SBATCH --image`) 0.3%; 1.4%. Enroot, Shifter, Podman, Charliecloud, Sarus and
udocker are each under 0.4% of repositories. What people do with Singularity or
Apptainer is `exec` (35,718 scripts), far ahead of `run` (5,022), `pull` (1,301) and
`build` (1,260).

Workflow tools (repositories): Snakemake 978, Nextflow 849, GNU parallel 756, Ray 739,
Dask 113, ipyparallel 84.

`OMP_NUM_THREADS` is set to 1 in 37,252 scripts, to a larger number in 26,635, and to
a variable (most often `$SLURM_CPUS_PER_TASK`) in 25,975.

### By when the repository was last pushed

Share of repositories with at least one such script.

| Last push | Repositories | GPU | Python | conda or venv | Module | Launcher | Container | Array | Licensed |
|---|---|---|---|---|---|---|---|---|---|
| 2019 or earlier | 2,351 | 9.3% | 29.8% | 10.0% | 44.3% | 35.5% | 2.7% | 7.1% | 4.3% |
| 2020-2021 | 2,139 | 19.5% | 41.1% | 24.3% | 50.3% | 33.2% | 9.4% | 10.1% | 4.5% |
| 2022-2023 | 4,309 | 36.4% | 53.8% | 36.6% | 52.2% | 32.2% | 10.3% | 12.3% | 3.2% |
| 2024 | 5,470 | 42.9% | 55.0% | 42.3% | 55.4% | 34.0% | 10.6% | 14.5% | 3.0% |
| 2025 | 9,709 | 51.3% | 60.1% | 49.0% | 56.1% | 35.4% | 13.2% | 16.1% | 2.8% |
| 2026 | 24,490 | 52.4% | 64.7% | 48.9% | 50.6% | 34.3% | 15.7% | 21.1% | 2.7% |

### Baseline: schedulers, directives and shapes

| Scheduler | Scripts | Share | Repositories | Share |
|---|---|---|---|---|
| Slurm | 633,600 | 80.8% | 41,680 | 85.7% |
| PBS | 113,759 | 14.5% | 7,584 | 15.6% |
| LSF | 33,737 | 4.3% | 2,539 | 5.2% |
| Flux | 1,369 | 0.2% | 78 | 0.2% |
| OAR | 901 | 0.1% | 200 | 0.4% |
| Cobalt | 837 | 0.1% | 77 | 0.2% |

A repository can use more than one scheduler, so the repository shares add to more
than 100%.

The most common directive options, with the share of that scheduler's scripts that
use each (the 20 most common per scheduler, with repository shares, are in
`baseline.top_directive_options`):

| Scheduler | Options |
|---|---|
| Slurm | `--time` 86.5%, `--job-name` 79.9%, `--output` 79.0%, `--cpus-per-task` 64.2%, `--partition` 63.8%, `--nodes` 55.6%, `--mem` 53.6%, `--error` 50.3%, `--ntasks` 41.6%, `--account` 34.4%, `--gres` 27.8%, `--mail-type` 26.0%, `--ntasks-per-node` 24.0%, `--mail-user` 23.6%, `--qos` 14.1%, `--mem-per-cpu` 10.6%, `--array` 9.7%, `--constraint` 7.0%, `--exclusive` 6.1%, `--chdir` 5.6% |
| PBS | `-l` 91.3%, `-N` 77.4%, `-o` 52.7%, `-q` 43.2%, `-m` 42.5%, `-e` 42.5%, `-M` 40.1%, `-j` 32.4%, `-r` 21.2%, `-A` 20.0%, `-S` 8.7%, `-P` 8.3%, `-V` 7.3%, `-k` 4.0%, `-J` 3.9%, `-W` 3.3% |
| LSF | `-J` 93.0%, `-q` 87.2%, `-R` 79.6%, `-n` 73.0%, `-o` 71.1%, `-W` 67.7%, `-e` 57.7%, `-gpu` 33.1%, `-eo` 24.2%, `-M` 23.2%, `-oo` 22.4%, `-N` 19.0%, `-u` 17.9%, `-B` 16.3%, `-P` 15.9% |
| Flux | `--time-limit` 80.1%, `--job-name` 69.3%, `--nodes` 67.9%, `--output` 59.2%, `--error` 38.6%, `--queue` 15.9%, `--exclusive` 10.7%, `--nslots` 6.8% |
| OAR | `-l` 88.3%, `-n` 60.0%, `-E` 47.7%, `-O` 47.6%, `-p` 35.7%, `--project` 27.2%, `-q` 20.0% |
| Cobalt | `-n` 80.1%, `-t` 79.7%, `-A` 72.0%, `-q` 67.4%, `--attrs` 31.1%, `-O` 25.8%, `--mode` 14.0% |

The 20 most common request shapes (the `binned` key of the shapes dataset: counts in
powers of two, `*` for a count the script leaves out):

| Shape | Scripts | Repositories |
|---|---|---|
| (no resources requested) | 62,567 (8.0%) | 15,102 (31.0%) |
| `slot[1]>core[*]+memory[<=32G]` | 19,197 | 147 |
| `node[1]>slot[1]>core[1]+memory[<=1G]` | 13,434 | 295 |
| `node[1]>slot[1]>core[*]+gpu[1]+memory[<=8G]` | 12,201 | 72 |
| `node[1]>slot[*]>core[*]` | 12,153 | 2,047 |
| `node[1]>slot[1]>core[*]` | 10,761 | 2,278 |
| `slot[*]>core[5-8]+gpu[1]+memory[<=64G]` | 8,057 | 1,214 |
| `node[1]>slot[1]>core[*]+memory[<=16G]` | 6,892 | 423 |
| `node[1]>slot[9-16]>core[1]` | 6,855 | 102 |
| `node[1]>slot[1]>core[5-8]+gpu[1]+memory[<=64G]` | 6,773 | 1,263 |
| `node[1]>slot[3-4]>core[*]+memory[<=4G]` | 6,449 | 176 |
| `node[1]>slot[9-16]>core[*]` | 6,184 | 954 |
| `node[1]>slot[*]>core[33-64]+gpu[5-8]` | 5,883 | 36 |
| `node[1]>slot[1]>core[33-64]+gpu[3-4]+memory[<=128G]` | 5,744 | 20 |
| `node[1]>slot[5-8]>core[*]` | 5,639 | 884 |
| `node[1]>slot[*]>core[33-64]` | 5,588 | 90 |
| `node[1]>slot[17-32]>core[*]` | 5,561 | 984 |
| `node[1]>slot[33-64]>core[*]+memory[<=4G]` | 5,215 | 96 |
| `slot[*]>core[*]+gpu[1]` | 4,941 | 990 |
| `slot[1]>core[*]` | 4,863 | 948 |

Several shapes that rank high by scripts come from a few dozen repositories.

### Modules, by group

Each normalised module name is put in one group, by a name list and a few prefix
rules in `census.py`. The groups cover 92.6% of all module loads; the rest are 6,000
rare names.

| Group | Scripts with one | Repositories | Most common names (repositories) |
|---|---|---|---|
| Language runtime and its packages | 22.6% | 27.9% | python 6,367, anaconda3 2,177, anaconda 955, conda 950, matlab 799, miniconda3 660, java 549, julia 425 |
| GPU | 9.2% | 15.4% | cuda 6,228, cudnn 1,040, nccl 354, cudatoolkit 348, rocm 279 |
| Compiler or toolchain | 12.4% | 14.5% | gcc 4,356, intel 1,350, prgenv-gnu 367, gcccore 309, nvhpc 232, prgenv-cray 224 |
| MPI and network | 6.7% | 9.1% | openmpi 2,603, mpi 584, cray-mpich 313, impi 269, intelmpi 213, mpich 167 |
| Site environment | 4.9% | 6.9% | stdenv 475, slurm 352, lumi 135 |
| Container runtime | 2.2% | 4.5% | singularity 1,377, apptainer 706 |
| Application: bioinformatics | 3.8% | 4.1% | samtools 1,033, fastqc 414, bwa 395, bcftools 390, bedtools 327, bowtie2 235, star 226, gatk 213 |
| Build or developer tool | 1.5% | 3.7% | cmake 998, git 274, spack 82 |
| Math library | 2.0% | 3.0% | fftw 279, gsl 267, mkl 246, boost 241, openblas 240 |
| I/O library | 2.2% | 2.9% | hdf5 571, netcdf 368, arrow 202, cray-hdf5-parallel 168 |
| Application: machine learning | 1.4% | 2.9% | pytorch 670, tensorflow 242, opencv 148 |
| Workflow tool | 0.8% | 2.2% | nextflow 478, parallel 313, snakemake 128 |
| Application: climate, weather, geospatial | 1.0% | 1.3% | nco 185, gdal 150, cdo 119, ncarenv 94 |
| Application: molecular dynamics | 3.0% | 1.2% | gromacs 313, lammps 150, amber 98, namd 57 |
| Application: quantum chemistry, materials | 0.7% | 0.9% | vasp 150, gaussian 90, orca 81, cp2k 66 |
| Application: CFD and engineering | 0.3% | 0.4% | openfoam 69, paraview 55, abaqus 42, ansys 40 |
| Application: other | 0.8% | 1.3% | ffmpeg 220, fsl 128, gurobi 99, freesurfer 84 |
| Not grouped | 4.9% | 13.8% | 6,000 rare names |

In a few sentences: modules are used mostly to get a language (above all Python or
conda), a GPU stack, a compiler and an MPI. All named applications together are
loaded by about 12% of repositories, and bioinformatics tools are the largest part
of that. Molecular dynamics is 3.0% of scripts but 1.2% of repositories: `amber16`
alone is 12,112 scripts, all from one repository.

### Conda, pip and Python

279,330 scripts (35.6%) activate conda or a venv; 209,320 of them use conda. (This
counts script and scheduler pairs, and also `source activate`, `conda run -n` and
`source <conda path>/bin/activate`, so it is a little above a count of
`conda activate` lines alone.)

| What is activated | Share of conda scripts | Repositories |
|---|---|---|
| A named environment | 68.8% | 11,686 |
| A path | 21.9% | 2,023 |
| A variable | 5.8% | 1,953 |
| Through a path, no name seen | 2.7% | 733 |
| `base` (0.6%; 285), or no name, which means base (0.9%; 252) | 1.5% | at most 537 |
| A template placeholder | 0.6% | 802 |

Environment names say little. The most common by repositories are `myenv` (213;
16,057 scripts), `verl` (185), `snakemake` (128), `pytorch` (105), `torch` (60),
`pytorch_env` (48), `my_env` (46), `vllm` (43). Names tied to one course or project
(`02613`) rank high by scripts only.

What comes after the activation, as a share of the 279,330:

| The script then runs | Share | Repositories |
|---|---|---|
| A Python script or module | 77.7% | 17,260 |
| Something we do not know (a wrapper script, a binary) | 8.8% | 4,068 |
| A named tool from the container database | 3.9% | 1,656 |
| Python some other way (inline code, a variable) | 3.8% | 2,462 |
| Nothing we can read | 3.3% | 1,964 |
| R | 1.3% | 407 |
| Snakemake or Nextflow | 0.8% | 726 |
| Jupyter | 0.3% | 477 |

**Installing inside the job.** 2.4% of scripts, but 12.1% of repositories, run
`pip install` or `conda install` in the jobscript (pip 5,559 repositories, conda
914). 1,655 repositories install from a requirements file and 901 install the
project itself with `-e`. Packages named, by repositories: pip: torch 1,247, numpy
847, transformers 748, torchvision 718, pandas 564, matplotlib 533, torchaudio 424,
scipy 416, accelerate 413, tqdm 405, scikit-learn 393, datasets 325, deepspeed 320,
huggingface-hub 251, wandb 230. conda: pytorch 168, torchvision 142, numpy 129,
torchaudio 109, pytorch-cuda 98, matplotlib 86, pandas 80, cudatoolkit 75.

**What the Python is.** Of the 364,575 scripts that call Python, 81.3% run a file
(`python x.py`), 9.0% run a module (`python -m`), and the rest use inline code or a
variable. Words in the script text hint at what it is:

| Hint in the script text | Share of Python scripts | Repositories |
|---|---|---|
| Any machine learning hint (the rows marked *) | 32.7% | 14,566 |
| "train" in a file or option name | 26.7% | 13,230 |
| * PyTorch (`torch`, `lightning`) | 19.1% | 10,404 |
| * Hugging Face or a language model (`transformers`, `hf_`, `vllm`, `llama`, `llm`, `gpt`, `bert`) | 14.9% | 6,914 |
| `CUDA_VISIBLE_DEVICES` | 6.6% | 4,073 |
| * Weights & Biases | 6.5% | 3,236 |
| * `accelerate launch`, `torchrun`, DeepSpeed | 6.2% | 3,797 |
| * TensorFlow or Keras | 2.1% | 1,641 |
| scikit-learn | 1.2% | 1,194 |
| Dask or Ray | 1.1% | 1,356 |
| * JAX | 0.7% | 502 |
| mpi4py | 0.6% | 613 |
| * Horovod | 0.1% | 135 |

Of the 169,348 scripts that ask for a GPU and call Python, 56.5% carry a machine
learning hint. The most common `python -m` modules by repositories are `venv` 1,346,
`pip` 910, `torch` (mostly `torch.distributed`) 689, `pytest` 321, `verl` 267 and
`vllm` 236.

## Kubernetes

189,665 workloads in 142,215 files.

| Kind of workload | Workloads | Share |
|---|---|---|
| Service that stays up (Deployment 84,250; StatefulSet 14,040; DaemonSet 6,602; KServe, RayService, LeaderWorkerSet) | 107,953 | 56.9% |
| Plain Job or CronJob | 31,546 | 16.6% |
| Bare Pod | 31,436 | 16.6% |
| Batch operator | 18,730 | 9.9% |

Batch operators: Argo Workflows 10,797 (5.7%), Ray 2,522 (1.3%), Kubeflow training
(PyTorchJob, MPIJob, TFJob, TrainJob and others) 1,738 (0.9%), Spark 1,619 (0.9%),
Flux Operator 1,418 (0.7%), JobSet 538 (0.3%), Volcano 403 (0.2%), Dask 37.

- **Accelerators.** 11,929 workloads (6.3%) ask for one. 90.8% of those ask for
  `nvidia.com/gpu`, 4.7% a Google TPU, 2.3% an AMD GPU, 1.5% Gaudi. By kind: 71.8% of
  PyTorchJobs, 67.9% of LeaderWorkerSets, 65.6% of JobSets and 58.1% of MPIJobs ask
  for one, against 17.7% of plain Jobs and 3.0% of Deployments. Still, plain Jobs
  hold 39% of all accelerator workloads and services 33%, because there are so many
  of them; batch operators hold 15%.
- **Nothing requested.** 54.0% ask for no CPU, memory or accelerator (the paper's
  number, by the dataset's own rule).
- **Scheduler.** 1.7% name a scheduler other than the default, and 0.9% name a queue.
- **Registries** (share of workloads naming an image there): Docker Hub 69.0%,
  ghcr.io 8.3%, quay.io 5.6%, gcr.io 4.7%, registry.k8s.io 2.5%, a template
  placeholder 2.1%, nvcr.io 0.7%.
- **Images, by repositories that name them:** busybox 2,229, nginx 1,693, alpine
  1,200, python 1,196, postgres 930, redis 916, mysql 784, prometheus 665, ubuntu
  599, curl 537, grafana 535, minio 468, rayproject/ray 395, vllm/vllm-openai 320,
  lmsysorg/sglang 246.
- **Commands.** 48.8% of files set a `command:`. Its first word is `sh` in 17.9% of
  files and `bash` in 13.0%, then `python` or `python3` (4.3%), `sleep` (2.0%) and
  `wget` (1.4%). So what the image runs is usually a shell line, not a program name.

## How each number is found

| Number | Rule |
|---|---|
| Launcher, launched program, module, command | `jobscript-harvester/experiments/shapes/context.py`: the first word of each command line, the first non-option word after a launcher, the names after `module load` or `ml`. Comments and here-documents are skipped. |
| Four groups, application in the database | As `experiments/matching/triple_join.py`: a token equals a container repository name or binary name in `db/artifacts.jsonl`. |
| Language | The command or launched program is in a short list (`python`, `Rscript`, `julia`, ...). |
| Licensed | A launched program or module is in the `LICENSED` list in `census.py`, with a trailing version dropped (`amber16` is Amber). |
| Container | A command or launched program is `singularity`, `apptainer`, `docker`, `podman`, `shifter`, `ch-run`, `enroot`, `sarus` or `udocker`, or the text has `#SBATCH --image`, `#SBATCH --container` or `srun --container-image`. Loading the module alone does not count. |
| conda, venv | `conda/mamba/micromamba activate` or `run`, `source activate`; `source <path>/bin/activate` (counted as conda when the path has conda or miniforge in it). |
| GPU, array, time limit | From the parsed directives, as in the shapes dataset. |
| Workflow tool | A command or launched program is in the `WORKFLOW` list. |
| Module group | `MODULE_GROUPS` (whole names) then `MODULE_PATTERNS` (prefixes) in `census.py`. |
| Environment name | The word after `conda/mamba/micromamba activate`, `source activate` or `conda run -n`. |
| Installed package | Words after `pip install`, `python -m pip install`, `uv pip install`, `conda/mamba install`; options, files, paths and URLs left out; version dropped. |
| What follows an environment | The first that applies, in the order of the table, over the whole script (not only lines after the activation). |
| Python hints | Words anywhere in the script text, lower case, comments included. |
| Directive option | The option names the parser recorded, counted once per script. |
| Request shape | `shape.shape()` of the shapes dataset, the `binned` key. |
| Kubernetes kind, operator, accelerator, queue, scheduler | Columns of the shapes table of the manifest harvester. An accelerator is any name in the `accelerators` column. |
| Registry, image | The parsed image list of each workload; tag and digest dropped; no host means Docker Hub. |
| Command | A text rule on `command:` lines, so it also reads Helm templates. Counted once per file. |

Each detector behind a headline number was checked on 20 random matches. Three rules
were fixed after that check: paths such as `miniconda3/bin/activate` were counted as
a venv, generic words (`launcher`) were counted as workflow tools, and `amber16` was
not counted as Amber.

## Limits

- **Public GitHub is not a machine's workload.** These are scripts people chose to
  publish. Counts say what is written, not how often it is run.
- **Repository size skews script counts.** Use the repository column for ranking.
- **Names are not programs.** `gmx_mpi` and `gromacs` are separate rows. A wrapper
  script (`./run.sh`) hides what it starts, and 48.5% of scripts name nothing.
- **Python hides the application.** We see `python train.py`, not the framework
  inside it, so "pytorch" above only counts the module of that name.
- **"General runtime" is wide.** That group also holds scripts that only load `cuda`
  or `singularity`.
- **Hints are words, not proof.** "torch" in a path or an environment name counts.
  The machine learning share is a floor for scripts that hide everything inside
  `python train.py`, and a ceiling where the word is only in a comment.
- **Module groups are our own lists.** One name goes to one group (`intel` is a
  compiler here though the module often brings MPI and MKL too).
- **Modules mix applications and libraries** (`hdf5`, `netcdf`), and a small share of
  files are documentation with script fragments in them.
- **The year is the repository's last push,** not when the script was written, and
  half of the repositories were pushed in 2026. Search favours active repositories.
  Read the table as "older, quiet repositories against active ones".
- **The Kubernetes kinds are the ones the harvester looked for,** so the share of
  kinds describes this dataset, not all of Kubernetes. Top images by workloads are
  skewed by single repositories; the list above is by repositories.
- **Kubernetes commands** include probe and init-container commands, and are counted
  per file, not per workload.
