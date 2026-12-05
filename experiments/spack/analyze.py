#!/usr/bin/env python3
"""Summarize the harvested Spack environments for the paper.

The counting lives with the harvester, in jobscript-harvester/spack_stats.py.
This runs it and writes results/spack.json here.

    python3 analyze.py
"""

import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
HARVESTER = os.path.join(HERE, "..", "..", "jobscript-harvester")

if __name__ == "__main__":
    sys.exit(subprocess.call([
        sys.executable, os.path.join(HARVESTER, "spack_stats.py"),
        "--db", os.path.join(HARVESTER, "spack.sqlite"),
        "--out", os.path.join(HERE, "results", "spack.json"), *sys.argv[1:]]))
