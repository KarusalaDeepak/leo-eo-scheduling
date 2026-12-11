"""Audit CTMR against a fixed-reserve contact-time frontier.

The fixed frontier is an optimistic, test-outcome envelope over 100 published
grid settings plus the CTMR reserve menu. It is diagnostic, not a deployable
policy: selecting its best point from held-out outcomes would leak test data.
"""
from __future__ import annotations

import argparse
import csv
from dataclasses import asdict
from itertools import combinations
import json
from pathlib import Path

import numpy as np

from run_contact_time_marginal_reservation import (
    CONTACT_TIME_LIMITS, PRICES, SEED, ctmr_schedule, heterogeneous_workload,
    reserve_menu, workload_specs,
)
from run_matched_booking_budget import fixed_grid
from run_reliability_pilot import Trials
from run_reserve_sensitivity import evaluate, execute_plan
from run_uacg_experiment import LEVELS


CAP_MULTIPLIERS = (.50, .625, .75, .875, 1., 1.125, 1.25, 1.375, 1.50)


def fixed_settings(uncertainty):
    """Include the 100-way grid and the proposed method's own allowances."""
    return tuple(dict.fromkeys((*fixed_grid(), *reserve_menu(uncertainty))))


def outcome(nominal, plans, trials, uncertainty):
    metrics = evaluate(nominal, plans, trials, uncertainty)
    priorities = {task["id"]: task["priority"] for task in nominal["tasks"]}
    points = sum(priorities[plan.task_id] * float(execute_plan(
        nominal, plan, trials, uncertainty)[0].mean()) for plan in plans)
    return dict(priority_fraction=points / sum(priorities.values()),
                on_time_fraction=metrics["delivered"] / metrics["offered"],
                reserved_seconds=metrics["reserved_seconds"])


def optimistic_fixed_at_time(fixed_rows, target_seconds):
    """Best fixed-rule mixture at no more than target expected time.

    A fixed schedule that books less time must remain eligible; forcing exact
    equality would favor a less efficient method. A mixture can interpolate
    across the target. The maximization uses test outcomes, so it is an
    optimistic diagnostic envelope rather than a deployable selected policy.
    """
    rows = [dict(reserved_seconds=0., priority_fraction=0.,
                 on_time_fraction=0., method="reject_all", setting="none"),
            *fixed_rows]
    best = None
    for row in rows:
        if row["reserved_seconds"] <= target_seconds + 1e-9:
            candidate = (row["priority_fraction"], row["on_time_fraction"],
                         row["setting"], row["setting"], 1.)
            if best is None or candidate[:2] > best[:2]:
                best = candidate
    for left, right in combinations(rows, 2):
        a, b = left["reserved_seconds"], right["reserved_seconds"]
        if not min(a, b) - 1e-9 <= target_seconds <= max(a, b) + 1e-9:
            continue
        if abs(a - b) < 1e-9:
            if abs(target_seconds - a) > 1e-9:
                continue
            weight = 1. if left["priority_fraction"] >= right["priority_fraction"] else 0.
        else:
            weight = (target_seconds - b) / (a - b)
        priority = (weight * left["priority_fraction"] +
                    (1 - weight) * right["priority_fraction"])
        completion = (weight * left["on_time_fraction"] +
                      (1 - weight) * right["on_time_fraction"])
        candidate = (priority, completion, left["setting"], right["setting"],
                     float(weight))
        if best is None or candidate[:2] > best[:2]:
            best = candidate
    return dict(priority_fraction=best[0], on_time_fraction=best[1],
                left_setting=best[2], right_setting=best[3], left_weight=best[4])


