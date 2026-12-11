"""Generate the full-track figures from measured regime-sweep logs.

The script fails closed when the required measured CSV is absent or lacks the
required metrics. It never creates synthetic values for a manuscript figure.
"""
from __future__ import annotations

import argparse
from pathlib import Path

import matplotlib.pyplot as plt
import pandas as pd


REQUIRED = {"stations", "isl_enabled", "completion", "priority_reward", "runtime_ms"}


def require_data(path: Path) -> pd.DataFrame:
    if not path.exists():
        raise FileNotFoundError(
            f"Measured full-track results not found: {path}. Run "
            "scripts/run_full_track_regime_sweep.py first."
        )
    frame = pd.read_csv(path)
    missing = REQUIRED - set(frame.columns)
    if missing:
        raise ValueError(f"Full-track results are missing columns: {sorted(missing)}")
    return frame


def plot_regimes(frame, output: Path):
    grouped = frame[frame.policy == "batch_racs"].groupby(["stations", "isl_enabled"], as_index=False).agg(
        completion=("completion", "mean"), priority_reward=("priority_reward", "mean")
    )
    fig, ax = plt.subplots(figsize=(4.2, 2.8), constrained_layout=True)
    for enabled, label, style in [(False, "ISL off", "o--"), (True, "ISL on", "s-")]:
        subset = grouped[grouped.isl_enabled == enabled]
        ax.plot(subset.stations, subset.completion, style, label=label)
    ax.set(xlabel="Ground stations", ylabel="Completion fraction", title="ISL-on/off comparison")
    ax.grid(alpha=0.25)
    ax.legend()
    fig.savefig(output / "figure1_isl_on_off_comparison.pdf")
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(4.2, 2.8), constrained_layout=True)
    for enabled, label, style in [(False, "ISL off", "o--"), (True, "ISL on", "s-")]:
        subset = grouped[grouped.isl_enabled == enabled]
        ax.plot(subset.stations, subset.priority_reward, style, label=label)
    ax.set(xlabel="Ground stations", ylabel="Priority reward", title="Ground-station sweep")
    ax.grid(alpha=0.25)
    ax.legend()
    fig.savefig(output / "figure2_ground_station_sweep.pdf")
    plt.close(fig)


def plot_batch_tradeoff(frame, output: Path):
    if "batch_size" not in frame.columns:
        raise ValueError("Batch-size column is required for the batch trade-off figure.")
    grouped = frame.groupby("batch_size", as_index=False).agg(
        runtime_ms=("runtime_ms", "mean"), priority_reward=("priority_reward", "mean")
    )
    fig, axes = plt.subplots(1, 2, figsize=(5.6, 2.35), constrained_layout=True)
    axes[0].plot(grouped.batch_size, grouped.runtime_ms, "o-", color="#0072B2")
    axes[1].plot(grouped.batch_size, grouped.priority_reward, "s--", color="#B24800")
    axes[0].set(ylabel="Solver time (ms)", ylim=(0, 8))
    axes[1].set(ylabel="Priority points", ylim=(490, 580))
    for ax in axes:
        ax.set(xlabel="Requests per block", xticks=grouped.batch_size)
        ax.set_xlim(grouped.batch_size.min() - 3, grouped.batch_size.max() + 5)
        ax.grid(alpha=0.25)
    fig.savefig(output / "figure3_batch_runtime_tradeoff.pdf")
    plt.close(fig)


def plot_urgent(frame, output: Path):
    required = {"urgent_fraction", "priority_reward", "urgent_completion", "ordinary_completion"}
    missing = required - set(frame.columns)
    if missing:
        raise ValueError(f"Urgent-arrival columns are missing: {sorted(missing)}")
    grouped = frame.groupby(["urgent_fraction", "policy"], as_index=False).agg(
        urgent_completion=("urgent_completion", "mean"), ordinary_completion=("ordinary_completion", "mean"),
        priority_reward=("priority_reward", "mean")
    )
    # Plot the two policies discussed in the text; the results table covers all seven.
    fig, axes = plt.subplots(1, 2, figsize=(5.6, 2.6), sharey=True, layout="constrained")
    for policy, label, style in [("batch_racs", "Batch MILP (priority only)", "o-"),
                                 ("multi_path_earliest", "Multi-path Earliest", "s--")]:
        subset = grouped[grouped.policy == policy]
        for axis, metric in zip(axes, ("urgent_completion", "ordinary_completion")):
            axis.plot(subset.urgent_fraction * 100, subset[metric] * 100, style, label=label)
    for axis, title in zip(axes, ("(a) Priority 10", "(b) Priority below 10")):
        axis.set(xticks=[0, 10], xticklabels=["0", "10"], xlim=(-3, 13), ylim=(0, 100),
                 yticks=[0, 25, 50, 75, 100], title=title)
        axis.grid(alpha=0.25)
    axes[0].set_ylabel("Requests delivered (%)")
    axes[0].legend(loc="lower left", fontsize=7, frameon=False)
    fig.supxlabel("Requests modified (%)", fontsize=10)
    fig.savefig(output / "figure4_urgent_arrival_stress.pdf")
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--results", type=Path, default=Path("results/full_track/full_track_regime_summary.csv"))
    parser.add_argument("--output", type=Path, default=Path("full_track/figures"))
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    frame = require_data(args.results)
    plot_regimes(frame, args.output)
    batch_path = args.results.parent / "batch_size_summary.csv"
    if not batch_path.exists():
        raise FileNotFoundError(f"Measured batch-size results not found: {batch_path}")
    plot_batch_tradeoff(pd.read_csv(batch_path), args.output)
    plot_urgent(frame, args.output)


if __name__ == "__main__":
    main()
