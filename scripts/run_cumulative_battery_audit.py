"""Compare the RACS plan-wise energy screen with a cumulative battery guard."""
from __future__ import annotations

import argparse
from collections import defaultdict
import csv
from dataclasses import asdict, dataclass
import hashlib
import json
import math
from pathlib import Path
import platform
import sys

import matched_scheduler as racs
import rolling_horizon_batch_scheduler as batch


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATA = ROOT.parent / "Code_and_Manuscript" / "data"
WORKLOADS = {"three": 3, "twenty": 20}
DEFAULT_ALLOWANCES = (5., 15., 30., 60., 120.)
DEFAULT_RATES = (0., 1.)
EPS = 1e-9


@dataclass(frozen=True)
class Energy:
    image_wh_per_s: float
    downlink_wh_per_gb: float
    relay_wh_per_gb_per_endpoint: float

    @classmethod
    def from_physics(cls, cfg):
        model = cls(cfg["capture_energy_wh_per_second"], cfg["tx_energy_wh_per_gb"],
                    cfg["relay_energy_wh_per_gb"])
        if not all(math.isfinite(x) and x >= 0 for x in asdict(model).values()):
            raise ValueError("Energy coefficients must be finite and nonnegative")
        return model


@dataclass(frozen=True)
class Activity:
    sat: str
    start: int
    end: int
    wh: float
    kind: str


def plan_activities(plan, model, guard_seconds):
    rows = [
        Activity(s, b, e, (e-b)*model.image_wh_per_s, "image")
        for _, s, b, e, _ in plan.observations
    ]
    rows.extend(Activity(s, b+guard_seconds, e, gb*model.downlink_wh_per_gb, "downlink")
                for s, _, b, e, _, gb in plan.deliveries)
    for s, relay, b, e, _, gb in plan.relays:
        wh = gb * model.relay_wh_per_gb_per_endpoint
        rows.extend((Activity(s, b, e, wh, "relay_tx"), Activity(relay, b, e, wh, "relay_rx")))
    if any(not 0 <= a.start < a.end or not math.isfinite(a.wh) or a.wh < 0 for a in rows):
        raise ValueError(f"Invalid battery activity for {plan.task_id}")
    return rows


def by_satellite(activities):
    groups = defaultdict(list)
    for activity in activities:
        groups[activity.sat].append(activity)
    return groups


def passes_planwise(groups, allowance):
    return all(math.fsum(a.wh for a in rows) <= allowance + EPS for rows in groups.values())


def event_min_soc(activities, allowance, charge_w):
    """Admission replay: rate changes at start/end, including later committed work."""
    starts, ends = {}, set()
    for a in activities:
        starts[a.start] = a.wh / (a.end - a.start)
        ends.add(a.end)
    # The scheduler excludes concurrent activities on any single satellite.
    # At a shared endpoint the new activity's rate applies to the next interval.
    soc = minimum = allowance
    prev, draw = 0, 0.
    for time in sorted(starts.keys() | ends):
        soc = min(allowance, soc + (charge_w / 3600 - draw) * (time - prev))
        minimum = min(minimum, soc)
        prev, draw = time, starts.get(time, 0.)
    return minimum


def battery_replay(activities, allowance, charge_w, horizon):
    """Independent final audit, stepping through idle gaps and active intervals."""
    trace = [(0, "initial", allowance)]
    level, last = allowance, 0
    for a in sorted(activities, key=lambda a: (a.start, a.end)):
        if not last <= a.start < a.end <= horizon:
            raise ValueError(f"Battery activity outside horizon or overlapping: {a}")
        level = min(allowance, level + charge_w * (a.start-last) / 3600)
        trace.append((a.start, a.kind + "_start", level))
        level = min(allowance, level + charge_w * (a.end-a.start) / 3600 - a.wh)
        trace.append((a.end, a.kind + "_end", level))
        last = a.end
    level = min(allowance, level + charge_w * (horizon-last) / 3600)
    trace.append((horizon, "horizon_end", level))
    return trace


def no_energy_constraint(instance):
    """Keep the exact existing non-energy physics check for both policies."""
    raw = instance["raw"]
    satellites = [
        dict(s, physics=dict(s.get("physics", {}), initial_soc_wh=math.inf))
        for s in raw["satellites"]
    ]
    return dict(instance, raw=dict(raw, satellites=satellites))


