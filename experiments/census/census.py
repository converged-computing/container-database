#!/usr/bin/env python3
"""A census of the two request datasets: what people run, and how they run it.

Everything here is read from files we already hold, with fixed rules and no model.

    python3 experiments/census/census.py                # both datasets
    python3 experiments/census/census.py --only jobscripts
    python3 experiments/census/census.py --samples 20   # also print matches to check by eye

Inputs
  jobscript-harvester/dataset/scripts/*.jsonl.gz   script text and parsed directives
  jobscript-harvester/dataset/repos.csv.gz         last push date of each repository
  db/artifacts.jsonl, manifests/                   application names in the container database
  ../harvester/manifests.jsonl                     Kubernetes manifests, text and parsed labels

Outputs: experiments/census/results/jobscripts.json and kubernetes.json.

The unit for jobscripts is one (script, scheduler) pair, 784,203 in all, the unit
the paper uses. The unit for Kubernetes is one workload, 189,665 in all.
"""

import argparse
import csv
import glob
import gzip
import json
import multiprocessing
import os
import random
import re
import statistics
import sys
import time
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..", "..")
JOBS = os.path.join(ROOT, "jobscript-harvester")
K8S = os.path.join(ROOT, "..", "harvester")
sys.path.insert(0, os.path.join(JOBS, "experiments", "shapes"))
sys.path.insert(0, os.path.join(ROOT, "experiments", "matching"))

import context  # noqa: E402  the rules that read launchers, programs, commands, modules
import shape  # noqa: E402    the rules that turn directives into totals

# ---------------------------------------------------------------------------
# Word lists. Each one is a rule a reader can check.
# ---------------------------------------------------------------------------

# Same list as experiments/matching/triple_join.py: how code is run, not which code.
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
VERSIONED = re.compile(r"^(python|perl|ruby|java)[\d.]+$")
NAME = re.compile(r"^[a-z0-9][a-z0-9+._-]+$")

# Languages a script can start its own code with. Keyed by the command name.
LANGUAGES = {"python": "Python", "python2": "Python", "python3": "Python", "ipython": "Python",
             "torchrun": "Python", "accelerate": "Python", "jupyter": "Python", "uv": "Python",
             "r": "R", "rscript": "R", "julia": "Julia", "matlab": "MATLAB", "octave": "MATLAB",
             "java": "Java", "perl": "Perl", "node": "JavaScript", "ruby": "Ruby"}

# Programs that need a paid or signed licence, so nobody may publish an image of them.
# Keyed by token (program or module name) -> product.
LICENSED = {}
for product, names in {
    "Amber": "amber pmemd pmemd.mpi pmemd.cuda pmemd.cuda.mpi sander sander.mpi amber18 amber20 amber22",
    "VASP": "vasp vasp_std vasp_gam vasp_ncl vasp5 vasp6 vasp_gpu",
    "Gaussian": "gaussian g09 g16 g03 gdv",
    "MATLAB": "matlab",
    "Gurobi": "gurobi gurobi_cl",
    "Ansys": "ansys fluent cfx cfx5solve ansysedt mapdl lsdyna ls-dyna lsdyna_dp lsdyna_sp",
    "Abaqus": "abaqus abq",
    "COMSOL": "comsol",
    "STAR-CCM+": "starccm+ starccm star-ccm+",
    "Mathematica": "mathematica wolfram wolframscript math",
    "Stata": "stata stata-mp stata-se",
    "SAS": "sas",
    "ORCA": "orca",
    "Schrodinger": "schrodinger desmond glide jaguar",
    "CHARMM": "charmm",
    "Q-Chem": "qchem",
    "Molpro": "molpro",
    "TURBOMOLE": "turbomole ridft dscf",
    "CASTEP": "castep castep.mpi",
    "CPLEX": "cplex",
    "IDL": "idl",
    "ADF/AMS": "adf ams",
    "CRYSTAL": "pcrystal crystal17",
    "WIEN2k": "wien2k",
    "Nastran": "nastran",
}.items():
    for name in names.split():
        LICENSED[name] = product
LICENSED.pop("math")  # too common a word

CONTAINER_RUNTIMES = {"singularity": "Singularity", "apptainer": "Apptainer", "docker": "Docker",
                      "podman": "Podman", "podman-hpc": "Podman", "shifter": "Shifter",
                      "ch-run": "Charliecloud", "charliecloud": "Charliecloud", "enroot": "Enroot",
                      "sarus": "Sarus", "udocker": "udocker", "nerdctl": "nerdctl"}
CONTAINER_VERB = re.compile(r"\b(singularity|apptainer)\s+(?:-\S+\s+)*(exec|run|shell|pull|build|instance|test)\b")
# Slurm and Shifter can also start a container from a directive or launcher option.
CONTAINER_OPTION = re.compile(r"(#SBATCH\s+--image[= ]|\bsrun\b.*--container-image[= ]|#SBATCH\s+--container[= ])")

CONDA = re.compile(r"\b(conda|mamba|micromamba)\s+(activate|run)\b|\bsource\s+activate\b")
VENV = re.compile(r"(?:\bsource|^\.|\s\.)\s+\S*(?<!conda)/bin/activate\b")
CONDA_PATH = re.compile(r"conda|mamba|miniforge|mambaforge|intelpython", re.I)
OMP = re.compile(r"\bOMP_NUM_THREADS\s*=|\bsetenv\s+OMP_NUM_THREADS\b")
OMP_VALUE = re.compile(r"\bOMP_NUM_THREADS(?:\s*=\s*|\s+)[\"']?(\$\{?\w+|\d+)")

WORKFLOW = {"snakemake": "Snakemake", "nextflow": "Nextflow", "cromwell": "Cromwell",
            "parallel": "GNU parallel", "dask-worker": "Dask", "dask-scheduler": "Dask",
            "dask-mpi": "Dask", "dask": "Dask", "ray": "Ray", "parsl": "Parsl",
            "rlaunch": "FireWorks", "qlaunch": "FireWorks", "luigi": "Luigi", "airflow": "Airflow",
            "toil": "Toil", "cwltool": "CWL", "papermill": "Papermill",
            "ipcluster": "ipyparallel", "ipengine": "ipyparallel", "paramrun": "TACC launcher", "hq": "HyperQueue",
            "makeflow": "Makeflow", "pegasus-run": "Pegasus",
            "radical-pilot": "RADICAL", "swift-t": "Swift/T", "balsam": "Balsam", "covalent": "Covalent"}

COMPILER_MODULES = {"gcc": "GCC", "gnu": "GCC", "gcccore": "GCC", "gnu8": "GCC", "gnu9": "GCC", "gnu12": "GCC",
                    "foss": "GCC (foss toolchain)", "gompi": "GCC (foss toolchain)",
                    "prgenv-gnu": "GCC", "intel": "Intel", "intel-oneapi": "Intel", "oneapi": "Intel",
                    "intel-compilers": "Intel", "intel-oneapi-compilers": "Intel", "iccifort": "Intel",
                    "icc": "Intel", "ifort": "Intel", "iomkl": "Intel", "intel-classic": "Intel",
                    "prgenv-intel": "Intel", "compiler": "Intel",
                    "pgi": "PGI / NVIDIA HPC", "nvhpc": "PGI / NVIDIA HPC", "prgenv-nvidia": "PGI / NVIDIA HPC",
                    "prgenv-nvhpc": "PGI / NVIDIA HPC", "prgenv-pgi": "PGI / NVIDIA HPC",
                    "llvm": "LLVM / Clang", "clang": "LLVM / Clang", "aocc": "AMD AOCC", "prgenv-aocc": "AMD AOCC",
                    "cce": "Cray", "prgenv-cray": "Cray", "xl": "IBM XL", "xlc": "IBM XL", "xlf": "IBM XL"}
