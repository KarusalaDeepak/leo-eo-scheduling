"""Generate the compact diagnostics reported by the four-page camera-ready paper.

The audit has three deliberately separate parts:

1. Candidate multiplicity and selector disagreement are measured on one common
   ledger trajectory.  The trajectory commits the cross-fitted RACS choice;
   deterministic shadow selectors inspect exactly the same feasible pool before
   that commitment.  This is a local-choice diagnostic, not a comparison of the
   selectors' independently evolving schedules.
2. Delivery-mechanism usage is measured on the independently evaluated Full
   margin schedules.  The indicators overlap and therefore are descriptive,
   not an additive or causal decomposition of the completion gain.
3. The MILP summary reads the frozen-plan comparison produced by
   ``check_restricted_plan_optimum.py``.  That comparison is not a global bound
   for the dynamic scheduler.

The nine benchmark JSON files are not redistributed.  Their expected filename
set and SHA-256 values are enforced against the frozen data audit; the complete
outer-fold score/margin configuration file is also fingerprinted.
"""
from __future__ import annotations

import argparse
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path

import numpy as np

import matched_scheduler as m


SELECTORS = ("earliest", "margin", "congestion", "racs")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def plan_signature(plan: m.Plan) -> tuple:
    """Return the physical-action signature used for duplicate/disagreement checks."""
    return (tuple(plan.observations), tuple(plan.deliveries), tuple(plan.relays))


def load_fold_configs(path: Path) -> dict[int, dict]:
    rows = json.loads(path.read_text())
    configs = {int(row["heldout_satellites"]): row for row in rows}
    if not configs:
        raise ValueError("No fold configurations were found.")
    for size, config in configs.items():
        vector = config["weights"]
        if set(vector) != set(m.REFERENCE_WEIGHTS):
            raise ValueError(f"Invalid weight keys for fleet size {size}.")
        if not all(np.isfinite(value) and value >= 0 for value in vector.values()):
            raise ValueError(f"Invalid weight value for fleet size {size}.")
        m.MarginConfig(**config["margin"]).validate()
    return configs


def verified_dataset_paths(dataset_dir: Path, data_audit: Path) -> list[Path]:
    expected_rows = json.loads(data_audit.read_text())
    expected = {row["file"]: row["sha256"] for row in expected_rows}
    actual = {path.name: path for path in dataset_dir.glob("*.json")}
    if set(actual) != set(expected):
        missing = sorted(set(expected) - set(actual))
        unexpected = sorted(set(actual) - set(expected))
        raise ValueError(f"Dataset file set mismatch; missing={missing}, unexpected={unexpected}")
    mismatches = [name for name, digest in expected.items() if sha256(actual[name]) != digest]
    if mismatches:
        raise ValueError(f"Dataset SHA-256 mismatch: {sorted(mismatches)}")
    return [actual[name] for name in sorted(expected)]


