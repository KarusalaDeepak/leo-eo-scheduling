"""Summarize the fixed overlay design, not a sample of independent deployments."""
import argparse
from pathlib import Path

import pandas as pd


NAMES = {
    "single_sat_greedy": "Single-Sat Greedy",
    "multi_path_earliest": "Multi-Path Earliest",
    "multi_path_margin": "Multi-Path Margin",
    "multi_path_racs": "Multi-Path RACS",
    "batch_racs": "Batch MILP (priority only)",
    "batch_earliest": "Batch MILP (earliest)",
    "batch_margin": "Batch MILP (margin)",
}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--results", type=Path, default=Path("results/journal_timing/full_track_regime_summary.csv"))
    parser.add_argument("--output", type=Path, default=Path("full_track/full_track_table.tex"))
    args = parser.parse_args()
    frame = pd.read_csv(args.results)
    keys = ["policy", "stations", "isl_enabled", "urgent_fraction"]
    expected = pd.MultiIndex.from_product([NAMES, [1, 2, 4, 8], [False, True], [0, 0.1]], names=keys)
    if frame.duplicated(keys).any() or not frame.set_index(keys).index.sort_values().equals(expected.sort_values()):
        raise ValueError("Expected one observation per policy and overlay configuration.")
    lines = [r"\begin{tabular}{@{}lrrrrr@{}}\toprule",
             r"Policy & Completion & Min--max & Priority points & Urgent completion & Evaluation (ms)\\\midrule"]
    for key, label in NAMES.items():
        group = frame[frame.policy == key]
        c = group.completion
        lines.append(f"{label} & {c.mean():.3f} & {c.min():.2f}--{c.max():.2f} & "
                     f"{group.priority_reward.mean():.1f} & {group.urgent_completion.mean():.3f} & "
                     f"{group.evaluation_ms.mean():.1f}" + r"\\")
    args.output.write_text("\n".join(lines + [r"\bottomrule\end{tabular}", ""]))


if __name__ == "__main__":
    main()
