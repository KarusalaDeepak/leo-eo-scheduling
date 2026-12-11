"""Matched four-factor scheduling decomposition on independent synthetic workloads.

For each generator/reservation cell, every selector and commitment method uses
the same frozen candidate pool. MILP modes optimize delivered priority, then
completion count; selector ranks are only a final tie-break. Results are not
orbital-field validation or evidence that any method will win elsewhere.
"""
from __future__ import annotations

import argparse
import csv
from dataclasses import asdict
from itertools import product
import hashlib
import json
from pathlib import Path
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "reservation"))
import matched_scheduler as m
import rolling_horizon_batch_scheduler as batch
import run_fixed_candidate_audit as audit
from run_matched_generator import Headroom, execution_plan, planning_view, synthetic_case
from run_reliability_pilot import Trials, success
from run_uacg_experiment import LEVELS, losses, reserve

GENERATORS = ("six_templates", "expanded", "satellite_enumeration")
SELECTORS = ("earliest", "fewest_relays", "racs")
COMMITMENTS = ("sequential", "block", "full_pool")
RESERVATIONS = ("none", "fixed", "quantile")
FACTOR_LEVELS = dict(generator=GENERATORS, selector=SELECTORS,
                     commitment=COMMITMENTS, reservation=RESERVATIONS)


def plan_key(plan):
    return (plan.task_id, tuple(map(tuple, plan.observations)),
            tuple(map(tuple, plan.deliveries)), tuple(map(tuple, plan.relays)))


def generate_pool(instance, generator):
    """Build one pool before any selector books contacts.

    Satellite enumeration forces each possible capture satellite through the
    existing direct-plan builder. It is a distinct option set, not an external
    optimizer or an exhaustive independent implementation of EO scheduling.
    """
    if generator not in GENERATORS:
        raise ValueError(generator)
    unique = {}
    empty = m.Ledger()
    for task in m.ordered_tasks(instance):
        views = [instance]
        if generator in ("expanded", "satellite_enumeration"):
            views.extend(dict(instance, force_relay=force, slot_offset=offset)
                         for force, offset in ((False, 10), (True, 0), (True, 10)))
        for view in views:
            for plan in m.candidate_plans(view, task, empty):
                if batch.physics_feasible(instance, plan):
                    unique.setdefault(plan_key(plan), plan)
        if generator == "satellite_enumeration":
            for plan in m.candidate_plans(instance, task, empty, single=True):
                if batch.physics_feasible(instance, plan):
                    unique.setdefault(plan_key(plan), plan)
    return tuple(unique.values())


def ranking_bonus(pool, selector):
    """Per-request ranks in [0, 1], used only after primary MILP objectives."""
    ranks = np.zeros(len(pool), dtype=float)
    groups = audit.by_task(pool)
    for indices in groups.values():
        values = []
        for index in indices:
            plan = pool[index]
            value = {"earliest": lambda: -plan.completion,
                     "fewest_relays": lambda: -len(plan.relays),
                     "racs": lambda: m.score(plan, m.REFERENCE_WEIGHTS)}[selector]()
            values.append((value, -plan.completion, plan.variant, index))
        order = sorted(values)
        for position, (_, _, _, index) in enumerate(order):
            ranks[index] = (position + 1) / len(order)
    return ranks


def select_pool(instance, pool, selector, commitment, time_limit, block_size):
    tasks = m.ordered_tasks(instance)
    if commitment == "sequential":
        indices = audit.sequential(instance, tasks, pool, selector)
        info = dict(optimal=None, gap=None, solver_seconds=0.0)
    else:
        constraints, _ = audit.pool_constraints(instance, pool)
        priority = {task["id"]: task["priority"] for task in tasks}
        n = len(tasks)
        # A priority point outweighs every completion and rank tie-break.
        objective = np.array([priority[p.task_id] * (n + 1) + 1
                              for p in pool], dtype=float)
        objective += ranking_bonus(pool, selector) / (n + 1)
        if commitment == "block":
            indices, blocks = audit.solve_blocks(tasks, pool, objective,
                                                  constraints, time_limit, block_size)
            if any(block["fallback_empty"] for block in blocks):
                raise RuntimeError("Block MILP returned no incumbent")
            info = dict(optimal=all(block["milp_optimal"] for block in blocks),
                        gap=max((block["mip_gap"] or 0.0) for block in blocks),
                        solver_seconds=sum(block["solver_seconds"] for block in blocks))
        elif commitment == "full_pool":
            indices, solved = audit.solve_model(objective, constraints, time_limit)
            if indices is None:
                raise RuntimeError("Full-pool MILP returned no incumbent")
            info = dict(optimal=solved["milp_optimal"], gap=solved["mip_gap"],
                        solver_seconds=solved["solver_seconds"])
        else:
            raise ValueError(commitment)
    selected = [pool[index] for index in indices]
    m.validate_schedule(instance, selected)
    return selected, info


