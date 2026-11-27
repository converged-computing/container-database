#!/usr/bin/env python3
"""Plot what each dropped constraint gives back (matchbox relax output).

Usage:
  python3 experiments/matching/waterfall.py   # writes the summary json
  python3 experiments/matching/plot_relax.py \
      [--summary results/matching-relax-summary.json] \
      [--out figures/relaxation_bars]
"""

import argparse
import json

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

BLUE = "#257de0"  # categorical slot 1; single series per panel
TEXT, TEXT2, GRID, AXIS = "#0b0b0b", "#5f5f5f", "#e7e7e7", "#c2c2c2"

LABELS = {
    "gpu_model": "exact GPU model",
    "gpu_vendor": "GPU vendor",
    "fabric": "fabric (EFA)",
    "arch": "CPU architecture",
}


def style(ax):
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(AXIS)
    ax.grid(axis="x", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    ax.tick_params(colors=TEXT2, labelsize=9)
    ax.tick_params(axis="y", length=0, labelcolor=TEXT)


def bars(ax, dims, values, unit):
    ypos = range(len(dims))[::-1]
    ax.barh(ypos, values, height=0.55, color=BLUE)
    ax.set_yticks(list(ypos), [LABELS[d] for d in dims])
    for y, v in zip(ypos, values):
        ax.annotate(f"{v:g}{unit}", (v, y), xytext=(4, 0),
                    textcoords="offset points", va="center",
                    color=TEXT, fontsize=9)
    ax.set_xlim(0, max(values) * 1.18 if max(values) else 1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--summary", default="results/matching-relax-summary.json")
    ap.add_argument("--out", default="figures/relaxation_bars")
    args = ap.parse_args()

    d = json.load(open(args.summary))["dims"]
    dims = ["gpu_model", "gpu_vendor", "fabric", "arch"]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(9.6, 2.8), dpi=200)
    fig.patch.set_facecolor("white")

    bars(ax1, dims, [d[k]["median_cost_saved_pct"] for k in dims], "%")
    ax1.set_title("(a) money saved by dropping it (median)",
                  fontsize=10, color=TEXT, loc="left")
    ax1.set_xlabel("% cheaper per performance-hour", fontsize=9, color=TEXT2)

    bars(ax2, dims, [d[k]["median_fleet_gain_pct"] for k in dims], "pp")
    ax2.set_title("(b) fleet regained by dropping it (median)",
                  fontsize=10, color=TEXT, loc="left")
    ax2.set_xlabel("percentage points of 1,847 instance types",
                   fontsize=9, color=TEXT2)

    for ax in (ax1, ax2):
        style(ax)
    fig.tight_layout()
    for ext in ("png", "svg"):
        fig.savefig(f"{args.out}.{ext}", bbox_inches="tight")
        print(f"wrote {args.out}.{ext}")


if __name__ == "__main__":
    main()