def common_ledger_diagnostics(paths: list[Path], fold_configs: dict[int, dict]):
    rows = []
    pool_histogram = Counter()
    totals = Counter()
    for path in paths:
        base = m.load_instance(path, "combined")
        if base["satellites"] not in fold_configs:
            raise ValueError(f"No frozen fold configuration for {base['satellites']} satellites.")
        config = fold_configs[base["satellites"]]
        instance = m.load_instance(path, "combined", margin_config=config["margin"])
        weights = config["weights"]
        ledger = m.Ledger()
        accepted = []
        row = Counter({
            "tasks": len(instance["tasks"]),
            "nonempty_pools": 0,
            "multi_plan_pools": 0,
            "any_selector_disagreement": 0,
            "racs_vs_margin_disagreement": 0,
            "racs_vs_earliest_disagreement": 0,
            "earliest_vs_margin_disagreement": 0,
            "cross_fitted_racs_completed": 0,
        })
        for task in m.ordered_tasks(instance):
            plans = m.candidate_plans(instance, task, ledger)
            pool_histogram[len(plans)] += 1
            if not plans:
                continue
            row["nonempty_pools"] += 1
            row["multi_plan_pools"] += len(plans) > 1
            chosen = {
                selector: m.select(
                    plans,
                    selector,
                    np.random.default_rng(0),
                    weights=weights if selector == "racs" else None,
                )
                for selector in SELECTORS
            }
            signatures = {name: plan_signature(plan) for name, plan in chosen.items()}
            row["any_selector_disagreement"] += len(set(signatures.values())) > 1
            row["racs_vs_margin_disagreement"] += signatures["racs"] != signatures["margin"]
            row["racs_vs_earliest_disagreement"] += signatures["racs"] != signatures["earliest"]
            row["earliest_vs_margin_disagreement"] += signatures["earliest"] != signatures["margin"]
            plan = chosen["racs"]
            m.commit(plan, ledger)
            accepted.append(plan)
        m.validate_schedule(instance, accepted)
        row["cross_fitted_racs_completed"] = len(accepted)
        rows.append({"instance": instance["name"], "satellites": instance["satellites"], **row})
        totals.update(row)
    return rows, dict(totals), dict(sorted(pool_histogram.items()))


def mechanism_counts(plans: list[m.Plan]) -> dict[str, int]:
    """Count overlapping mechanism-use indicators among completed requests."""
    return {
        "completed_requests": len(plans),
        "multiple_s2g_windows": sum(len(plan.deliveries) > 1 for plan in plans),
        "multiple_observing_satellites": sum(
            len({observation[1] for observation in plan.observations}) > 1 for plan in plans
        ),
        "one_hop_relay_used": sum(bool(plan.relays) for plan in plans),
        "relay_transfers": sum(len(plan.relays) for plan in plans),
        "same_transmitter_multiple_s2g_windows": sum(
            any(
                sum(delivery[0] == satellite for delivery in plan.deliveries) > 1
                for satellite in {delivery[0] for delivery in plan.deliveries}
            )
            for plan in plans
        ),
    }


def full_margin_mechanisms(paths: list[Path]):
    all_plans = []
    per_instance = []
    for path in paths:
        instance = m.load_instance(path, "combined")
        _, plans = m.evaluate(instance, policy="margin")
        counts = mechanism_counts(plans)
        per_instance.append({"instance": instance["name"], "tasks": len(instance["tasks"]), **counts})
        all_plans.extend(plans)
    return per_instance, mechanism_counts(all_plans)


def completion_aggregation(rows: list[dict], completed_key: str) -> dict[str, float | int | str]:
    """Distinguish the paper's equal-scenario mean from pooled request completion."""
    if not rows or any(int(row["tasks"]) <= 0 for row in rows):
        raise ValueError("Completion aggregation requires nonempty scenarios with positive task counts.")
    tasks = sum(int(row["tasks"]) for row in rows)
    completed = sum(int(row[completed_key]) for row in rows)
    return {
        "scenario_count": len(rows),
        "total_requests": tasks,
        "completed_requests": completed,
        "macro_mean_completion": sum(
            int(row[completed_key]) / int(row["tasks"]) for row in rows
        ) / len(rows),
        "pooled_request_completion": completed / tasks,
        "primary_reported_aggregation": "unweighted mean of per-scenario completion fractions",
    }