def allowances():
    return dict(none=Headroom(), fixed=Headroom(.10, .03, 2),
                quantile=reserve("quantile", LEVELS["high"]))


def evaluate_instance(index, *, requests, draws, time_limit, block_size,
                      levels=FACTOR_LEVELS):
    physics = json.loads((ROOT / "parameters/full_track_physics.json").read_text())
    nominal = synthetic_case(index, physics)
    nominal["tasks"] = nominal["tasks"][:requests]
    nominal["downlink_guard_seconds"] = 10
    nominal["name"] = f"synthetic_{index}"
    nominal["stress"] = "high_synthetic_uncertainty"
    nominal["satellites"] = len(nominal["storage"])
    trials = Trials((20261211, "factorial", index), draws, None, "independent")
    priorities = {task["id"]: task["priority"] for task in nominal["tasks"]}
    rows = []
    for reservation in levels["reservation"]:
        planned, originals = planning_view(nominal, allowances()[reservation])
        for generator in levels["generator"]:
            pool = generate_pool(planned, generator)
            signature = audit.canonical_json([asdict(plan) for plan in pool])
            digest = hashlib.sha256(signature).hexdigest()
            for selector, commitment in product(levels["selector"],
                                                levels["commitment"]):
                chosen, info = select_pool(planned, pool, selector, commitment,
                                           time_limit, block_size)
                if hashlib.sha256(audit.canonical_json([asdict(p) for p in pool])).hexdigest() != digest:
                    raise RuntimeError("A policy mutated the shared candidate pool")
                physical = [execution_plan(plan, originals) for plan in chosen]
                m.validate_schedule(nominal, physical)
                delivered = {plan.task_id: float(success(
                    losses(nominal, plan, trials, LEVELS["high"])).mean())
                    for plan in physical}
                rows.append(dict(instance=index, generator=generator, selector=selector,
                                 commitment=commitment, reservation=reservation,
                                 pool_sha256=digest, pool_size=len(pool),
                                 offered=len(priorities), admitted=len(chosen),
                                 expected_completed=sum(delivered.values()),
                                 expected_priority=sum(priorities[task] * prob
                                                       for task, prob in delivered.items()),
                                 relayed=sum(bool(plan.relays) for plan in chosen),
                                 **info))
    return rows


def paired_effects(rows, *, levels=FACTOR_LEVELS, bootstraps=2000,
                   seed=20261211):
    """Paired marginal effects; resample independent workload IDs, not requests."""
    instance_ids = sorted({row["instance"] for row in rows})
    expected = np.prod([len(values) for values in levels.values()])
    by_instance = {index: [r for r in rows if r["instance"] == index]
                   for index in instance_ids}
    if any(len(group) != expected or len({tuple(row[key] for key in levels)
                                          for row in group}) != expected
           for group in by_instance.values()):
        raise ValueError("Incomplete factorial grid")
    rng = np.random.default_rng(seed)
    samples = rng.integers(0, len(instance_ids), (bootstraps, len(instance_ids)))
    effects = []
    for factor, values in levels.items():
        reference = values[0]
        for level in values[1:]:
            for metric in ("expected_completed", "expected_priority"):
                differences = []
                for index in instance_ids:
                    group = by_instance[index]
                    chosen = np.mean([r[metric] for r in group if r[factor] == level])
                    baseline = np.mean([r[metric] for r in group if r[factor] == reference])
                    differences.append(chosen - baseline)
                differences = np.array(differences)
                means = differences[samples].mean(axis=1)
                lo, hi = np.quantile(means, (.025, .975))
                effects.append(dict(factor=factor, level=level, reference=reference,
                                    metric=metric, instances=len(instance_ids),
                                    mean_difference=float(differences.mean()),
                                    lower95=float(lo), upper95=float(hi),
                                    wins=int(sum(differences > 1e-9)),
                                    ties=int(sum(abs(differences) <= 1e-9)),
                                    losses=int(sum(differences < -1e-9))))
    return effects


