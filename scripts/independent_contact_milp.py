#!/usr/bin/env python3
"""Independent contact-option MILP benchmark for single-tile EO requests.

Unlike the fixed-pool audit, this model constructs every supported option from
the raw observation, S2G, and ISL windows. The MILP then chooses among those
options globally. It uses the legacy whole-S2G-window reservation convention,
one S2G contact per image, and one-hop relays. Capture and ISL transmission
starts are represented by the earliest and latest feasible integer-second
placements in their supplied windows. These explicit limits make this an
independent benchmark for the current single-tile geometry cases, not a claim
of a continuous-time, split-downlink global optimum.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from dataclasses import dataclass
import json
import math
from pathlib import Path
import sys
import time

import numpy as np
import pandas as pd
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import coo_matrix

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import matched_scheduler as scheduler  # noqa: E402


@dataclass(frozen=True)
class ContactOption:
    """One complete request schedule built directly from input contacts."""

    task_id: str
    priority: int
    route: str
    capture_sat: str
    capture_start: int
    capture_end: int
    relay_sat: str | None
    relay_start: int | None
    relay_end: int | None
    downlink_sat: str
    ground_station: str
    downlink_start: int
    downlink_end: int
    volume_gb: float
    reservations: tuple[tuple[str, int, int], ...]
    storage_events: tuple[tuple[str, int, float], ...]


def _positions(window_start: int, window_end: int, duration: int,
               earliest: int, latest_bound: int) -> tuple[int, ...]:
    """Return endpoint placements without generating a RACS plan trajectory."""
    low = max(window_start, earliest)
    high = min(window_end - duration, latest_bound)
    if low > high:
        return ()
    return (low,) if low == high else (low, high)


def enumerate_contact_options(instance: dict, task: dict) -> list[ContactOption]:
    """Enumerate complete direct and one-hop options from contact windows.

    The current common geometry inputs contain one atomic image per request.
    Requests requiring multi-tile capture or a payload split over multiple S2G
    contacts are rejected explicitly rather than approximated silently.
    """
    if "downlink_guard_seconds" in instance:
        raise ValueError("This independent baseline is scoped to whole-window S2G reservations.")
    if len(task["atoms"]) != 1:
        raise ValueError(f"Request {task['id']} has multiple tiles; this baseline currently supports one.")

    atom = task["atoms"][0]
    volume = float(atom["volume"])
    options: dict[tuple, ContactOption] = {}
    s2g_factor = scheduler.link_factor(instance, "s2g")
    isl_factor = scheduler.link_factor(instance, "isl")

    for capture_sat, obs_begin, obs_end in instance["obs"].get(atom["id"], []):
        capture_starts = _positions(obs_begin, obs_end, atom["duration"],
                                    task["arrival"], task["deadline"] - atom["duration"])
        for capture_start in capture_starts:
            capture_end = capture_start + atom["duration"]
            capture_reservation = ("sat:" + capture_sat, capture_start, capture_end)
            capture_event = (capture_sat, capture_end, volume)

            # Direct delivery: the full ground pass is reserved, matching the
            # legacy whole-window convention used by the compared scheduler.
            for ground_station, dl_begin, dl_end, rate in instance["downlinks"].get(capture_sat, []):
                if dl_begin < capture_end or dl_end > task["deadline"]:
                    continue
                capacity = rate * (dl_end - dl_begin) * s2g_factor / 8.0
                if capacity + 1e-9 < volume:
                    continue
                option = ContactOption(
                    task_id=task["id"], priority=int(task["priority"]), route="direct",
                    capture_sat=capture_sat, capture_start=capture_start,
                    capture_end=capture_end, relay_sat=None, relay_start=None,
                    relay_end=None, downlink_sat=capture_sat,
                    ground_station=ground_station, downlink_start=dl_begin,
                    downlink_end=dl_end, volume_gb=volume,
                    reservations=(capture_reservation,
                                  ("sat:" + capture_sat, dl_begin, dl_end),
                                  ("gs:" + ground_station, dl_begin, dl_end)),
                    storage_events=(capture_event, (capture_sat, dl_end, -volume)))
                key = _option_key(option)
                options[key] = option

            # One-hop relay options. Every ISL and relay-to-ground contact is
            # considered, including relay routes even when direct options exist.
            for relay_sat, isl_begin, isl_end, isl_rate in instance["isl"].get(capture_sat, []):
                duration = max(1, math.ceil(8.0 * volume / (isl_rate * isl_factor) - 1e-12))
                isl_starts = _positions(isl_begin, isl_end, duration, capture_end,
                                        task["deadline"] - duration)
                for relay_start in isl_starts:
                    relay_end = relay_start + duration
                    for ground_station, dl_begin, dl_end, dl_rate in instance["downlinks"].get(relay_sat, []):
                        if dl_begin < relay_end or dl_end > task["deadline"]:
                            continue
                        capacity = dl_rate * (dl_end - dl_begin) * s2g_factor / 8.0
                        if capacity + 1e-9 < volume:
                            continue
                        link_key = "isl:" + ":".join(sorted((capture_sat, relay_sat)))
                        option = ContactOption(
                            task_id=task["id"], priority=int(task["priority"]), route="one_hop_relay",
                            capture_sat=capture_sat, capture_start=capture_start,
                            capture_end=capture_end, relay_sat=relay_sat,
                            relay_start=relay_start, relay_end=relay_end,
                            downlink_sat=relay_sat, ground_station=ground_station,
                            downlink_start=dl_begin, downlink_end=dl_end,
                            volume_gb=volume,
                            reservations=(capture_reservation,
                                ("sat:" + capture_sat, relay_start, relay_end),
                                ("sat:" + relay_sat, relay_start, relay_end),
                                (link_key, relay_start, relay_end),
                                ("sat:" + relay_sat, dl_begin, dl_end),
                                ("gs:" + ground_station, dl_begin, dl_end)),
                            storage_events=(capture_event,
                                (capture_sat, relay_end, -volume),
                                (relay_sat, relay_end, volume),
                                (relay_sat, dl_end, -volume)))
                        key = _option_key(option)
                        options[key] = option
    return list(options.values())


def _option_key(option: ContactOption) -> tuple:
    return (option.task_id, option.route, option.capture_sat,
            option.capture_start, option.relay_sat, option.relay_start,
            option.downlink_sat, option.ground_station,
            option.downlink_start, option.downlink_end)


def _resource_cliques(options: list[ContactOption]) -> list[tuple[int, ...]]:
    """Return unique sets of mutually overlapping option reservations."""
    by_resource: dict[str, list[tuple[int, int, int]]] = defaultdict(list)
    for index, option in enumerate(options):
        for resource, begin, end in option.reservations:
            by_resource[resource].append((begin, end, index))

    cliques: set[tuple[int, ...]] = set()
    for intervals in by_resource.values():
        starts: dict[int, list[tuple[int, int]]] = defaultdict(list)
        for begin, end, index in intervals:
            starts[begin].append((end, index))
        active: dict[int, int] = {}
        for epoch in sorted(starts):
            active = {idx: stop for idx, stop in active.items() if stop > epoch}
            for stop, idx in starts[epoch]:
                active[idx] = max(active.get(idx, stop), stop)
            if len(active) > 1:
                cliques.add(tuple(sorted(active)))
    return sorted(cliques)


def _storage_rows(instance: dict, options: list[ContactOption]) -> list[tuple[dict[int, float], float]]:
    """Create cumulative buffer bounds at every payload-event epoch."""
    total_volume = sum(float(a["volume"]) for t in instance["tasks"] for a in t["atoms"])
    capacities = instance["storage"]
    # With empty initial buffers, stored data can never exceed the total volume
    # offered to the scheduler. Skip event-row construction when that bound is
    # already below every satellite's capacity; this avoids quadratic work on
    # cases where storage cannot constrain any option combination.
    if capacities and all(total_volume <= capacity + 1e-9 for capacity in capacities.values()):
        return []

    by_sat: dict[str, dict[int, dict[int, float]]] = defaultdict(lambda: defaultdict(dict))
    for index, option in enumerate(options):
        for sat, epoch, amount in option.storage_events:
            by_sat[sat][epoch][index] = by_sat[sat][epoch].get(index, 0.0) + amount

    rows: list[tuple[dict[int, float], float]] = []
    for sat, epochs in by_sat.items():
        cumulative: dict[int, float] = {}
        capacity = instance["storage"].get(sat, math.inf)
        for epoch in sorted(epochs):
            for index, amount in epochs[epoch].items():
                cumulative[index] = cumulative.get(index, 0.0) + amount
                if abs(cumulative[index]) < 1e-12:
                    cumulative.pop(index)
            if not cumulative:
                continue
            # A simple input-volume bound proves this buffer cannot bind.
            if total_volume <= capacity + 1e-9:
                continue
            rows.append((dict(cumulative), float(capacity)))
    return rows


def _validate_selected(instance: dict, selected: list[ContactOption]) -> None:
    task_ids = [option.task_id for option in selected]
    if len(task_ids) != len(set(task_ids)):
        raise AssertionError("The MILP selected multiple plans for one request.")

    resources: dict[str, list[tuple[int, int, str]]] = defaultdict(list)
    storage: dict[str, list[tuple[int, float]]] = defaultdict(list)
    for option in selected:
        for resource, begin, end in option.reservations:
            resources[resource].append((begin, end, option.task_id))
        for sat, epoch, amount in option.storage_events:
            storage[sat].append((epoch, amount))
    for resource, intervals in resources.items():
        intervals.sort()
        for left, right in zip(intervals, intervals[1:]):
            if left[1] > right[0]:
                raise AssertionError(f"Resource overlap on {resource}: {left}, {right}")
    for sat, events in storage.items():
        level = 0.0
        at_epoch: dict[int, float] = defaultdict(float)
        for epoch, amount in events:
            at_epoch[epoch] += amount
        for epoch in sorted(at_epoch):
            level += at_epoch[epoch]
            if level < -1e-7 or level > instance["storage"].get(sat, math.inf) + 1e-7:
                raise AssertionError(f"Invalid buffer level on {sat} at {epoch}: {level}")
        if abs(level) > 1e-7:
            raise AssertionError(f"Unflushed payload on {sat}: {level}")


def limit_instance_requests(instance: dict, max_requests: int | None) -> dict:
    """Return a first-N request subset with only its observation windows."""
    if max_requests is None:
        return instance
    if max_requests < 1:
        raise ValueError("max_requests must be positive")
    limited = dict(instance)
    limited["tasks"] = list(instance["tasks"][:max_requests])
    atom_ids = {atom["id"] for task in limited["tasks"] for atom in task["atoms"]}
    limited["obs"] = {atom_id: windows for atom_id, windows in instance["obs"].items()
                       if atom_id in atom_ids}
    limited["name"] = f"{instance['name']}-first-{len(limited['tasks'])}-requests"
    return limited


def solve_independent_milp(instance: dict, time_limit: float = 60.0) -> tuple[dict, list[ContactOption]]:
    """Maximize priority, then completion count, then minimize relay use."""
    end_to_end_started = time.perf_counter()
    option_generation_started = end_to_end_started
    options: list[ContactOption] = []
    by_task: dict[str, list[int]] = defaultdict(list)
    for task in instance["tasks"]:
        for option in enumerate_contact_options(instance, task):
            by_task[task["id"]].append(len(options))
            options.append(option)
    option_generation_runtime = time.perf_counter() - option_generation_started

    if not options:
        return ({"method": "Independent contact-option MILP", "status": "optimal",
                 "solver_status": 0, "optimal": True, "optimality_gap": 0.0,
                 "runtime_seconds": time.perf_counter() - end_to_end_started,
                 "option_generation_seconds": option_generation_runtime,
                 "model_construction_seconds": 0.0, "solver_runtime_seconds": 0.0,
                 "candidate_options": 0,
                 "completed_requests": 0, "delivered_priority": 0,
                 "relay_transmissions": 0, "reserved_communication_seconds": 0.0}, [])

    model_construction_started = time.perf_counter()
    rows: list[dict[int, float]] = []
    upper: list[float] = []
    # At most one complete option may be selected for each request.
    for indices in by_task.values():
        rows.append({index: 1.0 for index in indices})
        upper.append(1.0)
    # Shared satellite, ground-station, and ISL intervals cannot overlap.
    for clique in _resource_cliques(options):
        rows.append({index: 1.0 for index in clique})
        upper.append(1.0)
    # Preserve the same finite onboard-storage constraint as the scheduler.
    for coeffs, capacity in _storage_rows(instance, options):
        rows.append(coeffs)
        upper.append(capacity)
        rows.append({index: -value for index, value in coeffs.items()})
        upper.append(0.0)

    row_ids, col_ids, values = [], [], []
    for row_id, coeffs in enumerate(rows):
        for col_id, value in coeffs.items():
            row_ids.append(row_id)
            col_ids.append(col_id)
            values.append(value)
    matrix = coo_matrix((values, (row_ids, col_ids)),
                        shape=(len(rows), len(options))).tocsr()

    priorities = {task["id"]: int(task["priority"]) for task in instance["tasks"]}
    # Integer dominance weights implement the paper's objective hierarchy:
    # one priority point outweighs every possible count/relay change, and one
    # completed request outweighs every possible relay-count change.
    max_requests = len(instance["tasks"])
    count_weight = max_requests + 1
    priority_weight = max_requests * count_weight + max_requests + 1
    objective = np.array([
        option.priority * priority_weight + count_weight
        - int(option.route == "one_hop_relay")
        for option in options
    ], dtype=float)
    model_construction_runtime = time.perf_counter() - model_construction_started
    solver_started = time.perf_counter()
    result = milp(c=-objective, integrality=np.ones(len(options)),
                  bounds=Bounds(np.zeros(len(options)), np.ones(len(options))),
                  constraints=LinearConstraint(matrix, -np.inf, np.asarray(upper)),
                  options={"time_limit": float(time_limit), "mip_rel_gap": 0.0})
    solver_runtime = time.perf_counter() - solver_started
    values = result.x if result.x is not None else np.zeros(len(options))
    selected = [option for option, value in zip(options, values) if value > 0.5]
    _validate_selected(instance, selected)
    end_to_end_runtime = time.perf_counter() - end_to_end_started
    summary = {
        "instance": instance["name"],
        "method": "Independent contact-option MILP",
        "solver": "SciPy HiGHS MILP",
        "solver_status": int(result.status),
        "status": "optimal" if result.status == 0 else "time_limit_with_incumbent" if result.status == 1 and result.x is not None else "no_incumbent",
        "optimal": bool(result.status == 0),
        "optimality_gap": (float(result.mip_gap) if result.mip_gap is not None else np.nan),
        "best_bound_objective": (float(-result.mip_dual_bound)
                                 if getattr(result, "mip_dual_bound", None) is not None else np.nan),
        "runtime_seconds": end_to_end_runtime,
        "option_generation_seconds": option_generation_runtime,
        "model_construction_seconds": model_construction_runtime,
        "solver_runtime_seconds": solver_runtime,
        "end_to_end_runtime_seconds": end_to_end_runtime,
        "candidate_options": len(options),
        "completed_requests": len(selected),
        "total_requests": len(instance["tasks"]),
        "completion_rate": len(selected) / max(1, len(instance["tasks"])),
        "delivered_priority": sum(option.priority for option in selected),
        "missed_requests": len(instance["tasks"]) - len(selected),
        "relay_transmissions": sum(option.route == "one_hop_relay" for option in selected),
        "reserved_communication_seconds": sum(end - begin for option in selected
                                               for resource, begin, end in option.reservations
                                               if resource.startswith(("gs:", "isl:"))),
        "objective_hierarchy": "maximize delivered priority, then completed requests, then minimize relay use",
        "option_scope": "one tile, one S2G window per image, whole-window S2G reservations, earliest/latest endpoint placements, at most one ISL hop",
    }
    return summary, selected


def run_instance(path: Path, time_limit: float,
                 max_requests: int | None = None) -> tuple[list[dict], list[dict]]:
    instance = scheduler.load_instance(path, stress="base")
    instance = limit_instance_requests(instance, max_requests)
    independent, selected = solve_independent_milp(instance, time_limit)
    rows = [independent]
    # Matched scheduler references use the same parsed input and legacy weights.
    for policy, label in (("racs", "RACS"), ("earliest", "Earliest-finish")):
        metrics, plans = scheduler.evaluate(instance, policy=policy,
                                           weights=scheduler.REFERENCE_WEIGHTS)
        rows.append({
            "instance": instance["name"], "method": label,
            "solver_status": "not_applicable", "status": "heuristic",
            "optimal": False, "optimality_gap": np.nan,
            "runtime_seconds": metrics["runtime_ms"] / 1000.0,
            "candidate_options": metrics["candidates"],
            "completed_requests": metrics["completed"],
            "total_requests": metrics["tasks"],
            "completion_rate": metrics["completion"],
            "delivered_priority": sum(int(t["priority"]) for t in instance["tasks"]
                                       if t["id"] in {p.task_id for p in plans}),
            "missed_requests": metrics["missed"],
            "relay_transmissions": metrics["relay_uses"],
            "reserved_communication_seconds": sum(e - b for p in plans for key, b, e in p.reservations
                                                   if key.startswith(("gs:", "isl:"))),
            "objective_hierarchy": "reported metrics; no solver objective",
            "option_scope": "existing scheduler implementation",
        })
    schedule = [dict(task_id=option.task_id, route=option.route,
                      capture_satellite=option.capture_sat,
                      capture_start=option.capture_start, capture_end=option.capture_end,
                      relay_satellite=option.relay_sat,
                      relay_start=option.relay_start, relay_end=option.relay_end,
                      downlink_satellite=option.downlink_sat,
                      ground_station=option.ground_station,
                      downlink_start=option.downlink_start,
                      downlink_end=option.downlink_end,
                      priority=option.priority, volume_gb=option.volume_gb)
                for option in selected]
    return rows, schedule


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset-dir", type=Path, required=True,
                        help="Folder containing instance JSON files")
    parser.add_argument("--output-dir", type=Path, default=Path("results/independent_milp"))
    parser.add_argument("--time-limit", type=float, default=60.0,
                        help="HiGHS wall-clock limit per instance, in seconds")
    parser.add_argument("--max-requests", type=int, default=None,
                        help="Evaluate only the first N requests in each input instance")
    args = parser.parse_args()
    if args.time_limit <= 0:
        parser.error("--time-limit must be positive")
    if args.max_requests is not None and args.max_requests <= 0:
        parser.error("--max-requests must be positive")
    args.output_dir.mkdir(parents=True, exist_ok=True)
    summaries, schedules = [], []
    for path in sorted(args.dataset_dir.glob("*.json")):
        print(f"Solving {path.name} ...", flush=True)
        rows, selected = run_instance(path, args.time_limit, args.max_requests)
        summaries.extend(rows)
        for item in selected:
            item["instance"] = rows[0]["instance"]
            schedules.append(item)
        print(json.dumps(rows[0], sort_keys=True), flush=True)
    pd.DataFrame(summaries).to_csv(args.output_dir / "independent_milp_comparison.csv", index=False)
    with (args.output_dir / "independent_milp_schedules.jsonl").open("w") as stream:
        for item in schedules:
            stream.write(json.dumps(item, sort_keys=True) + "\n")
    protocol = {
        "solver": "SciPy milp backed by HiGHS",
        "objective": "lexicographic: maximize delivered priority, then completed-request count, then minimize one-hop relays",
        "solver_time_limit_seconds_per_instance": args.time_limit,
        "max_requests": args.max_requests,
        "request_subset_rule": ("first N requests in source order" if args.max_requests else "all requests"),
        "reported_runtime": "runtime_seconds is end-to-end option generation, model construction, solve, and schedule validation; solver_runtime_seconds reports the optimizer alone",
        "independent_generation": "contact options are enumerated directly from parsed observation, S2G, and ISL contacts, without using RACS-generated candidate plans",
        "limitations": [
            "one atomic tile per request",
            "one complete S2G contact per image; no split delivery",
            "whole-window S2G reservations, matching the legacy booking mode",
            "capture and ISL starts are restricted to earliest/latest feasible integer-second placements",
            "at most one ISL hop",
            "optimality applies only to this explicit contact-option formulation and its generated options",
        ],
    }
    (args.output_dir / "independent_milp_protocol.json").write_text(json.dumps(protocol, indent=2) + "\n")


if __name__ == "__main__":
    main()