MPI_MODULES = {"openmpi": "Open MPI", "ompi": "Open MPI", "openmpi3": "Open MPI", "openmpi4": "Open MPI",
               "mpich": "MPICH", "mpich2": "MPICH", "cray-mpich": "Cray MPICH",
               "impi": "Intel MPI", "intelmpi": "Intel MPI", "intel-mpi": "Intel MPI",
               "intel-oneapi-mpi": "Intel MPI", "iimpi": "Intel MPI", "mvapich2": "MVAPICH", "mvapich": "MVAPICH",
               "mvapich2-gdr": "MVAPICH", "spectrum-mpi": "IBM Spectrum MPI", "spectrum_mpi": "IBM Spectrum MPI",
               "mpt": "HPE MPT", "hpcx": "Open MPI (HPC-X)", "hpe-mpi": "HPE MPT", "platform-mpi": "Platform MPI"}
CUDA_MODULES = {"cuda": "CUDA", "cudatoolkit": "CUDA", "cuda-toolkit": "CUDA", "nvidia": "CUDA",
                "cudnn": "cuDNN", "nccl": "NCCL", "tensorrt": "TensorRT", "rocm": "ROCm",
                "craype-accel-nvidia80": "CUDA", "craype-accel-amd-gfx90a": "ROCm"}

# Words that reach the strict token list but are not applications: shell tools started
# through a launcher, and pieces of module paths.
HOUSEKEEPING = set("""hostname mkdir echo rm env nvidia-smi sleep date cp mv ls cat true pwd uname
which bash sh time tee touch printenv kill wait chmod ln cd test""".split())
NOT_APPS = HOUSEKEEPING | set("""load apps app the stack compiler modules module use tools tool
default latest base common local version for to if or your required and with a an is in on
of you this that all any not from are be it as at by""".split()) | set(COMPILER_MODULES) | set(MPI_MODULES) | set(CUDA_MODULES)

# Words that follow "module load" in prose, in files that are not really scripts.
PROSE = set("""load module the version for to if or your required and with a an is in on of you
this that all any not from are be it as at by use modules needed adjust loads available default
name using frameworks specific install package packages whatever must only need has after
previous match added when used loaded errors we that up avail switch purge""".split())

# Module groups. A module name is looked up whole first, then by the patterns below.
MODULE_GROUPS = {
    "compiler or toolchain": """gcc gnu gcccore gcc-native gcc-toolset devtoolset intel compiler compilers
        comp-intel oneapi intel-oneapi intel-oneapi-compilers intel-oneapi-compiler intel-compilers
        intel-compiler intel-compiler-llvm intel-suite inteloneapi icc ifort iccifort nvhpc pgi llvm clang
        aocc cce rust foss fosscuda gompi iomkl go xl binutils openmp""",
    "MPI and network": """openmpi ompi mpi mpich mpich2 cray-mpich cray-mpich-ucx impi intelmpi intel-mpi
        intel-oneapi-mpi iimpi mvapich mvapich2 mvapich2_ib mvapich2-gdr mpt hpcx hpcx-mpi spectrum-mpi
        spectrum_mpi mpi-hpe mpi-sgi hpe-mpi parastationmpi mpi.intel gnu-openmpi gnu-mvapich2
        openmpi_gcc ucx libfabric pmix platform-mpi""",
    "GPU": """cuda cudnn cudatoolkit cuda-toolkit cudacore cuda-cudnn nvidia nccl rocm tensorrt gpu gdrcopy
        amd-mixed amd aws-ofi-rccl nvhpc-hpcx-cuda12""",
    "math library": """mkl intel-mkl intel-oneapi-mkl imkl openblas blas lapack netlib-lapack scalapack fftw
        fftw3 fftw-mpi cray-fftw gsl eigen petsc cray-libsci boost atlas flexiblas metis parmetis gmp mpfr mpc
        nlopt symengine glm libxc tbbz""",
    "I/O library": """hdf5 hdf hdf4 phdf5 hdf5-par hdf5-serial hdf5-d cray-hdf5 cray-hdf5-parallel netcdf
        netcdf-c netcdf-fortran netcdf4 netcdf-d cray-netcdf cray-netcdf-hdf5parallel pnetcdf pnetcdf-d
        parallel-netcdf cray-parallel-netcdf szip libszip zlib bzip2 zstd adios adios2 arrow""",
    "language runtime and its packages": """python anaconda anaconda2 anaconda3 anaconda-py3 miniconda
        miniconda2 miniconda3 miniconda-3 miniforge miniforge3 mambaforge conda conda3 mamba micromamba
        cray-python intelpython intelpython3 jaspy julia juliahpc java openjdk jdk r perl matlab octave
        scipy-stack scipy-bundle numpy scipy matplotlib pandas mpi4py h5py cython ipython xarray seaborn
        pillow tqdm netcdf4-python biopython bioperl virtualenv venv uv conda_r""",
    "build or developer tool": """cmake git git-lfs ninja make gdb valgrind vtune likwid papi subversion maven
        swig gnuplot graphviz texlive vim nano curl rclone awscli pigz perftools-base hwloc numactl spack
        easybuild eb buildtool-easybuild amd-uprof""",
    "container runtime": """singularity apptainer singularitypro singularityce singularity-ce apptainer-suid
        tacc-apptainer tacc-singularity sarus shifter charliecloud docker podman biocontainers enroot""",
    "workflow tool": """nextflow snakemake disbatch dask ray spark parallel gnu-parallel launcher flux
        nci-parallel hyperqueue""",
    "application: machine learning": """pytorch pytorch-gpu pytorch-bundle pytorch-conda torch torchvision
        tensorflow tensorflow-gpu keras jax opencv timm accelerate faiss scikit-learn ml-bundle open-ce
        ibm-wml-ce triton vit-pytorch mujoco nlpl-transformers nlpl-pytorch nlpl-nlptools cineca-ai mldl ai""",
    "application: molecular dynamics": """amber gromacs lammps namd openmm charmm hoomd plumed vmd desmond""",
    "application: quantum chemistry and materials": """vasp orca gaussian molpro cp2k quantumespresso
        quantum-espresso qe espresso castep siesta crest xtb nwchem psi4 qchem abinit turbomole elk
        wannier90 dftb+ gamess""",
    "application: bioinformatics": """samtools bcftools hapflk gatk freebayes bwa htslib picard bedtools
        bedtools2 fastqc vcftools bowtie bowtie2 star plink blast blast+ ncbi-blast hmmer angsd bbmap gcta
        trimmomatic fastp cellranger spades minimap2 meme hisat2 tabix cutadapt mafft beast multiqc trinity
        seqtk subread diamond stacks sratoolkit sra-toolkit seqkit busco exonerate bcl2fastq salmon iq-tree
        iqtree alphafold alphafold3 quast deeptools mummer prodigal funannotate raxml mmseqs2 repeatmasker
        augustus macs2 kraken2 umi-tools ngstools bactopia fasttree paleomix emboss jellyfish rsem
        trim_galore qiime2 snpsplit relion mapdamage megahit stringtie bwa-mem2 bioinfo-tools bio
        bioinformatics bioinfo uhts sentieon-genomics ldsc r-bundle-bioconductor biokit bio-apps biology""",
    "application: climate, weather and geospatial": """prod_util grib_util udunits nco cdo wgrib2 crtm
        jasper gempak bufr_dump prod_envir cfp util_shared ncl metplus met esmf eccodes nemsio w3emc bacio
        g2 ip sp prepobs rdas wrf ncarenv ncarcompilers proj gdal geos modules.fv3 module.fre-nctools
        geo-stack rgdal""",
    "application: CFD and engineering": """openfoam star-ccm+ ansys ansys-fluent fluent abaqus hawc2 comsol
        su2 nek5000 paraview vtk""",
    "application: other": """gurobi cplex ffmpeg fsl freesurfer mrtrix ants afni root-cern stata rdkit
        serpent imagemagick sox openslide weka jags""",
    "site environment": """stdenv craype cray-pals envvar slurm slurm_setup nixpkgs arch rhel7 rhel8 rhel9
        lumi system environment profile basic devel release partition bluebear eth_proxy webproxy
        httpproxy web_proxy proxy daint-gpu daint-mc pbspro pbs lsf chpc ohpc cpe ccenv modtree
        modulepath defaultmodules use.own stages easybuild-env lang tools apps stack software lib libs
        shared cluster architecture env envvars hpc cpu toolchain crayenv niaenv gcc12-env hpc-env""",
}
MODULE_GROUP = {name: group for group, names in MODULE_GROUPS.items() for name in names.split()}
MODULE_PATTERNS = [
    (re.compile(r"^(cuda|cudnn|rocm|nvidia|craype-accel)"), "GPU"),
    (re.compile(r"^prgenv-|^(gnu|gcc)[\d.-]*$|^intel-[\d.]+$|^oneapi-[\d.]+$"), "compiler or toolchain"),
    (re.compile(r"^(openmpi|mpich|mvapich|intel-?mpi|cray-mpich)"), "MPI and network"),
    (re.compile(r"^(hdf5|netcdf|pnetcdf)"), "I/O library"),
    (re.compile(r"^(python|anaconda|miniconda|miniforge|py-|r-|conda)"), "language runtime and its packages"),
    (re.compile(r"^(singularity|apptainer)"), "container runtime"),
    (re.compile(r"^(pytorch|tensorflow|torch)"), "application: machine learning"),
    (re.compile(r"^amber[\d.]*$"), "application: molecular dynamics"),
    (re.compile(r"^vasp"), "application: quantum chemistry and materials"),
    (re.compile(r"^craype-|^cray-|^lumi-|^fftw|^lapack|^gsl|^cmake|^parallel-"), None),  # refined below
]


