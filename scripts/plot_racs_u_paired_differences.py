#!/usr/bin/env python3
"""Plot high-stress, workload-paired RACS-U differences from archived results."""

from __future__ import annotations

import argparse
import csv
import math
from collections import defaultdict
from pathlib import Path

import matplotlib.pyplot as plt


GROUP_LABELS = {
    ("40", "regular"): "40 requests\nregular contacts",
    ("40", "sparse"): "40 requests\nsparse contacts",
    ("80", "regular"): "80 requests\nregular contacts",
    ("80", "sparse"): "80 requests\nsparse contacts",
}
COLORS = ["#0072B2", "#D55E00", "#009E73", "#CC79A7"]


def read_inputs(pairs_path: Path, summary_path: Path):
    with pairs_path.open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    points = [
        row for row in rows
        if row["level"] == "high" and row["comparator"] == "tuned_fixed"
    ]
    if len(points) != 24:
        raise ValueError(f"Expected 24 paired workloads, found {len(points)}")

    groups = defaultdict(list)
    for row in points:
        key = (row["density"], row["contact_mix"])
        if key not in GROUP_LABELS:
            raise ValueError(f"Unexpected workload group: {key}")
        groups[key].append((int(row["case"]), 100 * float(row["on_time_fraction"])))

    with summary_path.open(newline="", encoding="utf-8") as stream:
        summaries = list(csv.DictReader(stream))
    overall = next(
        row for row in summaries
        if row["level"] == "high"
        and row["comparator"] == "tuned_fixed"
        and row["metric"] == "on_time_fraction"
    )
    return groups, overall


def main() -> None:
    repo = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--pairs",
        type=Path,
        default=repo / "results/literature_reservations/held_out_pairs.csv",
    )
    parser.add_argument(
        "--summary",
        type=Path,
        default=repo / "results/literature_reservations/held_out_summary.csv",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=repo / "results/figures/racs_u_paired_differences.pdf",
    )
    args = parser.parse_args()
    groups, overall = read_inputs(args.pairs, args.summary)

    mean = 100 * float(overall["difference"])
    lower = 100 * float(overall["lower95"])
    upper = 100 * float(overall["upper95"])
    # Round the lower confidence limit outward to match the manuscript table.
    lower_display = math.floor(lower * 100) / 100

    fig, ax = plt.subplots(figsize=(7.1, 3.4), constrained_layout=True)
    positions = list(GROUP_LABELS)
    for x, key in enumerate(positions):
        values = sorted(groups[key])
        # Fixed offsets make the same six workloads appear in the same order.
        offsets = [-0.22, -0.13, -0.045, 0.045, 0.13, 0.22]
        if len(values) != len(offsets):
            raise ValueError(f"Expected six workloads in {key}, found {len(values)}")
        ax.scatter(
            [x + offset for offset in offsets],
            [value for _, value in values],
            s=34,
            color=COLORS[x],
            edgecolor="white",
            linewidth=0.55,
            zorder=3,
            label=GROUP_LABELS[key].replace("\n", " "),
        )

    ax.axhline(0, color="#444444", linewidth=1.0, linestyle="--", zorder=1)
    ax.axhspan(lower, upper, color="#0072B2", alpha=0.12, zorder=0)
    ax.axhline(mean, color="#0072B2", linewidth=1.7, zorder=2)
    ax.set_xticks(range(len(positions)), [GROUP_LABELS[key] for key in positions])
    ax.set_ylabel("On-time delivery difference (percentage points)")
    ax.set_xlabel("Held-out workload group")
    ax.set_ylim(-5.6, 2.6)
    ax.set_xlim(-0.48, 3.48)
    ax.grid(axis="y", color="#D9DDE2", linewidth=0.65)
    ax.set_axisbelow(True)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.text(
        0.99,
        0.97,
        f"Mean {mean:+.2f} pp; paired 95% CI [{lower_display:+.2f}, {upper:+.2f}] pp\n14 workload wins, 10 losses",
        transform=ax.transAxes,
        ha="right",
        va="top",
        fontsize=8.2,
        bbox={"boxstyle": "round,pad=0.35", "facecolor": "white", "edgecolor": "#B8C1CC"},
    )

    args.output.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(args.output, bbox_inches="tight")
    plt.close(fig)
    print(f"Saved paired-difference plot: {args.output}")


if __name__ == "__main__":
    main()