def freeze_pool(instance, tasks, model):
    """Freeze the union of empty-ledger and energy-blind RACS-ledger candidates."""
    physics_view = no_energy_constraint(instance)
    anchor, empty = racs.Ledger(), racs.Ledger()
    pool, anchor_plans = {}, []
    for task in tasks:
        anchor_candidates = [
            p for p in racs.candidate_plans(instance, task, anchor)
            if batch.physics_feasible(physics_view, p)
        ]
        if anchor_candidates:
            winner = racs.select(anchor_candidates, "racs", None, racs.REFERENCE_WEIGHTS)
            racs.commit(winner, anchor)
            anchor_plans.append(winner)
        unique = {}
        for plan in anchor_candidates + racs.candidate_plans(instance, task, empty):
            key = tuple(map(tuple, (plan.observations, plan.deliveries, plan.relays)))
            if key not in unique and batch.physics_feasible(physics_view, plan):
                unique[key] = plan
        pool[task["id"]] = [
            (p, by_satellite(plan_activities(p, model, instance["downlink_guard_seconds"])))
            for p in unique.values()
        ]
    racs.validate_schedule(instance, anchor_plans)
    return pool, len(anchor_plans)


def schedule(instance, tasks, pool, allowance, charge_w, enforce_cumulative):
    ledger, accepted, decisions = racs.Ledger(), [], []
    committed_energy = defaultdict(list)
    for task in tasks:
        candidates = pool[task["id"]]
        eligible, compatible, planwise = [], 0, 0
        for index, (plan, groups) in enumerate(candidates):
            if not all(racs.available(ledger, (key,), b, e) for key, b, e in plan.reservations):
                continue
            if not racs.buffer_valid(instance, ledger, plan.events):
                continue
            compatible += 1
            if not passes_planwise(groups, allowance):
                continue
            planwise += 1
            if enforce_cumulative and any(
                event_min_soc(committed_energy[sat] + rows, allowance, charge_w) < -EPS
                for sat, rows in groups.items()
            ):
                continue
            eligible.append((index, plan, groups))
        chosen_index = None
        if eligible:
            winner = racs.select([p for _, p, _ in eligible], "racs", None, racs.REFERENCE_WEIGHTS)
            chosen_index, groups = next((i, g) for i, p, g in eligible if p is winner)
            racs.commit(winner, ledger)
            for sat, rows in groups.items():
                committed_energy[sat].extend(rows)
            accepted.append(winner)
        decisions.append(dict(request=task["id"], pool_candidates=len(candidates),
                              compatible_candidates=compatible, planwise_candidates=planwise,
                              eligible_candidates=len(eligible), selected_pool_index=chosen_index,
                              accepted=int(chosen_index is not None)))
    racs.validate_schedule(instance, accepted)
    return accepted, decisions


def load_workload(data_root, name, physics):
    path = data_root / "consistent_contacts" / name / "geometry.json"
    instance = racs.load_instance(path)
    instance["raw"]["physics"] = physics
    if instance["satellites"] != WORKLOADS[name]:
        raise ValueError(f"Unexpected satellite count for {path}")
    station = min(gs for links in instance["downlinks"].values() for gs, _, _, _ in links)
    instance["downlinks"] = {
        sat: [link for link in links if link[0] == station]
        for sat, links in instance["downlinks"].items()
    }
    instance["downlink_guard_seconds"] = 10
    return instance, dict(file=str(path.resolve()), file_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                          original_source_sha256=instance["raw"]["config"]["input_sha256"],
                          contact_grid_s=instance["raw"]["config"]["step_seconds"], station=station,
                          horizon_s=max(t["deadline"] for t in instance["tasks"]),
                          deadline_floor_s=instance["deadline_floor_seconds"],
                          deadline_floor_clips=instance["deadline_floor_clips"])