def module_group(name):
    """The group a normalised module name belongs to; 'not grouped' when no rule knows it."""
    if name in MODULE_GROUP:
        return MODULE_GROUP[name]
    for pattern, group in MODULE_PATTERNS:
        if group and pattern.match(name):
            return group
    if name.startswith(("fftw", "lapack", "gsl")):
        return "math library"
    if name.startswith("cmake"):
        return "build or developer tool"
    if name.startswith("parallel-"):
        return "workflow tool"
    if name.startswith(("craype-", "cray-", "lumi-")):
        return "site environment"
    return "not grouped"


# Conda and pip.
ENV_NAME = re.compile(r"\b(?:conda|mamba|micromamba)\s+activate\b[ \t]*([^\s;&|#)]*)"
                      r"|\bsource\s+activate\b[ \t]*([^\s;&|#)]*)"
                      r"|\b(?:conda|mamba|micromamba)\s+run\s+(?:-n|--name|-p|--prefix)[ =]([^\s;&|#)]+)")
INSTALL = re.compile(r"\b(pip3?|python[\d.]*\s+-m\s+pip|uv\s+pip|uv\s+add|conda|mamba|micromamba)"
                     r"\s+install\b([^;&|#\n]*)")
INSTALL_VALUE = {"-r", "--requirement", "-c", "--constraint", "--channel", "-n", "--name", "-p", "--prefix",
                 "-f", "--find-links", "-i", "--index-url", "--extra-index-url", "-e", "--editable",
                 "-t", "--target", "--file", "--python", "--root", "--cache-dir", "--trusted-host"}
PACKAGE = re.compile(r"^[A-Za-z][A-Za-z0-9._-]*")
PY_SCRIPT = re.compile(r"\bpython[\d.]*\s+(?:-[A-Za-z]+\s+)*[^\s-]\S*\.py\b")
PY_MODULE = re.compile(r"\bpython[\d.]*\s+(?:-[A-Za-z]\s+)*-m\s+([A-Za-z_][\w.]*)")
HINTS = [
    ("PyTorch", re.compile(r"torch|lightning")),
    ("TensorFlow or Keras", re.compile(r"tensorflow|keras|\btf[-_]")),
    ("JAX", re.compile(r"\bjax\b|\bflax\b")),
    ("Hugging Face or a language model", re.compile(r"transformers|huggingface|\bhf_|hf_home|\bvllm\b|llama|\bllm\b|\bgpt|\bbert\b")),
    ("accelerate, torchrun or DeepSpeed", re.compile(r"\baccelerate\s+launch|\btorchrun\b|deepspeed|torch\.distributed")),
    ("Horovod", re.compile(r"horovod")),
    ("Weights & Biases", re.compile(r"wandb")),
    ("CUDA_VISIBLE_DEVICES set", re.compile(r"cuda_visible_devices")),
    ("mpi4py", re.compile(r"mpi4py")),
    ("Dask or Ray", re.compile(r"\bdask\b|\bray\b")),
    ("scikit-learn", re.compile(r"sklearn|scikit")),
    ("train, in a file or option name", re.compile(r"\btrain")),
]
ML_HINTS = {"PyTorch", "TensorFlow or Keras", "JAX", "Hugging Face or a language model",
            "accelerate, torchrun or DeepSpeed", "Horovod", "Weights & Biases"}


def env_kind(name):
    name = name.strip("\"'")
    if not name:
        return "(no name given)", ""
    if name.startswith("$") or "${" in name:
        return "a variable", ""
    if "/" in name or name.startswith(("~", ".")):
        return "a path", ""
    if name == "base":
        return "base", "base"
    if not re.match(r"^[A-Za-z0-9][\w.+-]*$", name):
        return "a template placeholder", ""
    return "a named environment", name


def installed(arguments):
    """Package names on one install line: options, files, paths and URLs left out."""
    out, skip = [], False
    for token in arguments.split():
        token = token.strip("\"'")
        if skip:
            skip = False
            continue
        if token.startswith("-"):
            skip = token in INSTALL_VALUE
            continue
        if "/" in token or "$" in token or token.startswith((".", "~")) or token.endswith((".txt", ".whl", ".yml", ".yaml", ".gz")):
            continue
        m = PACKAGE.match(token)
        name = m.group(0).lower().replace("_", "-") if m else ""
        if len(name) > 1 and name not in PROSE and name not in ("conda-forge", "bioconda", "pip", "defaults"):
            out.append(name)
    return out


LAUNCHER_NAME = {"mpiexec.hydra": "mpiexec", "mpiexec_mpt": "mpiexec", "orterun": "mpirun"}


def licensed(token):
    """The licensed product a program or module name belongs to: amber16 and amber are both Amber."""
    return LICENSED.get(token) or LICENSED.get(re.sub(r"[\d._-]+$", "", token))