def mixed_effects(rows):
    """Fit the prespecified main-effects model with a workload random intercept."""
    import pandas as pd
    import statsmodels.formula.api as smf

    data = pd.DataFrame(rows)
    result = smf.mixedlm(
        "expected_priority ~ C(generator) + C(selector) + C(commitment) + C(reservation)",
        data, groups=data["instance"], re_formula="1"
    ).fit(reml=False, method="lbfgs", maxiter=500)
    intervals = result.conf_int()
    return [dict(term=term, estimate=float(result.params[term]),
                 lower95=float(intervals.loc[term, 0]),
                 upper95=float(intervals.loc[term, 1]),
                 p_value=float(result.pvalues[term]),
                 converged=bool(result.converged))
            for term in result.fe_params.index]


def write_csv(path, rows):
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--instances", type=int, default=30)
    parser.add_argument("--start-index", type=int, default=1000,
                        help="New seed family; older experiments used indices near zero")
    parser.add_argument("--requests", type=int, default=24)
    parser.add_argument("--draws", type=int, default=64)
    parser.add_argument("--time-limit", type=float, default=1.0)
    parser.add_argument("--block-size", type=int, default=20)
    parser.add_argument("--generator-levels", nargs="+", choices=GENERATORS,
                        default=list(GENERATORS))
    parser.add_argument("--selector-levels", nargs="+", choices=SELECTORS,
                        default=list(SELECTORS))
    parser.add_argument("--commitment-levels", nargs="+", choices=COMMITMENTS,
                        default=list(COMMITMENTS))
    parser.add_argument("--reservation-levels", nargs="+", choices=RESERVATIONS,
                        default=list(RESERVATIONS))
    args = parser.parse_args()
    if args.instances < 1 or args.requests < 1 or args.draws < 1 or args.block_size < 1:
        parser.error("Instance, request, draw, and block counts must be positive")
    levels = dict(generator=tuple(args.generator_levels),
                  selector=tuple(args.selector_levels),
                  commitment=tuple(args.commitment_levels),
                  reservation=tuple(args.reservation_levels))
    args.output.mkdir(parents=True, exist_ok=False)
    rows = []
    for index in range(args.start_index, args.start_index + args.instances):
        rows.extend(evaluate_instance(index, requests=args.requests, draws=args.draws,
                                     time_limit=args.time_limit, block_size=args.block_size,
                                     levels=levels))
        print(f"workload {index - args.start_index + 1}/{args.instances} complete", flush=True)
    write_csv(args.output / "factorial_runs.csv", rows)
    write_csv(args.output / "paired_effects.csv", paired_effects(rows, levels=levels))
    if args.instances >= 3:
        try:
            write_csv(args.output / "mixed_effects.csv", mixed_effects(rows))
        except (ImportError, ValueError, np.linalg.LinAlgError) as error:
            (args.output / "mixed_effects_error.txt").write_text(str(error) + "\n")
    (args.output / "protocol.json").write_text(json.dumps(dict(
        workload="Independent seeded synthetic_case draws, not orbital scenarios",
        instances=args.instances, start_index=args.start_index,
        requests=args.requests, draws=args.draws,
        time_limit=args.time_limit, block_size=args.block_size, levels=levels,
        uncertainty="High independent uniform contact errors; common draws per workload",
        primary_metric="Expected on-time delivered priority under shared trials",
        bootstrap_unit="workload", scope="Exploratory factorial audit"), indent=2) + "\n")


if __name__ == "__main__":
    main()
