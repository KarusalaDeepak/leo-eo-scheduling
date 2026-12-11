"""Compare RACS with a one-hop Contact Graph Scheduling-style adaptation.

The adaptation follows Lowe et al.'s key decision loop: evaluate pickup
opportunities, find a feasible earliest-arrival delivery route from each, and
select the pickup/delivery pair with the earliest end-to-end delivery. The
local EO model has no task-upload phase and restricts relay depth to one hop,
so this is not the authors' full CGS implementation.
"""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import asdict
import csv
import hashlib
import json
from pathlib import Path
import time

import matched_scheduler as m
import rolling_horizon_batch_scheduler as batch
import run_capture_first_routing_comparison as routing
from run_capture_first_routing_comparison import digest


ROOT = Path(__file__).resolve().parents[1]
POLICIES = ("racs", "earliest", "racs_rescue", "fewest_relays_rescue",
            "racs_expanded", "capture_first",
            "cgs_matched_order", "cgs_arrival_order")


def candidate_pickups(instance: dict, task: dict, ledger: m.Ledger) -> list[m.Plan]:
    """Return earliest feasible capture per available contact/free interval."""
    if len(task["atoms"]) != 1:
        raise ValueError("The CGS adaptation currently requires one tile per request")
    atom, = task["atoms"]
    plans, seen = [], set()
    for sat, begin, end in instance["obs"].get(atom["id"], []):
        for free_begin, free_end in m.free_segments(
            ledger, ("sat:" + sat,), max(begin, task["arrival"]),
            min(end, task["deadline"])
        ):
            start = free_begin
            finish = start + atom["duration"]
            if finish > free_end:
                continue
            plan = routing.empty_plan(
                task, (atom["id"], sat, start, finish, atom["volume"])
            )
            if not batch.physics_feasible(instance, plan):
                continue
            if not m.buffer_valid(instance, ledger, plan.events):
                continue
            identity = (sat, start, finish)
            if identity not in seen:
                plans.append(plan)
                seen.add(identity)
    return sorted(plans, key=lambda p: (p.completion, p.observations[0][1],
                                        p.observations[0][2]))


def request_order(instance: dict, mode: str) -> list[dict]:
    if mode == "matched":
        return m.ordered_tasks(instance)
    if mode == "arrival":
        return sorted(instance["tasks"], key=lambda t: (t["arrival"], -t["priority"], t["id"]))
    raise ValueError("Unknown request-order mode")


def joint_pickup_route_candidates(instance: dict, task: dict,
                                  ledger: m.Ledger) -> list[m.Plan]:
    """Build one earliest-arrival route for every feasible pickup opportunity."""
    plans, seen = [], set()
    for pickup in candidate_pickups(instance, task, ledger):
        trial = ledger.clone()
        m.commit(pickup, trial)
        routed = routing.route(instance, task, pickup, trial)
        if routed is None:
            continue
        identity = (tuple(routed.observations), tuple(routed.deliveries),
                    tuple(routed.relays))
        if identity not in seen:
            plans.append(routed)
            seen.add(identity)
    return plans


def cgs_request(instance: dict, task: dict, ledger: m.Ledger) -> m.Plan | None:
    """Choose the feasible pickup/route pair with earliest delivery time."""
    candidates = joint_pickup_route_candidates(instance, task, ledger)
    if not candidates:
        return None
    return min(candidates, key=lambda p: (p.completion,
                                          p.observations[0][3],
                                          len(p.relays), tuple(p.relays),
                                          tuple(p.deliveries)))