def summarize_milp_rows(rows: list[dict[str, str]]) -> dict[str, float | int]:
    nonempty = [row for row in rows if int(float(row["plans"])) > 0]
    successful = [row for row in rows if row["success"].lower() == "true"]
    completion_differences = [
        float(row["milp_completion"]) - float(row["frozen_greedy_completion"])
        for row in rows
    ]
    return {
        "cases": len(rows),
        "nonempty_cases": len(nonempty),
        "successful_cases": len(successful),
        "zero_reported_mip_gap_nonempty_cases": sum(float(row["mip_gap"]) == 0 for row in nonempty),
        "milp_reward_higher_nonempty_cases": sum(
            float(row["milp_reward"]) > float(row["frozen_greedy_reward"]) for row in nonempty
        ),
        "milp_completion_higher_nonempty_cases": sum(
            float(row["milp_completion"]) > float(row["frozen_greedy_completion"])
            for row in nonempty
        ),
        "mean_completion_difference_percentage_points_all_cases":
            100 * sum(completion_differences) / len(completion_differences),
        "largest_instance_combined_milp_reward": max(
            float(row["milp_reward"])
            for row in rows
            if row["stress"] == "combined" and int(float(row["satellites"])) == 40
        ),
        "largest_instance_combined_greedy_reward": max(
            float(row["frozen_greedy_reward"])
            for row in rows
            if row["stress"] == "combined" and int(float(row["satellites"])) == 40
        ),
    }


def read_milp_summary(path: Path):
    with path.open(newline="") as handle:
        rows = list(csv.DictReader(handle))
    if not rows:
        raise ValueError("MILP comparison file is empty.")
    return summarize_milp_rows(rows)


def write_instance_csv(path: Path, rows: list[dict]):
    fields = sorted({key for row in rows for key in row})
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset-dir", type=Path, required=True)
    parser.add_argument(
        "--score-fold-configs",
        type=Path,
        default=Path("results/parameter_robustness_complete_2026-11-02/score_fold_configs.json"),
    )
    parser.add_argument(
        "--data-audit",
        type=Path,
        default=Path("results/reviewer_revision/data_audit.json"),
    )
    parser.add_argument(
        "--milp-csv",
        type=Path,
        default=Path("results/reviewer_revision/restricted_plan_optimum.csv"),
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("results/camera_ready_diagnostics"),
    )
    args = parser.parse_args()
    paths = verified_dataset_paths(args.dataset_dir, args.data_audit)
    configs = load_fold_configs(args.score_fold_configs)
    common_rows, common_totals, histogram = common_ledger_diagnostics(paths, configs)
    mechanism_rows, mechanism_totals = full_margin_mechanisms(paths)
    milp = read_milp_summary(args.milp_csv)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    write_instance_csv(args.output_dir / "common_ledger_by_instance.csv", common_rows)
    write_instance_csv(args.output_dir / "full_margin_mechanisms_by_instance.csv", mechanism_rows)
    payload = {
        "scope": {
            "stress": "combined",
            "candidate_audit_trajectory": "cross-fitted RACS",
            "shadow_selectors": list(SELECTORS),
            "mechanism_policy": "Full margin",
            "warning": (
                "Shadow-selector disagreement is a same-pool local diagnostic. "
                "Mechanism indicators overlap and are not a causal decomposition. "
                "The MILP uses a frozen empty-ledger plan pool and is not a global bound."
            ),
        },
        "inputs": {
            "datasets": {path.name: sha256(path) for path in paths},
            "data_audit": {"path": str(args.data_audit), "sha256": sha256(args.data_audit)},
            "score_fold_configs": {
                "path": str(args.score_fold_configs),
                "sha256": sha256(args.score_fold_configs),
            },
            "milp_csv": {"path": str(args.milp_csv), "sha256": sha256(args.milp_csv)},
        },
        "common_ledger": {
            "totals": common_totals,
            "candidate_pool_size_histogram": {str(key): value for key, value in histogram.items()},
        },
        "full_margin_mechanisms": mechanism_totals,
        "completion_aggregation": {
            "cross_fitted_racs": completion_aggregation(common_rows, "cross_fitted_racs_completed"),
            "full_margin": completion_aggregation(mechanism_rows, "completed_requests"),
            "warning": "Macro means give each scenario equal weight; pooled rates give each request equal weight.",
        },
        "frozen_plan_milp": milp,
    }
    output = args.output_dir / "camera_ready_diagnostics.json"
    output.write_text(json.dumps(payload, indent=2) + "\n")
    print(json.dumps(payload, indent=2))


if __name__ == "__main__":
    main()
