"""Audit relay gains under receiver, ISL-neighbor, and payload assumptions.

All variants reuse each seeded source workload. A direct split check uses the
scheduler's two delivery-order rules, so its absence is a bounded-search result
and must not be described as a global proof of relay necessity.
"""
from __future__ import annotations

import argparse
import csv
import json
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

import matched_scheduler as scheduler
import rolling_horizon_batch_scheduler as batch
from build_geometry_replication import RADIUS, intervals, iso, positions
from classify_relay_necessity import classify_requests, classify_selected_relays
from run_consistent_contacts import rebuild
from run_full_track_regime_sweep import transformed
from run_relay_necessity_replications import resample_source


def nearest_visible_links(raw: dict, geometry: dict) -> list[dict]:
    """At each sample, join each satellite to its nearest line-of-sight peer."""
    satellites = raw["satellites"]
    ids = [sat["id"] for sat in satellites]
    start = datetime.fromisoformat(geometry["config"]["start_utc"].replace("Z", "+00:00"))
    duration = int(raw["metadata"]["duration"])
    step = int(geometry["config"]["step_seconds"])
    grid = np.arange(0, duration + 1, step)
    xyz = np.stack([positions(sat["orbital_params"], start, grid)
                    for sat in satellites])
    n, count = len(ids), len(grid)
    distance = np.full((n, n, count), np.inf)
    for a in range(n):
        for b in range(a + 1, n):
            delta = xyz[b] - xyz[a]
            length2 = np.sum(delta * delta, axis=1)
            t = np.clip(-np.sum(xyz[a] * delta, axis=1) / length2, 0, 1)
            clear = np.linalg.norm(xyz[a] + t[:, None] * delta, axis=1) > RADIUS
            separation = np.linalg.norm(delta, axis=1)
            distance[a, b] = distance[b, a] = np.where(clear, separation, np.inf)
    nearest = np.argmin(distance, axis=1)
    any_visible = np.isfinite(np.min(distance, axis=1))
    links = []
    for a in range(n):
        for b in range(a + 1, n):
            mask = np.isfinite(distance[a, b]) & (
                ((nearest[a] == b) & any_visible[a]) |
                ((nearest[b] == a) & any_visible[b]))
            for begin, end in intervals(mask, grid):
                links.append({"s1": ids[a], "s2": ids[b],
                              "capacity_gbps": 1.0,
                              "start": iso(start + timedelta(seconds=begin)),
                              "end": iso(start + timedelta(seconds=end))})
    return links


def checked_direct_ids(instance: dict, single_window_labels: list[dict]) -> set[str]:
    """Include direct routes split by either of the two common generator rules."""
    direct = {row["request"] for row in single_window_labels if row["label"] == "DIRECT"}
    for task in instance["tasks"]:
        if task["id"] in direct:
            continue
        atom = task["atoms"][0]
        for sat, begin, end in instance["obs"].get(atom["id"], []):
            ready = max(begin, task["arrival"]) + atom["duration"]
            if ready > min(end, task["deadline"]):
                continue
            for mode in ("early", "capacity"):
                found = scheduler.direct_delivery(
                    instance, sat, atom["volume"], ready, task["deadline"],
                    scheduler.Ledger(), mode, False)
                if found is not None:
                    direct.add(task["id"])
                    break
            if task["id"] in direct:
                break
    return direct


def run(source: Path, physics_path: Path, output: Path, seeds: int,
        first_seed: int) -> None:
    if output.exists():
        raise FileExistsError(output)
    raw = json.loads(source.read_text())
    physics = json.loads(physics_path.read_text())
    rows = []
    for seed in range(first_seed, first_seed + seeds):
        with TemporaryDirectory() as folder:
            scratch = Path(folder)
            sampled = resample_source(raw, seed)
            source_path = scratch / "source.json"
            source_path.write_text(json.dumps(sampled))
            geometry, _, _ = rebuild(source_path, scratch)
            alternate = dict(geometry)
            alternate["windows"] = dict(geometry["windows"])
            alternate["windows"]["isl"] = nearest_visible_links(sampled, geometry)
            for factor, level, stations, payload, contact_source in (
                [("receivers", str(n), n, 0.01, geometry) for n in (1, 2, 4, 8)]
                + [("isl_rule", "nearest_visible", 1, 0.01, alternate)]
                + [("payload_gb", str(p), 1, p, geometry) for p in (1.0, 3.0)]
            ):
                view = transformed(contact_source, stations, True, 0.0, physics)
                instance_path = scratch / "instance.json"
                instance_path.write_text(json.dumps(view))
                instance = scheduler.load_instance(instance_path)
                for task in instance["tasks"]:
                    task["atoms"][0]["volume"] = payload
                instance["downlink_guard_seconds"] = 10
                labels = classify_requests(instance, whole_pass=False)
                direct = checked_direct_ids(instance, labels)
                for policy in ("racs", "earliest", "fewest_relays"):
                    selected = {}
                    selected_plans = None
                    for enabled in (False, True):
                        current = instance if enabled else dict(instance, isl={})
                        _, plans = scheduler.evaluate(
                            current, policy=policy,
                            weights=scheduler.REFERENCE_WEIGHTS if policy == "racs" else None,
                            plan_filter=batch.physics_feasible)
                        selected[enabled] = {plan.task_id: plan for plan in plans}
                        if enabled:
                            selected_plans = plans
                    off, on = selected[False], selected[True]
                    gained = set(on) - set(off)
                    lost = set(off) - set(on)
                    relayed = {name for name, plan in on.items() if plan.relays}
                    reasons = {}
                    if factor == "receivers" and stations == 1:
                        uses = classify_selected_relays(
                            instance, selected_plans, whole_pass=False,
                            plan_filter=batch.physics_feasible)
                        for reason in ("necessary_in_isolation",
                                       "preference_with_same_pool_direct",
                                       "direct_only_under_single_sat_generator",
                                       "contention_or_generator_limit"):
                            reasons[reason] = sum(
                                row["relay_use_reason"] == reason for row in uses)
                    rows.append(dict(
                        seed=seed, factor=factor, level=level, policy=policy,
                        receiver_count=stations, payload_gb=payload,
                        isl_rule="nearest_visible" if contact_source is alternate else "adjacent_order",
                        off_completed=len(off), on_completed=len(on),
                        net_gain=len(on) - len(off), gained=len(gained), lost=len(lost),
                        relays_used=len(relayed),
                        relayed_without_checked_direct=len(relayed - direct),
                        relayed_with_checked_direct=len(relayed & direct),
                        gained_without_checked_direct=len(gained - direct),
                        gained_with_checked_direct=len(gained & direct),
                        **reasons))
        print(f"seed {seed} complete", flush=True)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", newline="") as stream:
        fieldnames = list(dict.fromkeys(key for row in rows for key in row))
        writer = csv.DictWriter(stream, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--physics", type=Path,
                        default=Path("parameters/full_track_physics.json"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seeds", type=int, default=30)
    parser.add_argument("--first-seed", type=int, default=26001)
    args = parser.parse_args()
    run(args.source, args.physics, args.output, args.seeds, args.first_seed)


if __name__ == "__main__":
    main()