def schedule(instance: dict, policy: str) -> tuple[list[m.Plan], dict]:
    if policy not in POLICIES:
        raise ValueError("Unknown policy: " + policy)
    routing.routing_domain(instance)
    ledger, selected = m.Ledger(), []
    if policy in ("cgs_matched_order", "racs_expanded"):
        tasks, use_cgs = request_order(instance, "matched"), True
    elif policy == "cgs_arrival_order":
        tasks, use_cgs = request_order(instance, "arrival"), True
    else:
        tasks, use_cgs = m.ordered_tasks(instance), False

    capture_first_counts = Counter()
    candidate_plans_evaluated = 0
    rescue_attempts = rescue_successes = 0
    for task in tasks:
        if policy in ("racs_rescue", "fewest_relays_rescue"):
            candidates = [p for p in m.candidate_plans(instance, task, ledger)
                          if batch.physics_feasible(instance, p)]
            if not candidates:
                rescue_attempts += 1
                candidates = joint_pickup_route_candidates(instance, task, ledger)
                candidate_plans_evaluated += len(candidates)
                if candidates:
                    rescue_successes += 1
            if candidates:
                selector = "racs" if policy == "racs_rescue" else "fewest_relays"
                plan = m.select(candidates, selector, None,
                                m.REFERENCE_WEIGHTS if selector == "racs" else None)
                m.commit(plan, ledger)
                selected.append(plan)
            continue
        if use_cgs:
            candidates = joint_pickup_route_candidates(instance, task, ledger)
            candidate_plans_evaluated += len(candidates)
            if candidates:
                if policy == "racs_expanded":
                    plan = m.select(candidates, "racs", None, m.REFERENCE_WEIGHTS)
                else:
                    plan = min(candidates, key=lambda p: (
                        p.completion, p.observations[0][3], len(p.relays),
                        tuple(p.relays), tuple(p.deliveries)))
                m.commit(plan, ledger)
                selected.append(plan)
            continue
        if policy == "capture_first":
            pickup, reason = routing.capture(instance, task, ledger)
            capture_first_counts[reason] += 1
            if pickup is None:
                continue
            m.commit(pickup, ledger)
            routed = routing.route(instance, task, pickup, ledger)
            if routed is not None:
                m.commit(replace_delta(routed, pickup), ledger)
                selected.append(routed)
            else:
                selected.append(pickup)
            continue
        candidates = [p for p in m.candidate_plans(instance, task, ledger)
                      if batch.physics_feasible(instance, p)]
        if not candidates:
            continue
        plan = m.select(candidates, policy, None,
                        m.REFERENCE_WEIGHTS if policy == "racs" else None)
        m.commit(plan, ledger)
        selected.append(plan)

    validation = routing.validate_state(instance, selected, ledger)
    priorities = {t["id"]: t["priority"] for t in instance["tasks"]}
    complete = [p for p in selected if p.deliveries]
    task_lookup = {t["id"]: t for t in instance["tasks"]}
    latencies = [p.completion-task_lookup[p.task_id]["arrival"] for p in complete]
    return selected, dict(
        tasks=len(instance["tasks"]), captured=len(selected), completed=len(complete),
        orphan_captures=len(selected)-len(complete),
        delivered_priority=sum(priorities[p.task_id] for p in complete),
        relay_requests=sum(bool(p.relays) for p in complete),
        mean_delivery_latency_s=(sum(latencies)/len(latencies) if latencies else None),
        p95_delivery_latency_s=(sorted(latencies)[int(.95*(len(latencies)-1))]
                                if latencies else None),
        feasible_pickup_route_candidates_found=candidate_plans_evaluated,
        rescue_searches=rescue_attempts,
        rescued_requests=rescue_successes,
        **validation,
        capture_unavailable=capture_first_counts["capture_unavailable"],
        buffer_blocked=capture_first_counts["buffer_blocked"],
    )


def replace_delta(routed: m.Plan, pickup: m.Plan) -> m.Plan:
    """Return only post-capture reservations/events when capture was committed."""
    from dataclasses import replace
    return replace(routed, observations=[],
                   reservations=routed.reservations[len(pickup.reservations):],
                   events=routed.events[len(pickup.events):])


