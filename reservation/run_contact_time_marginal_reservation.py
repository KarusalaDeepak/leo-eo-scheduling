"""Evaluate contact-time-constrained marginal-gain reservation (CTMR).

CTMR chooses a reserve separately for each request from a declared menu. A
shadow price ranks the estimated priority gain against reserved link-seconds.
This is a sequential heuristic, not a solution of a global knapsack problem.
The comparator is a fixed reserve selected on separate development workloads.
"""
from __future__ import annotations

import argparse
import csv
from dataclasses import asdict
import json
from pathlib import Path
from time import perf_counter

import numpy as np

import run_matched_booking_budget as matched
from run_matched_generator import Headroom, execution_plan, planning_view
from run_reliability_pilot import Trials, m
from run_reserve_sensitivity import evaluate, execute_plan
from run_uacg_experiment import LEVELS, candidates


SEED = 20261211
PRICES = (0., .002, .005, .01, .02, .05, .10, .20)
STRESS_LEVELS = ("low", "moderate", "high")
CAP_MULTIPLIERS = (.75, 1., 1.25)
# Rounded development-only contact-time limits from the earlier matched
# experiment. Explicit constants keep this prototype runnable without its
# archived result directory. Every method receives the same stratum limit.
CONTACT_TIME_LIMITS = {"40_regular": 1700, "40_sparse": 1169,
                       "80_regular": 2782, "80_sparse": 2422}


def reserve_menu(uncertainty):
    """Use the same declared error ranges as the fixed-reserve comparator."""
    from math import ceil

    menu = [Headroom()]
    for q in (.50, .75, .90, .95, .99):
        menu.append(Headroom((2 * q - 1) * uncertainty.rate_fraction,
                             q * uncertainty.end_loss,
                             ceil((2 * q - 1) * uncertainty.setup_seconds)))
    return tuple(dict.fromkeys(menu))


def plan_key(plan):
    return (plan.task_id, tuple(map(tuple, plan.observations)),
            tuple(map(tuple, plan.deliveries)), tuple(map(tuple, plan.relays)))


def ctmr_schedule(nominal, uncertainty, cap, planning_seed, *, draws=64,
                  prices=PRICES, menu=None):
    """Choose the best *planning-draw* schedule from a predeclared price grid.

    Every price run starts from an empty ledger. Each run enforces the same
    aggregate contact-time limit and the same per-contact feasibility checks.
    Evaluation must use a different seed and fresh draws.
    """
    if cap < 0 or draws < 1 or not prices:
        raise ValueError("A nonnegative contact-time limit, draws and prices are required")
    menu = reserve_menu(uncertainty) if menu is None else tuple(menu)
    views = [planning_view(nominal, allowance) for allowance in menu]
    trials = Trials((SEED, "ctmr_planning", planning_seed), draws, None,
                    "independent")
    priorities = {task["id"]: task["priority"] for task in nominal["tasks"]}
    success_cache = {}
    candidates_checked = 0
    best = None
    start = perf_counter()
    for price in prices:
        ledger, physical_plans = m.Ledger(), []
        booked = predicted_priority = 0.
        for task in m.ordered_tasks(nominal):
            choice = None
            for allowance_index, (view, originals) in enumerate(views):
                for plan in candidates(view, task, ledger):
                    seconds = matched.booked_seconds(plan)
                    if seconds > cap - booked + 1e-9:
                        continue
                    physical = execution_plan(plan, originals)
                    key = plan_key(physical)
                    if key not in success_cache:
                        success_cache[key] = float(execute_plan(
                            nominal, physical, trials, uncertainty)[0].mean())
                    probability = success_cache[key]
                    candidates_checked += 1
                    value = task["priority"] * probability - price * seconds
                    rank = (value, probability, -seconds, -len(plan.relays),
                            -plan.completion, -allowance_index, plan.variant)
                    if choice is None or rank > choice[0]:
                        choice = (rank, plan, physical, probability, seconds)
            if choice is None or choice[0][0] <= 0:
                continue
            _, plan, physical, probability, seconds = choice
            m.commit(plan, ledger)
            physical_plans.append(physical)
            booked += seconds
            predicted_priority += priorities[task["id"]] * probability
        m.validate_schedule(nominal, physical_plans)
        if booked > cap + 1e-9:
            raise RuntimeError("CTMR exceeded the contact-time limit")
        rank = (predicted_priority, -booked, -price)
        if best is None or rank > best[0]:
            best = (rank, physical_plans, price, booked)
    _, plans, chosen_price, booked = best
    return plans, dict(price=chosen_price, booked_seconds=booked,
                       candidates_checked=candidates_checked,
                       planning_seconds=perf_counter() - start,
                       estimated_priority=best[0][0])


