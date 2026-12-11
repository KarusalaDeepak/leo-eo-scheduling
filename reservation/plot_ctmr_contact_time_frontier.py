"""Plot CTMR and the optimistic fixed-reserve envelope at booked contact time."""
import argparse
import csv
from collections import defaultdict
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np


def read_csv(path):
    with path.open(newline="") as stream:
        return list(csv.DictReader(stream))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("result_dir", type=Path)
    args = parser.parse_args()
    fixed = read_csv(args.result_dir / "fixed_grid_workloads.csv")
    proposed = read_csv(args.result_dir / "ctmr_frontier_workloads.csv")
    summary = read_csv(args.result_dir / "paired_frontier_summary.csv")
    by_setting_and_limit = defaultdict(list)
    for row in fixed:
        by_setting_and_limit[row["cap_multiplier"], row["setting"]].append(row)
    fixed_x = [np.mean([float(row["reserved_seconds"]) for row in group])
               for group in by_setting_and_limit.values()]
    fixed_y = [np.mean([float(row["priority_fraction"]) for row in group])
               for group in by_setting_and_limit.values()]
    by_cap = defaultdict(list)
    for row in proposed:
        by_cap[float(row["cap_multiplier"])].append(row)
    x, ctmr, envelope = [], [], []
    for cap, group in sorted(by_cap.items()):
        valid = [row for row in group if row["frontier_priority_fraction"] != ""]
        if not valid:
            continue
        x.append(np.mean([float(row["ctmr_reserved_seconds"]) for row in valid]))
        ctmr.append(np.mean([float(row["ctmr_priority_fraction"]) for row in valid]))
        envelope.append(np.mean([float(row["frontier_priority_fraction"]) for row in valid]))
    primary = sorted((r for r in summary if r["metric"] == "priority_fraction"),
                     key=lambda row: float(row["cap_multiplier"]))
    fig, axes = plt.subplots(1, 2, figsize=(10.4, 4.2), layout="constrained")
    axes[0].scatter(fixed_x, fixed_y, color="#86929a", alpha=.5, s=17,
                    label="Fixed-reserve settings")
    axes[0].plot(x, envelope, "o-", color="#b05c37", linewidth=1.7,
                 label="Optimistic fixed envelope at or below CTMR time")
    axes[0].plot(x, ctmr, "s-", color="#1a6772", linewidth=1.8,
                 label="CTMR")
    axes[0].set(xlabel="Mean reserved link-seconds per workload",
                ylabel="On-time delivered priority fraction")
    axes[0].legend(loc="best", fontsize=8, frameon=False)
    axes[0].grid(alpha=.2)
    caps = [float(r["cap_multiplier"]) for r in primary]
    diff = [100 * float(r["difference"]) for r in primary]
    if all(r["lower95"] != "" for r in primary):
        lower = [100 * float(r["lower95"]) for r in primary]
        upper = [100 * float(r["upper95"]) for r in primary]
        axes[1].errorbar(caps, diff, yerr=[np.subtract(diff, lower),
                                          np.subtract(upper, diff)],
                         fmt="o-", color="#1a6772", capsize=3,
                         label="CTMR minus optimistic fixed")
    else:
        axes[1].plot(caps, diff, "o-", color="#1a6772")
    axes[1].axhline(0, color="#4a555b", linestyle="--", linewidth=1)
    axes[1].set(xlabel="CTMR contact-time limit / reference limit",
                ylabel="Paired priority difference (percentage points)")
    axes[1].grid(alpha=.2)
    fig.suptitle("Contact-time frontier audit (exploratory)", fontsize=12)
    fig.text(.5, -.025,
             "Every policy obeys the same per-run limit. The fixed envelope uses test outcomes and is diagnostic."
             " Intervals, when shown, are stratified paired 95% over workloads.",
             ha="center", fontsize=8)
    fig.savefig(args.result_dir / "ctmr_contact_time_frontier.pdf",
                bbox_inches="tight")
    fig.savefig(args.result_dir / "ctmr_contact_time_frontier.png", dpi=180,
                bbox_inches="tight")
    plt.close(fig)


if __name__ == "__main__":
    main()
