"""Rolling-horizon batch MILP scheduler for deterministic EO scheduling.

The module reuses the validated six-plan generator in ``matched_scheduler``.
Unlike the historical sequential scheduler, it selects a compatible subset of
plans for a small batch before committing any reservation. Optional physics
fields are deterministic and are read from an instance's ``physics`` block;
when absent, the legacy benchmark assumptions are preserved.
"""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path
import argparse
import json
import time

import numpy as np
import pandas as pd
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import lil_matrix

import matched_scheduler as m


def _physics(instance):
    raw = instance.get("raw", {})
    block = raw.get("physics", {})
    satellites = raw.get("satellites", [])
    per_sat = {s["id"]: dict(s.get("physics", {})) for s in satellites}
    for sat in per_sat:
        per_sat[sat].setdefault("initial_soc_wh", float(block.get("default_initial_soc_wh", float("inf"))))
        per_sat[sat].setdefault("battery_capacity_wh", float(block.get("default_battery_capacity_wh", float("inf"))))
    return {
        "slew_seconds": float(block.get("slew_seconds", 0.0)),
        "s2g_capacity_factor": float(block.get("s2g_capacity_factor", 1.0)),
        "isl_capacity_factor": float(block.get("isl_capacity_factor", 1.0)),
        "capture_energy_wh_per_second": float(block.get("capture_energy_wh_per_second", 0.0)),
        "tx_energy_wh_per_gb": float(block.get("tx_energy_wh_per_gb", 0.0)),
        "relay_energy_wh_per_gb": float(block.get("relay_energy_wh_per_gb", 0.0)),
        "per_sat": per_sat,
    }


def physics_feasible(instance, plan):
    """Apply deterministic slew, capacity/SINR, and battery checks to a plan."""
    cfg = _physics(instance)
    if not 0.0 < cfg["s2g_capacity_factor"] <= 1.0:
        raise ValueError("physics.s2g_capacity_factor must be in (0, 1].")
    if not 0.0 < cfg["isl_capacity_factor"] <= 1.0:
        raise ValueError("physics.isl_capacity_factor must be in (0, 1].")

    obs_by_sat = defaultdict(list)
    energy = defaultdict(float)
    for atom_id, sat, begin, end, _ in plan.observations:
        obs_by_sat[sat].append((begin, end))
        energy[sat] += (end - begin) * cfg["capture_energy_wh_per_second"]
    for sat, rows in obs_by_sat.items():
        rows.sort()
        for (_, previous_end), (begin, _) in zip(rows, rows[1:]):
            if begin - previous_end < cfg["slew_seconds"] - 1e-9:
                return False
    for sat, gs, begin, end, rate, amount in plan.deliveries:
        tx_seconds = end - begin - instance.get("downlink_guard_seconds", 0)
        if amount > rate * tx_seconds * cfg["s2g_capacity_factor"] / 8.0 + 1e-9:
            return False
        energy[sat] += amount * cfg["tx_energy_wh_per_gb"]
    for sat, relay, begin, end, rate, amount in plan.relays:
        if amount > rate * (end - begin) * cfg["isl_capacity_factor"] / 8.0 + 1e-9:
            return False
        energy[sat] += amount * cfg["relay_energy_wh_per_gb"]
        energy[relay] += amount * cfg["relay_energy_wh_per_gb"]
    for sat, used in energy.items():
        params = cfg["per_sat"].get(sat, {})
        if "initial_soc_wh" in params and used > float(params["initial_soc_wh"]) + 1e-9:
            return False
    return True


def _cliques(rows):
    """Create interval-overlap constraints without assuming a time grid."""
    result = set()
    for t in sorted({b for _, b, _ in rows}):
        clique = tuple(sorted(i for i, b, e in rows if b <= t < e))
        if len(clique) > 1:
            result.add(clique)
    return result