def run(geometry: Path, out: Path, volumes: list[float]) -> None:
    raw, provenance = verified_geometry(geometry)
    physics = json.loads((ROOT/"parameters/full_track_physics.json").read_text())
    out.mkdir(parents=True, exist_ok=False)
    rows = []
    from run_full_track_regime_sweep import transformed
    import tempfile
    with tempfile.TemporaryDirectory(prefix="racs-cgs-adaptation-") as tmp:
        view_path = Path(tmp)/"geometry-view.json"
        for profile, urgent_fraction in (("original", 0.), ("modified", .1)):
            view = transformed(raw, 1, True, urgent_fraction, physics)
            view_path.write_text(json.dumps(view))
            for volume in volumes:
                instance = m.load_instance(view_path)
                for task in instance["tasks"]:
                    task["atoms"][0]["volume"] = volume
                instance["downlink_guard_seconds"] = 10
                instance["one_per_pass"] = False
                for policy in POLICIES:
                    start = time.perf_counter()
                    plans, metrics = schedule(instance, policy)
                    elapsed = time.perf_counter()-start
                    rows.append(dict(profile=profile, payload_gb=volume, policy=policy,
                                     request_order=("arrival" if policy == "cgs_arrival_order"
                                                    else "common_lifetime"),
                                     runtime_s=elapsed, **metrics,
                                     state_sha256=routing.digest(routing.canonical(
                                         [asdict(p) for p in plans]))))
                    print(profile, volume, policy, metrics, flush=True)
    fields = list(rows[0])
    with (out/"summary.csv").open("x", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    sources = [Path(__file__), ROOT/"tests/test_cgs_adaptation_comparison.py",
               Path(m.__file__), Path(batch.__file__),
               Path(routing.__file__), ROOT/"scripts/run_full_track_regime_sweep.py",
               ROOT/"scripts/parameter_registry.py", ROOT/"parameters/full_track_physics.json"]
    manifest = dict(
        method="Lowe-style Contact Graph Scheduling adaptation for one-tile EO tasks",
        citation="Lowe et al., Ad Hoc Networks 151 (2023), 103289, doi:10.1016/j.adhoc.2023.103289",
        adaptation=("For each request, enumerate feasible pickup contacts, find earliest feasible "
                    "direct or one-hop delivery from each pickup, and select the complete plan "
                    "with earliest end-to-end arrival."),
        differences=["No task-upload phase", "At most one ISL relay", "Shared local contact schema",
                     "Synthetic benchmark-specific setup and capacity model"],
        policies=list(POLICIES), input=provenance, volumes_gb=volumes,
        ranking_comparison=("racs_expanded and cgs use the same per-request feasible "
                            "pickup/earliest-route candidate list; one ranks by the fixed "
                            "RACS score and the other by earliest delivery."),
        rescue_definition=("racs_rescue first runs the unmodified six-template RACS. "
                           "Only if it has no feasible plan does it search the same "
                           "pickup/earliest-route candidate set used by the CGS adaptation "
                           "and rank those candidates with the original RACS weights. "
                           "fewest_relays_rescue uses the identical generator and fallback "
                           "trigger, but selects fewest relays then earliest completion."),
        physics=physics,
        source_sha256={str(path.relative_to(ROOT)): routing.digest(path.read_bytes())
                       for path in sources},
        output_sha256={"summary.csv": routing.digest((out/"summary.csv").read_bytes())},
        claims="Adapted baseline only; not a reproduction of the published CGS implementation.")
    (out/"manifest.json").write_text(json.dumps(manifest, indent=2, allow_nan=False)+"\n")


def verified_geometry(path: Path) -> tuple[dict, dict]:
    """Accept only one of the two pinned archived common-geometry inputs."""
    data = path.read_bytes()
    raw = json.loads(data)
    expected = json.loads((ROOT/"results/consistent_contacts/manifest.json").read_text())
    windows_hash = digest(json.dumps(raw["windows"], sort_keys=True).encode())
    geometry_case = None
    for name, record in expected.items():
        if (raw.get("config", {}).get("input_sha256") == record["source_sha256"]
                and windows_hash == record["window_sha256"]
                and len(raw.get("satellites", [])) == (3 if name == "three" else 20)
                and len(raw.get("tasks", [])) == 100
                and raw["config"].get("contact_model_version") == "common-geometry-v2"
                and raw["config"].get("step_seconds") == 10):
            geometry_case = name
            break
    if geometry_case is None:
        raise ValueError("Input is not one of the pinned 3- or 20-satellite geometries")
    return raw, dict(geometry_case=geometry_case, filename="geometry.json",
                     schema="common-geometry-v2", sha256=digest(data),
                     window_sha256=windows_hash,
                     source_sha256=expected[geometry_case]["source_sha256"],
                     satellites=len(raw["satellites"]), tasks=len(raw["tasks"]))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--geometry", type=Path, default=routing.DEFAULT_GEOMETRY)
    parser.add_argument("--volumes", type=float, nargs="+", default=[.01, 1., 3.])
    parser.add_argument("--out", type=Path,
                        default=ROOT/"results/literature_cgs_adaptation/run")
    args = parser.parse_args()
    if args.out.exists():
        parser.error("--out must not already exist")
    if not args.volumes or len(set(args.volumes)) != len(args.volumes) or any(v <= 0 for v in args.volumes):
        parser.error("--volumes must be unique positive values")
    run(args.geometry, args.out, args.volumes)


if __name__ == "__main__":
    main()