def write_csv(path, rows):
    with path.open("x", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def run(data_root, workloads, allowances, rates, out):
    if not __debug__:
        raise RuntimeError("Run without -O so RACS schedule assertions are enabled")
    physics = json.loads((ROOT / "parameters/full_track_physics.json").read_text())
    model = Energy.from_physics(physics)
    out.mkdir(parents=True, exist_ok=False)
    summary, pairs, satellite_rows, traces, requests = [], [], [], [], []
    meta = {
        "python": platform.python_version(),
        "allowances_wh": list(allowances), "charge_w": list(rates), "tolerance_wh": EPS,
        "physics_config": physics, "racs_weights": racs.REFERENCE_WEIGHTS,
        "request_order": "lifetime", "downlink_guard_s": 10, "isl_enabled": True,
        "coverage": "As-supplied tasks, payloads, arrivals and contacts; shared passes at first sorted station",
        "pool": "Union of deduplicated empty-ledger and energy-blind RACS anchor candidates per request, "
                "with existing non-energy physics checks. Each schedule checks its own reservations/buffers.",
        "request_audit": "selected_pool_index is zero-based within that request in pool_<workload>.json.",
        "battery": {
            "capacity_and_initial_wh": "Both equal to the swept allowance for every satellite; override source SOC.",
            "planwise": "Existing energy coefficients and per-plan allowance; no state carried between requests.",
            "cumulative": "Same plan-wise gate plus full time-ordered SOC over all retained activities.",
            "charging": "Uniform net background input at all times (including active periods); spill at full "
                        "capacity. Zero is the no-recharge control. No eclipse, telemetry or housekeeping model.",
            "consumption": "Incremental energy spread uniformly over imaging, downlink payload transmission "
                           "(setup excluded) or relay transfer (both endpoints); no separate slew/setup draw.",
            "underflow": "Do not clip negative SOC in the diagnostic replay of the plan-wise schedule; "
                         "negative values quantify modeled deficit, not attainable physical SOC.",
        },
        "workloads": {},
    }
    for workload in workloads:
        instance, info = load_workload(data_root, workload, physics)
        tasks = racs.ordered_tasks(instance)
        priorities = {t["id"]: t["priority"] for t in tasks}
        pool, anchor_completed = freeze_pool(instance, tasks, model)
        frozen = [[request, [asdict(p) for p, _ in candidates]] for request, candidates in pool.items()]
        fingerprint = hashlib.sha256(json.dumps(frozen, separators=(",", ":"), sort_keys=True).encode()).hexdigest()
        pool_count = sum(len(rows) for rows in pool.values())
        meta["workloads"][workload] = dict(info, pool_sha256=fingerprint, candidates=pool_count,
                                           anchor_completed=anchor_completed)
        with (out / f"pool_{workload}.json").open("x") as stream:
            json.dump(frozen, stream, separators=(",", ":"), sort_keys=True)
            stream.write("\n")
        for allowance in allowances:
            baseline = schedule(instance, tasks, pool, allowance, 0., False)
            for charge_w in rates:
                cumulative = schedule(instance, tasks, pool, allowance, charge_w, True)
                rows, plan_indices = {}, {}
                for policy, (accepted, decisions) in (("planwise", baseline), ("cumulative", cumulative)):
                    row_key = dict(workload=workload, allowance_wh=allowance, charge_w=charge_w, policy=policy)
                    requests.extend(dict(row_key, **decision) for decision in decisions)
                    activities = by_satellite(
                        a for plan in accepted
                        for a in plan_activities(plan, model, instance["downlink_guard_seconds"])
                    )
                    stats = []
                    for sat in sorted(instance["storage"]):
                        sat_acts = activities.get(sat, [])
                        trace = battery_replay(sat_acts, allowance, charge_w, info["horizon_s"])
                        minimum = min(level for _, _, level in trace)
                        if not math.isclose(minimum, event_min_soc(sat_acts, allowance, charge_w),
                                            abs_tol=EPS, rel_tol=0):
                            raise RuntimeError(f"Independent SOC replays disagree: {row_key}, {sat}")
                        if policy == "cumulative" and minimum < -EPS:
                            raise RuntimeError(f"Cumulative battery violation: {row_key}, {sat}: {minimum}")
                        if any(level > allowance + EPS for _, _, level in trace):
                            raise RuntimeError(f"Battery capacity violation: {row_key}, {sat}")
                        sat_row = dict(row_key, satellite=sat, min_soc_wh=minimum,
                                       end_soc_wh=trace[-1][2], draw_wh=math.fsum(a.wh for a in sat_acts),
                                       underflow=int(minimum < -EPS),
                                       below_zero_activity_ends=sum(kind.endswith("_end") and kind != "horizon_end"
                                                                    and level < -EPS for _, kind, level in trace))
                        satellite_rows.append(sat_row)
                        stats.append(sat_row)
                        traces.extend(dict(row_key, satellite=sat, time_s=t, event=kind, soc_wh=level)
                                      for t, kind, level in trace)
                    plan_indices[policy] = {d["request"]: d["selected_pool_index"]
                                            for d in decisions if d["accepted"]}
                    row = dict(row_key, pool_sha256=fingerprint, pool_candidates=pool_count,
                               requests=len(tasks), completed=len(accepted),
                               delivered_priority=sum(priorities[p.task_id] for p in accepted),
                               relay_requests=sum(bool(p.relays) for p in accepted),
                               planwise_blocked_requests=sum(d["compatible_candidates"] > 0
                                                             and not d["planwise_candidates"] for d in decisions),
                               cumulative_blocked_requests=sum(d["planwise_candidates"] > 0 and not d["accepted"]
                                                               for d in decisions),
                               battery_violating_satellites=sum(s["underflow"] for s in stats),
                               below_zero_activity_ends=sum(s["below_zero_activity_ends"] for s in stats),
                               min_soc_wh=min(s["min_soc_wh"] for s in stats))
                    summary.append(row)
                    rows[policy] = row
                b, c = rows["planwise"], rows["cumulative"]
                bp, cp = plan_indices["planwise"], plan_indices["cumulative"]
                pairs.append(dict(workload=workload, allowance_wh=allowance, charge_w=charge_w,
                                  pool_sha256=fingerprint, requests=len(tasks),
                                  planwise_completed=b["completed"], cumulative_completed=c["completed"],
                                  delta_completed=c["completed"]-b["completed"],
                                  planwise_priority=b["delivered_priority"], cumulative_priority=c["delivered_priority"],
                                  delta_priority=c["delivered_priority"]-b["delivered_priority"],
                                  cumulative_only=len(cp.keys()-bp.keys()),
                                  planwise_only=len(bp.keys()-cp.keys()),
                                  changed_shared_plans=sum(bp[k] != cp[k] for k in bp.keys() & cp.keys()),
                                  planwise_violating_satellites=b["battery_violating_satellites"],
                                  cumulative_violating_satellites=c["battery_violating_satellites"],
                                  planwise_min_soc_wh=b["min_soc_wh"], cumulative_min_soc_wh=c["min_soc_wh"]))
                print(f"{workload}: {allowance:g} Wh, {charge_w:g} W: "
                      f"{b['completed']} -> {c['completed']} completed, "
                      f"{b['battery_violating_satellites']} -> {c['battery_violating_satellites']} "
                      "satellites below zero", flush=True)
    for filename, rows in (("summary.csv", summary), ("paired_summary.csv", pairs),
                           ("satellite_soc.csv", satellite_rows), ("battery_trace.csv", traces),
                           ("request_audit.csv", requests)):
        write_csv(out / filename, rows)
    with (out / "manifest.json").open("x") as stream:
        json.dump(meta, stream, indent=2, allow_nan=False)
        stream.write("\n")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, default=DEFAULT_DATA)
    parser.add_argument("--workloads", nargs="+", choices=WORKLOADS, default=list(WORKLOADS))
    parser.add_argument("--allowances", nargs="+", type=float, default=DEFAULT_ALLOWANCES, metavar="WH")
    parser.add_argument("--charge-watts", nargs="+", type=float, default=DEFAULT_RATES, metavar="W")
    parser.add_argument("--out", type=Path, default=Path("/tmp/racs-battery-audit"))
    args = parser.parse_args(argv)
    for label, values, minimum in (
        ("--allowances", args.allowances, True), ("--charge-watts", args.charge_watts, False)
    ):
        if len(set(values)) != len(values) or any(
            not math.isfinite(x) or x < 0 or (minimum and x == 0) for x in values
        ):
            parser.error(f"{label} must contain unique finite {'positive' if minimum else 'nonnegative'} values")
    if len(set(args.workloads)) != len(args.workloads):
        parser.error("--workloads must not contain duplicates")
    if not args.out.resolve().is_relative_to(Path("/tmp").resolve()) or args.out.exists():
        parser.error("--out must be a fresh directory under /tmp")
    run(args.data_root, args.workloads, args.allowances, args.charge_watts, args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