def clean(name):
    """A program or module name as a join token ('' when it cannot be one). From triple_join.py."""
    name = name.lower().strip().rstrip(")")
    if not NAME.match(name) or name.startswith("lib") or VERSIONED.match(name):
        return ""
    return name


def is_runtime(token):
    return token in RUNTIMES or bool(VERSIONED.match(token))


def database_tokens():
    """Application names in the container database: repository names and binary names."""
    refs = set()
    base = os.path.join(ROOT, "manifests")
    for path in glob.glob(os.path.join(base, "**", "manifest.json"), recursive=True):
        rel = os.path.relpath(os.path.dirname(path), base).split(os.sep)
        refs.add("/".join(rel[:-1]) + ":" + rel[-1])
    tokens = set()
    with open(os.path.join(ROOT, "db", "artifacts.jsonl"), encoding="utf-8") as handle:
        for line in handle:
            a = json.loads(line)
            if a["ref"] not in refs:
                continue
            repo = a["ref"].rsplit(":", 1)[0].rsplit("/", 1)[-1].lower()
            binary = os.path.basename(a.get("binary") or "").lower()
            if binary.startswith("lib"):
                binary = ""
            for token in (clean(repo), clean(binary)):
                if token and not is_runtime(token):
                    tokens.add(token)
    return tokens


# ---------------------------------------------------------------------------
# Jobscripts
# ---------------------------------------------------------------------------

VOCAB = set()
REPO_YEAR = {}
WRITTEN = {}
SAMPLES = 0


def init_worker(vocab, repo_year, samples):
    global VOCAB, REPO_YEAR, SAMPLES
    VOCAB, REPO_YEAR, SAMPLES = vocab, repo_year, samples


def load_written(path):
    """Return {(repo, path): year first committed} from dates.sqlite (jobscript-harvester/dates.py)."""
    if not os.path.exists(path):
        return {}
    import sqlite3
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    return {(repo, p): time.gmtime(ts).tm_year
            for repo, p, ts in db.execute("SELECT repo, path, first_ts FROM files")}


def what_category(tokens):
    """The Section 5.5 categories, by the same rule."""
    tokens = {t for t in (clean(t) for t in tokens) if t}
    if not tokens:
        return "names nothing"
    apps = {t for t in tokens if not is_runtime(t)}
    if apps & VOCAB:
        return "application in database"
    if not apps:
        return "own code on a general runtime"
    return "application not in database"


def read_script(text):
    """Every text detector for one script. Returns a dict of features."""
    ctx = context.context(text)
    lines = list(context.command_lines(text))
    body = "\n".join(lines)
    called = set(ctx["programs"]) | set(ctx["commands"])
    f = {"launchers": sorted({LAUNCHER_NAME.get(x, x) for x in ctx["launchers"]}),
         "programs": ctx["programs"], "modules": ctx["modules"], "commands": ctx["commands"]}

    runtimes = {CONTAINER_RUNTIMES[c] for c in called if c in CONTAINER_RUNTIMES}
    if CONTAINER_OPTION.search(text):
        runtimes.add("Slurm or Shifter option")
    f["containers"] = sorted(runtimes)
    f["container_verbs"] = sorted({m.group(2) for m in CONTAINER_VERB.finditer(body)})
    f["conda"] = bool(CONDA.search(body))
    f["venv"] = False
    for m in VENV.finditer(body):
        # .../miniconda3/bin/activate and $CONDA/bin/activate are conda, not a venv.
        if CONDA_PATH.search(m.group(0)):
            f["conda"] = True
        else:
            f["venv"] = True
    f["omp"] = bool(OMP.search(body))
    m = OMP_VALUE.search(body)
    f["omp_value"] = ("variable" if m.group(1).startswith("$") else m.group(1)) if m else ""
    f["workflow"] = sorted({WORKFLOW[c] for c in called if c in WORKFLOW})
    f["languages"] = sorted({LANGUAGES[c] for c in called if c in LANGUAGES})
    strict = set(ctx["programs"]) | set(ctx["modules"])
    f["licensed_strict"] = sorted({licensed(t) for t in strict} - {None})
    f["licensed_loose"] = sorted({licensed(t) for t in strict | set(ctx["commands"])} - {None})
    f["what_strict"] = what_category(strict)
    f["what_loose"] = what_category(strict | set(ctx["commands"]))
    f["apps_strict"] = sorted({t for t in (clean(t) for t in strict)
                               if t and not is_runtime(t) and t not in NOT_APPS})
    f["launched"] = sorted({p for p in ctx["programs"] if p not in HOUSEKEEPING})
    groups = {}
    for m in ctx["modules"]:
        if m not in PROSE:
            groups.setdefault(module_group(m), set()).add(m)
    f["module_groups"] = groups

    f["envs"] = []
    for m in ENV_NAME.finditer(body):
        f["envs"].append(env_kind(m.group(1) or m.group(2) or m.group(3) or ""))
    f["installs"] = []
    for m in INSTALL.finditer(body):
        tool = "conda" if m.group(1) in ("conda", "mamba", "micromamba") else "pip"
        f["installs"].append((tool, m.group(2), installed(m.group(2))))
    f["py_script"] = bool(PY_SCRIPT.search(body))
    f["py_modules"] = sorted({m.group(1).split(".")[0] for m in PY_MODULE.finditer(body)})
    lowered = text.lower()
    f["hints"] = [name for name, pattern in HINTS if pattern.search(lowered)]
    tools = sorted({t for t in (clean(c) for c in called) if t and not is_runtime(t)
                    and t not in NOT_APPS and t in VOCAB})
    if f["workflow"] and set(f["workflow"]) & {"Snakemake", "Nextflow"}:
        after = "Snakemake or Nextflow"
    elif called & {"jupyter", "jupyter-lab", "jupyter-notebook", "papermill", "ipython", "jupyterhub-singleuser"}:
        after = "Jupyter"
    elif f["py_script"] or f["py_modules"] or called & {"torchrun", "accelerate"}:
        after = "a Python script or module"
    elif called & {"python", "python3", "python2"}:
        after = "Python, some other way (inline code, a variable)"
    elif called & {"rscript", "r"}:
        after = "R"
    elif tools:
        after = "a named tool from the container database"
    elif called:
        after = "something else (a wrapper script, a binary we do not know)"
    else:
        after = "nothing we can read"
    f["after"] = after
    f["compilers"] = sorted({COMPILER_MODULES[m] for m in ctx["modules"] if m in COMPILER_MODULES})
    f["mpis"] = sorted({MPI_MODULES[m] for m in ctx["modules"] if m in MPI_MODULES})
    f["cudas"] = sorted({CUDA_MODULES[m] for m in ctx["modules"] if m in CUDA_MODULES})
    return f, lines


def evidence(lines, names):
    """The first line that calls one of the names (not one that only loads or mentions it)."""
    for line in lines:
        tokens = line.split()
        if tokens and tokens[0] not in ("module", "ml", "echo", "export"):
            if any(t.strip("\"'`(").rsplit("/", 1)[-1] in names for t in tokens[:14]):
                return line[:160]
    return ""


def sample_line(lines, pattern):
    for line in lines:
        if pattern.search(line):
            return line[:160]
    return ""