def paired_summary(rows, bootstraps=5000):
    """Resample workloads within density/contact-mix strata, never draws."""
    rng = np.random.default_rng(SEED + 43)
    summary = []
    for multiplier in sorted({r["cap_multiplier"] for r in rows}):
        subset = [r for r in rows if r["cap_multiplier"] == multiplier
                  and r["frontier_priority_fraction"] != ""]
        groups = sorted({(r["density"], r["contact_mix"]) for r in subset})
        if not subset:
            continue
        samples = [rng.choice(np.array([i for i, row in enumerate(subset)
                                        if (row["density"], row["contact_mix"]) == group]),
                              (bootstraps, sum((row["density"], row["contact_mix"]) == group
                                               for row in subset))) for group in groups]
        can_interval = all(group.shape[1] >= 2 for group in samples)
        sample = np.concatenate(samples, axis=1) if can_interval else None
        for metric in ("priority_fraction", "on_time_fraction"):
            delta = np.array([r[f"ctmr_{metric}"] - r[f"frontier_{metric}"]
                              for r in subset])
            lo, hi = (np.quantile(delta[sample].mean(axis=1), (.025, .975))
                      if can_interval else ("", ""))
            summary.append(dict(cap_multiplier=multiplier, metric=metric,
                                workloads=len(subset), ctmr=float(np.mean(
                                    [r[f"ctmr_{metric}"] for r in subset])),
                                optimistic_fixed=float(np.mean(
                                    [r[f"frontier_{metric}"] for r in subset])),
                                difference=float(delta.mean()), lower95=lo,
                                upper95=hi, wins=int((delta > 1e-9).sum()),
                                ties=int((abs(delta) <= 1e-9).sum()),
                                losses=int((delta < -1e-9).sum())))
    return summary