def heterogeneous_workload(spec):
    """Add predeclared payload heterogeneity equally for every policy."""
    nominal = matched.load_workload(spec)
    rng = np.random.default_rng(np.random.SeedSequence([SEED, spec[0], 41]))
    for task in nominal["tasks"]:
        task["atoms"][0]["volume"] = float(rng.choice(
            (.01, 1., 3., 20.), p=(.30, .35, .25, .10)))
    nominal["storage"] = {sat: max(32., capacity)
                          for sat, capacity in nominal["storage"].items()}
    return nominal


def workload_specs(offset, per_stratum):
    # Hundreds-separated indices avoid overlapping strata when repetitions > 10.
    return [(offset + 100 * group + rep, density, contact_mix)
            for group, (density, contact_mix) in enumerate(matched.STRATA)
            for rep in range(per_stratum)]


def tune_fixed(specs, multiplier, level, cap_by_stratum, *, draws):
    """Tune a constant reserve using the *same* price-based selector as CTMR."""
    options = reserve_menu(LEVELS[level])
    results = []
    for allowance in options:
        fractions, seconds = [], []
        for spec in specs:
            nominal = heterogeneous_workload(spec)
            cap = round(cap_by_stratum[f"{spec[1]}_{spec[2]}"] * multiplier)
            plans, info = ctmr_schedule(
                nominal, LEVELS[level], cap, (spec[0], multiplier, level),
                draws=max(8, draws // 4), menu=(allowance,))
            trials = Trials((SEED, "ctmr_development", spec[0], multiplier, level),
                            draws, None, "independent")
            priorities = {task["id"]: task["priority"] for task in nominal["tasks"]}
            points = sum(priorities[plan.task_id] * float(execute_plan(
                nominal, plan, trials, LEVELS[level])[0].mean()) for plan in plans)
            fractions.append(points / sum(priorities.values()))
            seconds.append(info["booked_seconds"])
        results.append(dict(allowance=allowance,
                            development_priority_fraction=float(np.mean(fractions)),
                            development_reserved_seconds=float(np.mean(seconds))))
    winner = max(results, key=lambda item: (item["development_priority_fraction"],
                                            -item["development_reserved_seconds"]))
    return winner["allowance"], results


def run_one(spec, multiplier, level, cap_by_stratum, fixed, *,
            planning_draws, evaluation_draws, match_realized_time=False):
    nominal = heterogeneous_workload(spec)
    cap = round(cap_by_stratum[f"{spec[1]}_{spec[2]}"] * multiplier)
    uncertainty = LEVELS[level]
    baseline, baseline_info = ctmr_schedule(
        nominal, uncertainty, cap, (spec[0], multiplier, level),
        draws=planning_draws, menu=(fixed,))
    proposed_limit = min(cap, baseline_info["booked_seconds"]) if match_realized_time else cap
    proposed, info = ctmr_schedule(
        nominal, uncertainty, proposed_limit, (spec[0], multiplier, level),
        draws=planning_draws)
    trials = Trials((SEED, "ctmr_evaluation", spec[0], multiplier, level),
                    evaluation_draws, None, "independent")
    priorities = {task["id"]: task["priority"] for task in nominal["tasks"]}
    rows = []
    for name, plans, selection in (("matched_tuned_fixed", baseline, baseline_info),
                                   ("ctmr", proposed, info)):
        metrics = evaluate(nominal, plans, trials, uncertainty)
        weighted = sum(priorities[plan.task_id] * float(execute_plan(
            nominal, plan, trials, uncertainty)[0].mean()) for plan in plans)
        if metrics["reserved_seconds"] > cap + 1e-9:
            raise RuntimeError("A policy exceeded the contact-time limit")
        rows.append(dict(case=spec[0], density=spec[1], contact_mix=spec[2],
                         cap_multiplier=multiplier, stress=level, method=name,
                         contact_time_limit_seconds=cap,
                         proposed_contact_time_limit_seconds=proposed_limit,
                         on_time_fraction=metrics["delivered"] / metrics["offered"],
                         priority_fraction=weighted / sum(priorities.values()),
                         delivered_priority=weighted,
                         offered_priority=sum(priorities.values()),
                         **metrics,
                         shadow_price=selection["price"],
                         planning_seconds=selection["planning_seconds"]))
    return rows


def paired_summary(rows, *, bootstraps=5000):
    rng = np.random.default_rng(SEED + 1)
    result = []
    for multiplier in sorted({r["cap_multiplier"] for r in rows}):
        for level in sorted({r["stress"] for r in rows}):
            subset = [r for r in rows if r["cap_multiplier"] == multiplier
                      and r["stress"] == level]
            lookup = {(r["case"], r["method"]): r for r in subset}
            cases = sorted({r["case"] for r in subset})
            strata = {case: (lookup[case, "ctmr"]["density"],
                              lookup[case, "ctmr"]["contact_mix"])
                      for case in cases}
            samples = []
            for stratum in sorted(set(strata.values())):
                ids = np.array([i for i, case in enumerate(cases)
                                if strata[case] == stratum])
                samples.append(rng.choice(ids, (bootstraps, len(ids))))
            sample = np.concatenate(samples, axis=1)
            for metric in ("priority_fraction", "on_time_fraction",
                           "reserved_seconds", "unused_gb"):
                diff = np.array([lookup[case, "ctmr"][metric] -
                                 lookup[case, "matched_tuned_fixed"][metric]
                                 for case in cases])
                lo, hi = np.quantile(diff[sample].mean(axis=1), (.025, .975))
                result.append(dict(cap_multiplier=multiplier, stress=level,
                                   metric=metric, workloads=len(cases),
                                   ctmr=float(np.mean([lookup[c, "ctmr"][metric]
                                                       for c in cases])),
                                   fixed=float(np.mean([lookup[c, "matched_tuned_fixed"][metric]
                                                        for c in cases])),
                                   difference=float(diff.mean()), lower95=float(lo),
                                   upper95=float(hi), wins=int((diff > 1e-9).sum()),
                                   ties=int((abs(diff) <= 1e-9).sum()),
                                   losses=int((diff < -1e-9).sum())))
    return result


def write_csv(path, rows):
    with path.open("x", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--per-stratum", type=int, default=15,
                        help="15 per stratum gives 60 independent workloads")
    parser.add_argument("--development-per-stratum", type=int, default=4)
    parser.add_argument("--test-offset", type=int, default=9000,
                        help="Seed-family offset; use a new value for a new test")
    parser.add_argument("--development-offset", type=int, default=10000)
    parser.add_argument("--planning-draws", type=int, default=64)
    parser.add_argument("--evaluation-draws", type=int, default=500)
    parser.add_argument("--stress", choices=(*STRESS_LEVELS, "all"), default="high")
    parser.add_argument("--cap", type=float, choices=CAP_MULTIPLIERS, default=1.)
    parser.add_argument("--match-realized-contact-time", action="store_true",
                        help="CTMR may book no more time than the matched fixed schedule")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    levels = STRESS_LEVELS if args.stress == "all" else (args.stress,)
    caps = CONTACT_TIME_LIMITS
    development = workload_specs(args.development_offset,
                                 args.development_per_stratum)
    test_specs = workload_specs(args.test_offset, args.per_stratum)
    if {spec[0] for spec in development} & {spec[0] for spec in test_specs}:
        raise ValueError("Development and test workload IDs overlap")
    selected = {}
    development_rows = []
    for level in levels:
        fixed, grid = tune_fixed(development, args.cap, level, caps,
                                 draws=args.evaluation_draws)
        selected[level] = fixed
        development_rows.extend(dict(stress=level, **asdict(row["allowance"]),
                                     priority_fraction=row["development_priority_fraction"],
                                     reserved_seconds=row["development_reserved_seconds"],
                                     selected=row["allowance"] == fixed)
                                for row in grid)
        print(f"development selected {level}: {fixed}", flush=True)
    rows = []
    for spec in test_specs:
        for level in levels:
            rows.extend(run_one(spec, args.cap, level, caps, selected[level],
                                planning_draws=args.planning_draws,
                                evaluation_draws=args.evaluation_draws,
                                match_realized_time=args.match_realized_contact_time))
        print(f"workload {spec[0]} completed", flush=True)
    manifest = dict(name="CTMR exploratory held-out comparison",
                    method="Contact-Time-Constrained Marginal-Gain Reservation",
                    workloads=test_specs,
                    development_workloads=development,
                    fixed_selection={level: asdict(value)
                                     for level, value in selected.items()},
                    contact_time_limits_seconds=caps, stress=levels,
                    contact_time_limit_source="predeclared rounded development-only "
                    "limits from the earlier matched-reservation experiment",
                    contact_time_multiplier=args.cap, reserve_menu_quantiles=
                    [0, .50, .75, .90, .95, .99], shadow_prices=PRICES,
                    match_realized_contact_time=args.match_realized_contact_time,
                    planning_draws=args.planning_draws,
                    evaluation_draws=args.evaluation_draws,
                    uncertainty="independent synthetic uniform contact errors",
                    note="The fixed reserve was tuned on separate workloads with the same "
                    "payload mix as the test set. Results remain synthetic and exploratory.")
    (args.out / "protocol.json").write_text(json.dumps(manifest, indent=2) + "\n")
    write_csv(args.out / "development_fixed_grid.csv", development_rows)
    write_csv(args.out / "workload_results.csv", rows)
    write_csv(args.out / "paired_summary.csv", paired_summary(rows))


if __name__ == "__main__":
    main()