def shard(path):
    """Counts for one shard. Keys are (table, manager, value); manager 'all' is the total."""
    counts = Counter()
    repos = defaultdict(set)      # feature -> repositories with at least one such script
    walltimes = defaultdict(list)
    samples = defaultdict(list)
    rng = random.Random(path)
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        for line in handle:
            record = json.loads(line)
            f, lines = read_script(record["content"])
            owners = sorted({o["repo"] for o in record["occurrences"]})
            years = [REPO_YEAR[r] for r in owners if r in REPO_YEAR]
            year = min(years) if years else None
            # When it was written: for each repository that holds the script, the
            # year its first copy there was committed. Where git history could not
            # give that, the year the repository was last pushed stands in.
            born, from_history = {}, False
            for o in record["occurrences"]:
                y = WRITTEN.get((o["repo"], o["path"]))
                if y:
                    from_history = True
                else:
                    y = REPO_YEAR.get(o["repo"])
                if y:
                    born[o["repo"]] = min(born.get(o["repo"], y), y)
            wrote = min(born.values()) if born else None

            def written(name):
                for r, y in born.items():
                    repos[("written", y, name)].add(r)
                if wrote:
                    counts[("written", str(wrote), name)] += 1

            for manager, labels in record["labels"].items():
                s = shape.shape(labels)
                gpu = bool(s["gpus"])
                array = bool(s["array_count"])
                limit = labels.get("walltime_seconds")

                def add(table, value=""):
                    counts[(table, "all", value)] += 1
                    counts[(table, manager, value)] += 1
                    if value:
                        repos[(table, value)].update(owners)

                def flag(name, on):
                    if on:
                        add("flag", name)
                        repos[name].update(owners)
                        if year:
                            counts[("year", str(year), name)] += 1
                        written(name)

                add("scripts")
                written("scripts")
                written("manager: " + manager)
                counts[("written_from", "all", "git history" if from_history else
                        ("last push of the repository" if wrote else "no date"))] += 1
                repos["scripts"].update(owners)
                if year:
                    counts[("year", str(year), "scripts")] += 1

                add("what_strict", f["what_strict"])
                add("what_loose", f["what_loose"])
                for x in f["launched"]:
                    add("program", x)
                for x in f["apps_strict"]:
                    add("app_strict", x)
                for x in f["modules"]:
                    if x not in PROSE:
                        add("module", x)
                for table in ("compilers", "mpis", "cudas", "containers", "container_verbs", "workflow",
                              "languages", "licensed_strict", "licensed_loose"):
                    for x in f[table]:
                        add(table, x)
                for x in f["launchers"] or ["(none)"]:
                    add("launcher", x)
                add("launcher_count", str(min(len(f["launchers"]), 2)))
                if f["omp_value"]:
                    add("omp_value", f["omp_value"] if f["omp_value"] in ("variable", "1") else "a number above 1")

                # Baseline: manager, directive options, request shape.
                repos[("manager", manager)].update(owners)
                for option in {o["option"] for o in labels.get("options") or []}:
                    counts[("option", manager, option)] += 1
                    repos[("option", manager, option)].update(owners)
                add("shape", s["binned"] or "(no resources requested)")

                # Modules by group.
                for group, names in f["module_groups"].items():
                    add("module_group", group)
                    for name in names:
                        add("module_in_group", group + "\t" + name)
                        counts[("module_loads", "all", "grouped" if group != "not grouped" else "not grouped")] += 1

                # Conda, venv and what comes after.
                env = f["conda"] or f["venv"]
                if env:
                    add("env_scripts")
                    add("after_env", f["after"])
                if f["conda"]:
                    add("conda_scripts")
                    kinds = {k for k, _ in f["envs"]} or {"(activated through a path, no name seen)"}
                    for kind in kinds:
                        add("env_kind", kind)
                    for name in {n for _, n in f["envs"] if n and n != "base"}:
                        add("env_name", name)
                tools_used = {t for t, _, _ in f["installs"]}
                for tool in tools_used:
                    add("install_tool", tool)
                    for package in {p for t, _, ps in f["installs"] if t == tool for p in ps}:
                        add("install_" + tool, package)
                if any(" -r " in " " + a + " " or "--requirement" in a for _, a, _ in f["installs"]):
                    add("install_form", "from a requirements file (-r)")
                if any(" -e " in " " + a + " " or "--editable" in a for _, a, _ in f["installs"]):
                    add("install_form", "the project itself, editable (-e)")
                if "Python" in f["languages"]:
                    add("python_scripts")
                    add("python_how", "python file.py" if f["py_script"] else
                        ("python -m module" if f["py_modules"] else "other (inline code, a variable, a wrapper)"))
                    for name in f["py_modules"]:
                        add("python_module", name)
                    for hint in f["hints"]:
                        add("python_hint", hint)
                    if set(f["hints"]) & ML_HINTS:
                        add("python_hint", "any machine learning hint")
                    if gpu:
                        add("python_gpu_scripts")
                        if set(f["hints"]) & ML_HINTS:
                            add("python_gpu_hint", "any machine learning hint")

                flag("more than one node", (s["groups"] or 0) > 1)
                flag("asks for nothing", s["binned"] == "(no resources requested)")
                flag("machine learning word", bool(set(f["hints"]) & ML_HINTS))
                flag("srun", "srun" in f["launchers"])
                flag("mpirun or mpiexec", bool({"mpirun", "mpiexec"} & set(f["launchers"])))
                flag("pip or conda install", bool(tools_used))
                flag("launcher", bool(f["launchers"]))
                flag("module", bool(f["modules"]))
                flag("container", bool(f["containers"]))
                flag("conda", f["conda"])
                flag("venv", f["venv"])
                flag("conda or venv", f["conda"] or f["venv"])
                flag("omp", f["omp"])
                flag("workflow tool", bool(f["workflow"]))
                flag("gpu", gpu)
                flag("array", array)
                flag("time limit", bool(limit))
                flag("python", "Python" in f["languages"])
                flag("licensed (strict)", bool(f["licensed_strict"]))
                flag("licensed (loose)", bool(f["licensed_loose"]))
                flag("compiler module", bool(f["compilers"]))
                flag("mpi module", bool(f["mpis"]))
                flag("cuda module", bool(f["cudas"]))
                flag("gpu and python", gpu and "Python" in f["languages"])
                flag("gpu and launcher", gpu and bool(f["launchers"]))
                flag("python and launcher", "Python" in f["languages"] and bool(f["launchers"]))
                flag("python as launched program",
                     any(LANGUAGES.get(p) == "Python" for p in f["programs"]))
                flag("container and gpu", gpu and bool(f["containers"]))
                # The main program is Python and nothing else is named.
                flag("only python named", f["what_strict"] != "application in database"
                     and f["languages"] == ["Python"] and not f["apps_strict"])
                if limit:
                    walltimes["all"].append(limit)
                    walltimes[manager].append(limit)

            if SAMPLES and rng.random() < 0.002:
                for name, pattern in (("container", re.compile(r"singularity|apptainer|docker|podman|shifter|ch-run|enroot|sarus|--image|--container")),
                                      ("conda", CONDA), ("venv", VENV), ("omp", OMP)):
                    if f.get("containers" if name == "container" else name) and len(samples[name]) < 2:
                        samples[name].append((evidence(lines, CONTAINER_RUNTIMES) or sample_line(lines, CONTAINER_OPTION)
                                              if name == "container" else sample_line(lines, pattern))
                                             or "(matched outside command lines)")
                if f["workflow"] and len(samples["workflow"]) < 2:
                    samples["workflow"].append(f"{f['workflow']} <- " + sample_line(lines, re.compile(r"(^|[\s/;&|])(" + "|".join(map(re.escape, WORKFLOW)) + r")(\s|$)")))
                if f["licensed_strict"] and len(samples["licensed"]) < 2:
                    samples["licensed"].append(f"{f['licensed_strict']} <- programs {f['programs']} modules {f['modules']}")
                if f["launchers"] and len(samples["launcher"]) < 2:
                    samples["launcher"].append(f"{f['launchers']} {f['programs']} <- " + sample_line(lines, re.compile(r"\b(" + "|".join(map(re.escape, context.LAUNCHERS)) + r"|flux)\b")))
                if f["what_strict"] == "own code on a general runtime" and len(samples["own code"]) < 2:
                    samples["own code"].append(f"programs {f['programs']} modules {f['modules']}")
    return counts, dict(repos), dict(walltimes), dict(samples)