def write_csv(path, rows):
    with path.open("x", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def reanalyze_existing(source, destination):
    """Recompute the envelope without repeating expensive schedule generation."""
    with (source / "fixed_grid_workloads.csv").open(newline="") as stream:
        fixed = list(csv.DictReader(stream))
    with (source / "ctmr_frontier_workloads.csv").open(newline="") as stream:
        proposed = list(csv.DictReader(stream))
    lookup = {}
    for row in fixed:
        key = (row["case"], row["cap_multiplier"])
        lookup.setdefault(key, []).append(dict(
            setting=row["setting"],
            reserved_seconds=float(row["reserved_seconds"]),
            priority_fraction=float(row["priority_fraction"]),
            on_time_fraction=float(row["on_time_fraction"])))
    for row in proposed:
        key = (row["case"], row["cap_multiplier"])
        frontier = optimistic_fixed_at_time(
            lookup[key], float(row["ctmr_reserved_seconds"]))
        row.update(frontier_priority_fraction=frontier["priority_fraction"],
                   frontier_on_time_fraction=frontier["on_time_fraction"],
                   frontier_left_setting=frontier["left_setting"],
                   frontier_right_setting=frontier["right_setting"],
                   frontier_left_weight=frontier["left_weight"])
        for name in ("cap_multiplier", "ctmr_priority_fraction",
                     "ctmr_on_time_fraction"):
            row[name] = float(row[name])
    manifest = json.loads((source / "protocol.json").read_text())
    manifest["reanalyzed_from"] = str(source)
    manifest["frontier_rule"] = "best priority with no more expected booked time"
    (destination / "protocol.json").write_text(json.dumps(manifest, indent=2) + "\n")
    write_csv(destination / "fixed_grid_workloads.csv", fixed)
    write_csv(destination / "ctmr_frontier_workloads.csv", proposed)
    write_csv(destination / "paired_frontier_summary.csv", paired_summary(proposed))


def run_workload(spec, uncertainty, planning_draws, evaluation_draws,
                 cap_multipliers):
    nominal = heterogeneous_workload(spec)
    reference = CONTACT_TIME_LIMITS[f"{spec[1]}_{spec[2]}"]
    trials = Trials((SEED, "ctmr_frontier_evaluation", spec[0]),
                    evaluation_draws, None, "independent")
    settings = fixed_settings(uncertainty)
    all_fixed_rows = []
    proposed_rows = []
    for multiplier in cap_multipliers:
        limit = round(reference * multiplier)
        fixed_rows = []
        for index, allowance in enumerate(settings):
            plans, info = ctmr_schedule(nominal, uncertainty, limit,
                                        (spec[0], "frontier"), draws=planning_draws,
                                        menu=(allowance,))
            measured_fixed = outcome(nominal, plans, trials, uncertainty)
            if measured_fixed["reserved_seconds"] > limit + 1e-9:
                raise RuntimeError("A fixed setting exceeded its contact-time limit")
            fixed_rows.append(dict(case=spec[0], density=spec[1],
                                   contact_mix=spec[2], cap_multiplier=multiplier,
                                   contact_time_limit_seconds=limit,
                                   method="fixed", setting=f"fixed_{index:03}",
                                   **asdict(allowance), **measured_fixed,
                                   planning_seconds=info["planning_seconds"]))
        all_fixed_rows.extend(fixed_rows)
        plans, info = ctmr_schedule(nominal, uncertainty, limit,
                                    (spec[0], "frontier"), draws=planning_draws)
        measured = outcome(nominal, plans, trials, uncertainty)
        booked = measured["reserved_seconds"]
        if booked > limit + 1e-9:
            raise RuntimeError("CTMR exceeded its contact-time limit")
        frontier = optimistic_fixed_at_time(fixed_rows, booked)
        proposed_rows.append(dict(case=spec[0], density=spec[1],
                                  contact_mix=spec[2], cap_multiplier=multiplier,
                                  reference_limit_seconds=reference,
                                  contact_time_limit_seconds=limit,
                                  ctmr_booked_to_limit=booked / limit,
                                  ctmr_limit_binding=booked >= limit - 1e-9,
                                  ctmr_priority_fraction=measured["priority_fraction"],
                                  ctmr_on_time_fraction=measured["on_time_fraction"],
                                  ctmr_reserved_seconds=booked,
                                  frontier_priority_fraction=(frontier or {}).get(
                                      "priority_fraction", ""),
                                  frontier_on_time_fraction=(frontier or {}).get(
                                      "on_time_fraction", ""),
                                  frontier_left_setting=(frontier or {}).get(
                                      "left_setting", ""),
                                  frontier_right_setting=(frontier or {}).get(
                                      "right_setting", ""),
                                  frontier_left_weight=(frontier or {}).get(
                                      "left_weight", ""),
                                  planning_seconds=info["planning_seconds"]))
    return all_fixed_rows, proposed_rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--per-stratum", type=int, default=15)
    parser.add_argument("--test-offset", type=int, default=21000)
    parser.add_argument("--planning-draws", type=int, default=64)
    parser.add_argument("--evaluation-draws", type=int, default=500)
    parser.add_argument("--stress", choices=tuple(LEVELS), default="high")
    parser.add_argument("--reanalyze-existing", type=Path,
                        help="Recompute corrected envelope from saved raw workload CSVs")
    parser.add_argument("--cap-multipliers", nargs="+", type=float,
                        default=CAP_MULTIPLIERS,
                        help="Use all nine by default; a small subset is a pilot only")
    args = parser.parse_args()
    if args.per_stratum < 1 or args.planning_draws < 1 or args.evaluation_draws < 1:
        parser.error("per-stratum and draw counts must be positive")
    if any(not .5 <= cap <= 1.5 for cap in args.cap_multipliers):
        parser.error("cap multipliers must be between 0.5 and 1.5")
    args.out.mkdir(parents=True, exist_ok=False)
    if args.reanalyze_existing is not None:
        reanalyze_existing(args.reanalyze_existing, args.out)
        return
    uncertainty = LEVELS[args.stress]
    settings = fixed_settings(uncertainty)
    manifest = dict(analysis="exploratory contact-time frontier",
                    test_outcome_envelope="optimistic diagnostic, not a deployable baseline",
                    stress=args.stress, workload_specs=workload_specs(args.test_offset,
                                                                     args.per_stratum),
                    cap_multipliers=args.cap_multipliers,
                    contact_time_limits=CONTACT_TIME_LIMITS,
                    fixed_settings=[asdict(s) for s in settings], prices=PRICES,
                    planning_draws=args.planning_draws,
                    evaluation_draws=args.evaluation_draws,
                    independent_unit="workload, stratified by density/contact mix")
    (args.out / "protocol.json").write_text(json.dumps(manifest, indent=2) + "\n")
    fixed, proposed = [], []
    for spec in manifest["workload_specs"]:
        a, b = run_workload(spec, uncertainty, args.planning_draws,
                            args.evaluation_draws, args.cap_multipliers)
        fixed.extend(a)
        proposed.extend(b)
        print(f"workload {spec[0]} completed", flush=True)
    write_csv(args.out / "fixed_grid_workloads.csv", fixed)
    write_csv(args.out / "ctmr_frontier_workloads.csv", proposed)
    write_csv(args.out / "paired_frontier_summary.csv", paired_summary(proposed))


if __name__ == "__main__":
    main()
