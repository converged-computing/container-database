#!/usr/bin/env python3
"""Plot the feasibility CCDF figure from score_feasibility.py output.

Usage:
  python3 scripts/score_feasibility.py --topology cloud-topology \
      --out results/feasibility.json
  python3 scripts/plot_feasibility.py [--scores results/feasibility.json] \
      [--out figures/feasibility_ccdf]

Panel (a): share of each group's images that can run on at least a given
share of all instance types, as built. Panel (b): the GPU images against
the instance types that have a GPU of their vendor. GPU images whose code
targets could not be read are left out: where they can run is not known.
"""

import argparse
import collections
import json

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

# categorical slots 1-4 (validated light-mode palette); fixed per cohort,
# sub-3:1 hues carry direct labels as relief
COLORS = {
    "CPU-only": "#257de0",
    "CUDA": "#f47230",
    "ROCm": "#00b894",
    "CUDA+ROCm": "#f2a600",
}
NVIDIA_TYPES, AMD_TYPES = 92, 5
TEXT, TEXT2, GRID, AXIS = "#0b0b0b", "#5f5f5f", "#e7e7e7", "#c2c2c2"


def ccdf(fractions):
    """x grid 0..1, share of images with feasible fraction >= x."""
    xs = np.linspace(0, 1, 501)
    vals = np.sort(np.asarray(fractions))
    ys = 1.0 - np.searchsorted(vals, xs, side="left") / len(vals)
    return xs, ys


def style(ax):
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(AXIS)
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    ax.tick_params(colors=TEXT2, labelsize=9)
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1.02)
    fmt = lambda v, _: f"{v:.0%}"
    ax.xaxis.set_major_formatter(fmt)
    ax.yaxis.set_major_formatter(fmt)


def panel(ax, series, label_at):
    for name, fracs in series.items():
        xs, ys = ccdf(fracs)
        ax.plot(xs, ys, color=COLORS[name], linewidth=2,
                label=f"{name} (n={len(fracs):,})")
        # selective direct labels, hand-placed so names never collide;
        # curves that pile onto the floor rely on the legend instead
        if name in label_at:
            x, dx, dy = label_at[name]
            y = float(np.interp(x, xs, ys))
            ax.annotate(name, (x, y), xytext=(dx, dy),
                        textcoords="offset points", color=TEXT, fontsize=9)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scores", default="results/feasibility.json")
    ap.add_argument("--out", default="figures/feasibility_ccdf")
    args = ap.parse_args()

    data = json.load(open(args.scores))
    n_types = data["machine_types"]
    by = collections.defaultdict(list)
    gpu_by = collections.defaultdict(list)
    unknown = 0
    for r in data["results"]:
        if not r["accel"]:
            by["CPU-only"].append(r["fraction_strict"])
            continue
        cuda, rocm = "cuda" in r["accel"], "rocm" in r["accel"]
        if not (r["sms"] if cuda else r["gfx"]):
            unknown += 1
            continue
        name = "CUDA+ROCm" if cuda and rocm else "CUDA" if cuda else "ROCm"
        types = (NVIDIA_TYPES if cuda else 0) + (AMD_TYPES if rocm else 0)
        by[name].append(r["fraction_strict"])
        gpu_by[name].append(min(1.0, r["feasible_of_gpu_types"] / types))
    print(f"left out {unknown} GPU images with no readable code targets")

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(9.6, 3.6), dpi=200)
    fig.patch.set_facecolor("white")

    panel(ax1, {k: by[k] for k in COLORS if k in by},
          {"CPU-only": (0.4, 4, -16)})
    ax1.set_title(f"(a) vs all {n_types:,} instance types",
                  fontsize=10, color=TEXT, loc="left")
    ax1.legend(frameon=False, fontsize=8, labelcolor=TEXT,
               handlelength=1.4, loc="center", bbox_to_anchor=(0.38, 0.45))

    panel(ax2, {k: gpu_by[k] for k in COLORS if k in gpu_by},
          {"CUDA": (0.30, 4, -14), "CUDA+ROCm": (0.72, 4, 6)})
    ax2.annotate("ROCm: none can run", (0.0, 0.0), xytext=(8, 8),
                 textcoords="offset points", color=TEXT, fontsize=9)
    ax2.set_title("(b) GPU images vs instance types with a GPU of their vendor",
                  fontsize=10, color=TEXT, loc="left")
    ax2.legend(frameon=False, fontsize=8, labelcolor=TEXT,
               handlelength=1.4, loc="lower left", bbox_to_anchor=(0.05, 0.12))

    for ax in (ax1, ax2):
        style(ax)
        ax.set_xlabel("share of instance types (x)", fontsize=9, color=TEXT2)
    ax1.set_ylabel("share of images that can run on at least x", fontsize=9, color=TEXT2)

    fig.tight_layout()
    for ext in ("png", "pdf"):
        fig.savefig(f"{args.out}.{ext}", bbox_inches="tight")
        print(f"wrote {args.out}.{ext}")


if __name__ == "__main__":
    main()