def solve_batch(instance, tasks, ledger, policy="batch_racs", time_limit=1.0):
    """Select at most one compatible candidate per task in one MILP batch."""
    plans = []
    by_task = defaultdict(list)
    counts = dict(relay_generated=0, relay_screened=0, relay_selected=0)
    for task in tasks:
        # Retain the original pool. In the bounded expansion, expose one
        # delayed ground slot and a forced one-hop alternative for each template.
        modes = [(False, 0)]
        if instance.get('expand_pool'):
            step = instance['alternate_offset']
            modes += [(False, step), (True, 0), (True, step)]
        candidates = {}
        for force, offset in modes:
            if force and not instance['isl']:
                continue
            view = dict(instance, force_relay=force, slot_offset=offset)
            for plan in m.candidate_plans(view, task, ledger):
                signature = tuple(map(tuple,(plan.observations,plan.deliveries,plan.relays)))
                candidates.setdefault(signature, plan)
        for plan in candidates.values():
            counts['relay_generated'] += bool(plan.relays)
            if physics_feasible(instance, plan):
                counts['relay_screened'] += bool(plan.relays)
                by_task[task["id"]].append(len(plans))
                plans.append(plan)
    if not plans:
        return [], {"plans": 0, "status": 0, "runtime_ms": 0.0, **counts}

    constraints = []
    for indices in by_task.values():
        constraints.append(({i: 1.0 for i in indices}, 1.0))
    resources = defaultdict(list)
    for i, plan in enumerate(plans):
        for key, begin, end in plan.reservations:
            resources[key].append((i, begin, end))
    for rows in resources.values():
        for clique in _cliques(rows):
            constraints.append(({i: 1.0 for i in clique}, 1.0))

    # Enforce storage bounds at every event epoch, including the committed
    # ledger state. Positive events create onboard data and negative events
    # consume it. This prevents the batch solver from creating impossible
    # cross-request buffer traces.
    for sat, capacity in instance["storage"].items():
        events = defaultdict(list)
        for t, amount in ledger.storage.get(sat, []):
            events[t].append((None, amount))
        for i, plan in enumerate(plans):
            for event_sat, t, amount in plan.events:
                if event_sat == sat:
                    events[t].append((i, amount))
        baseline = 0.0
        cumulative = defaultdict(float)
        for t in sorted(events):
            for index, amount in events[t]:
                if index is None:
                    baseline += amount
                else:
                    cumulative[index] += amount
            if cumulative:
                # Buffer bounds apply to the cumulative payload level, not to
                # the individual event at the current timestamp.
                constraints.append((dict(cumulative), capacity - baseline))
                constraints.append(({i: -v for i, v in cumulative.items()}, baseline))

    matrix = lil_matrix((len(constraints), len(plans)))
    upper = []
    for row, (coeff, bound) in enumerate(constraints):
        for col, value in coeff.items():
            matrix[row, col] = value
        upper.append(bound)
    priorities = {task["id"]: int(task["priority"]) for task in tasks}
    objective = np.array([priorities[p.task_id] for p in plans], dtype=float)
    if policy == "batch_margin":
        objective += np.array([p.margin for p in plans]) * 1e-3
    elif policy == "batch_earliest":
        objective -= np.array([p.completion for p in plans]) * 1e-6
    started = time.perf_counter()
    result = milp(-objective, integrality=np.ones(len(plans)), bounds=Bounds(0, 1),
                  constraints=LinearConstraint(matrix.tocsr(), -np.inf, upper),
                  options={"time_limit": float(time_limit), "mip_rel_gap": 0.0})
    runtime_ms = 1000.0 * (time.perf_counter() - started)
    values = result.x if result.x is not None else np.zeros(len(plans))
    selected = [p for p, value in zip(plans, values) if value > 0.5]
    counts['relay_selected'] = sum(bool(p.relays) for p in selected)
    return selected, {"plans": len(plans), "status": int(result.status), **counts,
                      "runtime_ms": runtime_ms, "mip_gap": getattr(result, "mip_gap", np.nan)}


def evaluate(instance, batch_size=20, policy="batch_racs", time_limit=1.0):
    """Evaluate rolling batches while committing each completed batch atomically."""
    ledger = m.Ledger()
    accepted = []
    diagnostics = []
    tasks = m.ordered_tasks(instance)
    for start in range(0, len(tasks), batch_size):
        batch = tasks[start:start + batch_size]
        selected, info = solve_batch(instance, batch, ledger, policy, time_limit)
        for plan in selected:
            m.commit(plan, ledger)
        accepted.extend(selected)
        diagnostics.append(dict(batch_start=start, batch_size=len(batch), **info))
    m.validate_schedule(instance, accepted)
    accepted_ids = {p.task_id for p in accepted}
    priority_total = sum(t["priority"] for t in instance["tasks"])
    urgent = [t for t in instance["tasks"] if int(t["priority"]) >= 10]
    ordinary = [t for t in instance["tasks"] if int(t["priority"]) < 10]
    return {
        "instance": instance["name"], "satellites": instance["satellites"],
        "tasks": len(instance["tasks"]), "completed": len(accepted),
        "missed": len(instance["tasks"]) - len(accepted),
        "completion": len(accepted) / max(1, len(instance["tasks"])),
        "priority_reward": sum(t["priority"] for t in instance["tasks"] if t["id"] in accepted_ids),
        "priority_fraction": sum(t["priority"] for t in instance["tasks"] if t["id"] in accepted_ids) / max(1, priority_total),
        "urgent_total": len(urgent),
        "urgent_completed": sum(t["id"] in accepted_ids for t in urgent),
        "urgent_completion": sum(t["id"] in accepted_ids for t in urgent) / max(1, len(urgent)),
        "ordinary_total": len(ordinary),
        "ordinary_completed": sum(t["id"] in accepted_ids for t in ordinary),
        "ordinary_completion": sum(t["id"] in accepted_ids for t in ordinary) / max(1, len(ordinary)),
        "runtime_ms": sum(row["runtime_ms"] for row in diagnostics),
        "batch_size": batch_size, "policy": policy,
        "batch_diagnostics": diagnostics,
    }, accepted


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, default=Path("results/batch_milp"))
    parser.add_argument("--batch-size", type=int, default=20)
    parser.add_argument("--time-limit", type=float, default=1.0)
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    for path in sorted(args.dataset_dir.glob("*.json")):
        instance = m.load_instance(path)
        for policy in ("batch_racs", "batch_earliest", "batch_margin"):
            row, _ = evaluate(instance, args.batch_size, policy, args.time_limit)
            row["batch_diagnostics"] = json.dumps(row["batch_diagnostics"], sort_keys=True)
            rows.append(row)
            print(row, flush=True)
    pd.DataFrame(rows).to_csv(args.output_dir / "rolling_batch_summary.csv", index=False)


if __name__ == "__main__":
    main()