def top(counts, table, manager="all", n=30, repos=None):
    """Rows of one table, most common first: by repositories when given, else by scripts."""
    rows = [(v, c) for (t, m, v), c in counts.items() if t == table and m == manager]
    if repos is not None:
        return sorted(rows, key=lambda r: (-len(repos[(table, r[0])]), -r[1], r[0]))[:n]
    return sorted(rows, key=lambda r: (-r[1], r[0]))[:n]


def jobscripts(args):
    repo_year = {}
    with gzip.open(os.path.join(JOBS, "dataset", "repos.csv.gz"), "rt", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            if row["pushed_at"][:4].isdigit():
                repo_year[row["repo"]] = int(row["pushed_at"][:4])
    vocab = database_tokens()
    # Read before the workers start, so they share it.
    global WRITTEN
    WRITTEN = load_written(args.dates)
    print(f"{len(WRITTEN)} files have a date from git history", file=sys.stderr)
    shards = sorted(glob.glob(os.path.join(JOBS, "dataset", "scripts", "scripts-*.jsonl.gz")))
    counts, repos, walltimes, samples = Counter(), defaultdict(set), defaultdict(list), defaultdict(list)
    with multiprocessing.Pool(args.workers, init_worker, (vocab, repo_year, args.samples)) as pool:
        for n, (c, r, w, s) in enumerate(pool.imap_unordered(shard, shards), 1):
            counts.update(c)
            for k, v in r.items():
                repos[k] |= v
            for k, v in w.items():
                walltimes[k] += v
            for k, v in s.items():
                samples[k] += v
            if n % 32 == 0:
                print(f"{n}/{len(shards)} shards", file=sys.stderr)

    managers = ["all"] + [m for m, _ in sorted(((m, c) for (t, m, v), c in counts.items()
                                                if t == "scripts" and m != "all"), key=lambda r: -r[1])]
    total = {m: counts[("scripts", m, "")] for m in managers}

    def share(table, value, m="all"):
        return round(100 * counts[(table, m, value)] / total[m], 2) if total[m] else 0

    def table(name, n=30, by_manager=False):
        rows = []
        for value, count in top(counts, name, n=n, repos=repos):
            row = {"name": value, "scripts": count, "pct": share(name, value),
                   "repos": len(repos[(name, value)]),
                   "pct_of_repos": round(100 * len(repos[(name, value)]) / len(repos["scripts"]), 2)}
            if by_manager:
                row["pct_by_scheduler"] = {m: share(name, value, m) for m in managers[1:]}
            rows.append(row)
        return rows

    def of(table, whole_table, n=30, m="all"):
        """Rows of one table as a share of another count (for example, of conda scripts)."""
        whole = counts[(whole_table, m, "")]
        return [{"name": v, "scripts": c, "pct": round(100 * c / whole, 2) if whole else 0,
                 "repos": len(repos[(table, v)])} for v, c in top(counts, table, m, n=n, repos=repos)]

    module_groups = []
    for row in table("module_group", n=40):
        names = [(v.split("\t")[1], c) for (t, m, v), c in counts.items()
                 if t == "module_in_group" and m == "all" and v.startswith(row["name"] + "\t")]
        names.sort(key=lambda r: (-len(repos[("module_in_group", row["name"] + "\t" + r[0])]), r[0]))
        row["top_names_by_repos"] = [{"name": n_, "scripts": c,
                                      "repos": len(repos[("module_in_group", row["name"] + "\t" + n_)])}
                                     for n_, c in names[:12]]
        row["distinct_names"] = len(names)
        module_groups.append(row)
    loads = counts[("module_loads", "all", "grouped")] + counts[("module_loads", "all", "not grouped")]

    baseline = {"scripts_by_scheduler": [
        {"scheduler": m, "scripts": total[m], "pct": round(100 * total[m] / total["all"], 2),
         "repos": len(repos[("manager", m)]),
         "pct_of_repos": round(100 * len(repos[("manager", m)]) / len(repos["scripts"]), 2)}
        for m in managers[1:]],
        "top_directive_options": {
            m: [{"option": v, "scripts": c, "pct": round(100 * c / total[m], 2),
                 "repos": len(repos[("option", m, v)]),
                 "pct_of_repos": round(100 * len(repos[("option", m, v)]) / len(repos[("manager", m)]), 2)}
                for v, c in sorted(((v, c) for (t, mm, v), c in counts.items() if t == "option" and mm == m),
                                   key=lambda r: (-r[1], r[0]))[:20]]
            for m in managers[1:]},
        "top_request_shapes": [dict(r, pct_by_scheduler={m: share("shape", r["name"], m) for m in managers[1:]})
                               for r in ({"name": v, "scripts": c, "pct": share("shape", v),
                                          "repos": len(repos[("shape", v)]),
                                          "pct_of_repos": round(100 * len(repos[("shape", v)]) / len(repos["scripts"]), 2)}
                                         for v, c in top(counts, "shape", n=20))],
    }

    flags = {}
    for value, count in top(counts, "flag", n=100):
        flags[value] = {"scripts": count, "pct": share("flag", value),
                        "repos": len(repos[value]),
                        "pct_of_repos": round(100 * len(repos[value]) / len(repos["scripts"]), 2),
                        "pct_by_scheduler": {m: share("flag", value, m) for m in managers[1:]}}

    # One repository, one vote: a few very large repositories swing the script counts.
    periods = [("2019 or earlier", 0, 2019), ("2020-2021", 2020, 2021), ("2022-2023", 2022, 2023),
               ("2024", 2024, 2024), ("2025", 2025, 2025), ("2026", 2026, 2026)]
    trend = []
    for label, lo, hi in periods:
        members = {r for r in repos["scripts"] if lo <= repo_year.get(r, -1) <= hi}
        scripts = sum(counts[("year", str(y), "scripts")] for y in range(max(lo, 2000), hi + 1))
        if not members:
            continue
        trend.append({"last_push": label, "repos": len(members), "scripts": scripts,
                      "pct_of_repos": {k: round(100 * len(repos[k] & members) / len(members), 2)
                                       for k in ("container", "gpu", "python", "only python named",
                                                 "conda or venv", "launcher", "module", "array",
                                                 "licensed (strict)", "workflow tool")}})

    # By the year a script was first written. Two shares: of repositories that
    # added a script that year (one repository, one vote), and of scripts.
    features = ["gpu", "python", "only python named", "machine learning word", "conda or venv",
                "module", "container", "launcher", "srun", "mpirun or mpiexec", "more than one node",
                "array", "asks for nothing", "time limit", "workflow tool", "pip or conda install",
                "licensed (strict)"] + ["manager: " + m for m in managers[1:]]
    timeline = []
    for label, lo, hi in [("2014 or earlier", 0, 2014)] + [(str(y), y, y) for y in range(2015, 2027)]:
        def members(name):
            return set().union(*(repos.get(("written", y, name), set()) for y in range(max(lo, 1990), hi + 1)))

        def scripts(name):
            return sum(counts[("written", str(y), name)] for y in range(max(lo, 1990), hi + 1))

        all_repos, all_scripts = members("scripts"), scripts("scripts")
        if not all_repos:
            continue
        timeline.append({"first_written": label, "repos": len(all_repos), "scripts": all_scripts,
                         "pct_of_repos": {k: round(100 * len(members(k)) / len(all_repos), 2) for k in features},
                         "pct_of_scripts": {k: round(100 * scripts(k) / all_scripts, 2) for k in features}})

    gpu_n, py_n = counts[("flag", "all", "gpu")], counts[("flag", "all", "python")]
    result = {
        "unit": "one (script, scheduler) pair",
        "scripts": total["all"], "repositories": len(repos["scripts"]),
        "scripts_by_scheduler": {m: total[m] for m in managers[1:]},
        "database_application_names": len(vocab),
        "what_they_run": {
            "category_strict": table("what_strict", by_manager=True),
            "category_loose": table("what_loose"),
            "top_programs_started_through_a_launcher": table("program"),
            "top_applications_named_strict": table("app_strict"),
            "languages_called": table("languages", by_manager=True),
            "licensed_products_strict": table("licensed_strict"),
            "licensed_products_loose": table("licensed_loose"),
            "top_modules": table("module"),
            "compiler_modules": table("compilers"),
            "mpi_modules": table("mpis"),
            "cuda_modules": table("cudas"),
        },
        "how_they_run_it": {
            "launcher": table("launcher", by_manager=True),
            "launchers_in_one_script": table("launcher_count"),
            "container_runtime": table("containers", by_manager=True),
            "singularity_apptainer_subcommand": table("container_verbs"),
            "workflow_tools": table("workflow"),
            "omp_num_threads_set_to": table("omp_value"),
            "walltime_seconds": {m: {"scripts_with_limit": len(v), "median": statistics.median(v),
                                     "p25": statistics.quantiles(v, n=4)[0], "p75": statistics.quantiles(v, n=4)[2]}
                                 for m, v in walltimes.items() if len(v) > 3},
        },
        "baseline": baseline,
        "modules_by_group": {
            "pct_of_module_loads_in_a_group": round(100 * counts[("module_loads", "all", "grouped")] / loads, 2),
            "groups": module_groups},
        "conda_and_python": {
            "scripts_activating_conda": counts[("conda_scripts", "all", "")],
            "environment_kind_pct_of_conda_scripts": of("env_kind", "conda_scripts"),
            "top_environment_names": of("env_name", "conda_scripts", n=40),
            "scripts_that_install": {r["name"]: r for r in table("install_tool")},
            "install_form": table("install_form"),
            "top_pip_packages": table("install_pip", n=40),
            "top_conda_packages": table("install_conda", n=40),
            "scripts_activating_conda_or_venv": counts[("env_scripts", "all", "")],
            "what_follows_pct_of_those": of("after_env", "env_scripts"),
            "scripts_calling_python": counts[("python_scripts", "all", "")],
            "how_python_is_called_pct_of_python_scripts": of("python_how", "python_scripts"),
            "top_python_dash_m_modules": of("python_module", "python_scripts", n=30),
            "hints_pct_of_python_scripts": of("python_hint", "python_scripts"),
            "gpu_scripts_calling_python": counts[("python_gpu_scripts", "all", "")],
            "hints_pct_of_gpu_python_scripts": of("python_gpu_hint", "python_gpu_scripts"),
        },
        "flags": flags,
        "cross": {
            "gpu_scripts": gpu_n,
            "pct_of_gpu_scripts_calling_python": round(100 * counts[("flag", "all", "gpu and python")] / gpu_n, 2),
            "pct_of_gpu_scripts_using_a_launcher": round(100 * counts[("flag", "all", "gpu and launcher")] / gpu_n, 2),
            "pct_of_gpu_scripts_calling_a_container": round(100 * counts[("flag", "all", "container and gpu")] / gpu_n, 2),
            "pct_of_python_scripts_using_a_launcher": round(100 * counts[("flag", "all", "python and launcher")] / py_n, 2),
        },
        "timeline_by_year_first_written": timeline,
        "note_on_timeline": "Year = the year the script was first committed to the repository (git history; "
                            "exact renames followed). Where history gave no date, the year the repository was "
                            "last pushed is used. Only scripts that still exist today are seen.",
        "dated_from": {v: c for (t, m, v), c in counts.items() if t == "written_from"},
        "trend_by_year_of_last_push": trend,
        "note_on_trend": "Share of repositories with at least one such script, by the year the repository was last pushed.",
    }
    if args.samples:
        print("\n=== samples to check by eye ===")
        for name, rows in samples.items():
            random.Random(1).shuffle(rows)
            print(f"\n--- {name}")
            for row in rows[:args.samples]:
                print("   ", row)
    return result


# ---------------------------------------------------------------------------
# Kubernetes
# ---------------------------------------------------------------------------

KIND_FAMILY = {
    "apps/Deployment": "service", "apps/StatefulSet": "service", "apps/DaemonSet": "service",
    "serving.kserve.io/InferenceService": "service", "ray.io/RayService": "service",
    "leaderworkerset.x-k8s.io/LeaderWorkerSet": "service",
    "core/Pod": "bare pod",
    "batch/Job": "plain Job or CronJob", "batch/CronJob": "plain Job or CronJob",
}
OPERATOR = {"argo-workflows": "Argo Workflows", "kuberay": "Ray (KubeRay)", "kserve": "KServe",
            "spark-operator": "Spark operator", "training-operator": "Kubeflow training",
            "kubeflow-trainer": "Kubeflow training", "flux-operator": "Flux Operator",
            "jobset": "JobSet", "volcano": "Volcano", "lws": "LeaderWorkerSet", "dask-operator": "Dask operator"}
BATCH_OPERATORS = {"Argo Workflows", "Ray (KubeRay)", "Spark operator", "Kubeflow training",
                   "Flux Operator", "JobSet", "Volcano", "Dask operator"}
TAG = re.compile(r"(@sha256:[0-9a-f]+|:[^/:@]+)$")


def split_image(image):
    """(registry, repository) for an image reference, tag and digest dropped."""
    image = image.strip().strip("\"'")
    if not image or "{{" in image or "$" in image or "<" in image:
        return "(templated)", "(templated)"
    name = TAG.sub("", TAG.sub("", image))
    first, _, rest = name.partition("/")
    if rest and ("." in first or ":" in first or first == "localhost"):
        registry, repo = first.lower(), rest
    else:
        registry, repo = "docker.io", name
    if registry in ("index.docker.io", "registry.hub.docker.com", "registry-1.docker.io"):
        registry = "docker.io"
    if registry == "docker.io" and repo.startswith("library/"):
        repo = repo[len("library/"):]
    if re.search(r"\.dkr\.ecr\.[\w-]+\.amazonaws\.com", registry):
        registry = "(AWS ECR, private)"
    elif registry.endswith(".azurecr.io"):
        registry = "(Azure ACR)"
    elif registry.endswith("-docker.pkg.dev") or registry.endswith("pkg.dev"):
        registry = "(Google Artifact Registry)"
    return registry, repo.lower()


COMMAND = re.compile(r"^(\s*)(?:-\s+)?command:\s*(.*)$")
ITEM = re.compile(r"^\s*-\s+(.*)$")


def first_word(value):
    value = value.strip().strip("\"'")
    if not value or value.startswith(("{{", "$", "|", ">")):
        return ""
    word = value.split()[0].strip("\"',[]")
    return word.rsplit("/", 1)[-1].lower()


def commands_in(text):
    """The first word of every `command:` in a manifest, read line by line.

    Handles `command: ["a", "b"]`, `command: a` and a list on the following lines.
    This is a text rule, so it also works on Helm templates that are not valid YAML.
    """
    out = []
    lines = text.splitlines()
    for i, line in enumerate(lines):
        m = COMMAND.match(line)
        if not m:
            continue
        rest = m.group(2).split(" #")[0].strip()
        if rest.startswith("["):
            rest = rest.lstrip("[").split(",")[0].split("]")[0]
            out.append(first_word(rest))
        elif rest:
            out.append(first_word(rest))
        else:
            for nxt in lines[i + 1:i + 4]:
                if not nxt.strip() or nxt.strip().startswith("#"):
                    continue
                item = ITEM.match(nxt)
                out.append(first_word(item.group(1)) if item else "")
                break
    return [c for c in out if c and re.match(r"^[a-z0-9_.+-]+$", c)]


def k8s_chunk(lines):
    counts = Counter()
    owners = defaultdict(set)
    for line in lines:
        record = json.loads(line)
        repos = {o["repo"] for o in record["occurrences"]}
        for labels in record["hard_labels"].values():
            for w in (labels.get("labels") or {}).get("workloads") or []:
                counts[("workloads", "")] += 1
                images = w.get("images") or []
                counts[("names_image", str(bool(images)))] += 1
                for registry, repo in {split_image(i) for i in images}:
                    counts[("registry", registry)] += 1
                    name = repo if registry == "docker.io" or registry.startswith("(") else f"{registry}/{repo}"
                    counts[("image", name)] += 1
                    owners[name] |= repos
        counts[("files", "")] += 1
        cmds = commands_in(record["content"])
        counts[("file_has_command", str(bool(cmds)))] += 1
        for c in set(cmds):
            counts[("command", c)] += 1
    return counts, dict(owners)


def kubernetes(args):
    csv.field_size_limit(1 << 24)
    counts = Counter()
    gpu_by_kind, kind_n = Counter(), Counter()
    with gzip.open(os.path.join(K8S, "experiments", "shapes", "data", "shapes.csv.gz"), "rt",
                   encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            kind = row["kind"]
            counts[("workloads", "")] += 1
            counts[("kind", kind)] += 1
            operator = OPERATOR.get(row["controller"], "")
            family = KIND_FAMILY.get(kind) or ("batch operator" if operator in BATCH_OPERATORS else "other operator")
            counts[("family", family)] += 1
            if operator:
                counts[("operator", operator)] += 1
            # The accelerators column, not the GPU total: the total is blank when the pod count is unknown.
            gpu = bool(row["accelerators"].strip())
            kind_n[kind] += 1
            if gpu:
                counts[("gpu", "")] += 1
                gpu_by_kind[kind] += 1
                counts[("gpu_family", family)] += 1
                for a in row["accelerators"].split():
                    counts[("accelerator", a)] += 1
            if row["scheduler_name"] and row["scheduler_name"] != "default-scheduler":
                counts[("scheduler_named", "")] += 1
                counts[("scheduler", row["scheduler_name"])] += 1
            if row["queue"]:
                counts[("queue_named", "")] += 1
            for access in row["image_access"].split() or ["(no image)"]:
                counts[("image_access", access)] += 1
            if "no resources requested" in row["binned"]:
                counts[("requests_nothing", "")] += 1

    path = os.path.join(K8S, "manifests.jsonl")
    with open(path, encoding="utf-8") as handle, multiprocessing.Pool(args.workers) as pool:
        def chunks(size=500):
            chunk = []
            for line in handle:
                chunk.append(line)
                if len(chunk) == size:
                    yield chunk
                    chunk = []
            if chunk:
                yield chunk
        text, owners = Counter(), defaultdict(set)
        for c, o in pool.imap_unordered(k8s_chunk, chunks()):
            text.update(c)
            for k, v in o.items():
                owners[k] |= v

    total = counts[("workloads", "")]

    def table(source, name, whole, n=30):
        rows = [(v, c) for (t, v), c in source.items() if t == name]
        return [{"name": v, "count": c, "pct": round(100 * c / whole, 2)}
                for v, c in sorted(rows, key=lambda r: (-r[1], r[0]))[:n]]

    gpus = counts[("gpu", "")]
    return {
        "unit": "one workload",
        "workloads": total, "files": text[("files", "")],
        "kinds": table(counts, "kind", total, 40),
        "families": table(counts, "family", total),
        "operators": table(counts, "operator", total),
        "asks_for_an_accelerator": {"workloads": gpus, "pct": round(100 * gpus / total, 2),
                                    "by_family_pct_of_gpu_workloads": table(counts, "gpu_family", gpus),
                                    "accelerator": table(counts, "accelerator", gpus),
                                    "pct_of_each_kind": {k: round(100 * gpu_by_kind[k] / kind_n[k], 1)
                                                         for k, _ in kind_n.most_common(40)}},
        "names_a_scheduler_other_than_default": {"workloads": counts[("scheduler_named", "")],
                                                 "pct": round(100 * counts[("scheduler_named", "")] / total, 2),
                                                 "top": table(counts, "scheduler", total, 15)},
        "requests_no_cpu_memory_or_accelerator_pct": round(100 * counts[("requests_nothing", "")] / total, 2),
        "names_a_queue_pct": round(100 * counts[("queue_named", "")] / total, 2),
        "image_access": table(counts, "image_access", total),
        "top_images": [dict(r, repos=len(owners[r["name"]]))
                       for r in table(text, "image", text[("workloads", "")], 40)],
        "top_images_by_repositories": [{"name": k, "repos": len(v)} for k, v in
                                       sorted(owners.items(), key=lambda r: (-len(r[1]), r[0]))[:40]],
        "top_registries": table(text, "registry", text[("workloads", "")], 20),
        "workloads_in_export": text[("workloads", "")],
        "commands": {"files_with_a_command_pct": round(100 * text[("file_has_command", "True")] / text[("files", "")], 2),
                     "top_first_words_pct_of_files": table(text, "command", text[("files", "")], 30)},
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--only", choices=["jobscripts", "kubernetes"])
    ap.add_argument("--workers", type=int, default=os.cpu_count() or 1)
    ap.add_argument("--samples", type=int, default=0, help="print this many matches per detector")
    ap.add_argument("--out", default=os.path.join(HERE, "results"))
    ap.add_argument("--dates", default=os.path.join(JOBS, "dates.sqlite"),
                    help="first-commit dates from jobscript-harvester/dates.py")
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)
    for name, run in (("jobscripts", jobscripts), ("kubernetes", kubernetes)):
        if args.only and args.only != name:
            continue
        result = run(args)
        with open(os.path.join(args.out, name + ".json"), "w", encoding="utf-8") as handle:
            json.dump(result, handle, indent=1)
        print(f"wrote results/{name}.json", file=sys.stderr)


if __name__ == "__main__":
    main()
