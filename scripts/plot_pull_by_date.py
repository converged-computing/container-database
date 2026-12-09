#!/usr/bin/env python3
"""Plot whether the images Kubernetes GPU pods name can still be pulled.

Reads results/k8s-image-pull-by-date.json (one row per image: whether the pull worked,
the latest push date among the repositories naming it, and how many repositories name
it). Panel (a): share pulled by the year the naming repository was last pushed. Panel
(b): share pulled by how many repositories name the image.

Usage: python3 scripts/plot_pull_by_date.py [--out figures/k8s_pull]
"""

import argparse
import collections
import json

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

BAR = "#257de0"   # categorical slot 1 of the validated light-mode palette; one series, so no legend
TEXT, TEXT2, GRID, AXIS = "#0b0b0b", "#5f5f5f", "#e7e7e7", "#c2c2c2"


def shares(rows, key, order):
    got = collections.defaultdict(lambda: [0, 0])
    for r in rows:
        got[key(r)][0] += r["pulled"]
        got[key(r)][1] += 1
    return [(k, 100 * got[k][0] / got[k][1], got[k][1]) for k in order if got[k][1]]


def panel(ax, data, title, xlabel):
    xs = range(len(data))
    ax.bar(xs, [d[1] for d in data], width=0.62, color=BAR, linewidth=0)
    for x, (_, pct, n) in zip(xs, data):
        ax.text(x, pct + 2, f"{pct:.0f}%", ha="center", va="bottom", fontsize=8, color=TEXT)
        ax.text(x, -9, f"n={n}", ha="center", va="top", fontsize=7, color=TEXT2)
    ax.set_xticks(list(xs))
    ax.set_xticklabels([d[0] for d in data], fontsize=8, color=TEXT)
    ax.set_ylim(0, 108)
    ax.set_yticks([0, 25, 50, 75, 100])
    ax.set_yticklabels(["0", "25", "50", "75", "100%"], fontsize=8, color=TEXT2)
    ax.set_title(title, fontsize=9, color=TEXT, loc="left")
    ax.set_xlabel(xlabel, fontsize=8, color=TEXT2, labelpad=14)
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(AXIS)
    ax.tick_params(length=0)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--rows", default="results/k8s-image-pull-by-date.json")
    ap.add_argument("--out", default="figures/k8s_pull")
    args = ap.parse_args()
    with open(args.rows, encoding="utf-8") as handle:
        rows = json.load(handle)

    def year(r):
        y = r["latest"][:4]
        return "≤2020" if y <= "2020" else y

    def named(r):
        n = r["repos"]
        return "1" if n == 1 else "2" if n == 2 else "3 to 5" if n <= 5 else "6 or more"

    fig, axes = plt.subplots(1, 2, figsize=(7.2, 2.7), sharey=True)
    panel(axes[0], shares(rows, year, ["≤2020", "2021", "2022", "2023", "2024", "2025", "2026"]),
          "(a) Images that can still be pulled", "year the naming repository was last pushed")
    panel(axes[1], shares(rows, named, ["1", "2", "3 to 5", "6 or more"]),
          "(b) The same, by how widely the image is named", "repositories that name the image")
    fig.tight_layout()
    for ext in ("png", "svg"):
        fig.savefig(f"{args.out}.{ext}", dpi=200)
    print(f"wrote {args.out}.png and .svg")


if __name__ == "__main__":
    main()
