"""Test relay necessity on independently seeded synthetic geometry workloads.

The orbital-element distributions and target pool come from one EOS-Bench
scenario. Seeds resample targets and orbital phases; these are independent
synthetic draws conditional on that source, not external constellations.
"""
from __future__ import annotations

import argparse
import csv
import json
import random
from pathlib import Path
from tempfile import TemporaryDirectory

import matched_scheduler as scheduler
import rolling_horizon_batch_scheduler as batch
from classify_relay_necessity import classify_requests
from run_consistent_contacts import rebuild
from run_full_track_regime_sweep import transformed


def resample_source(raw: dict, seed: int) -> dict:
    rng = random.Random(seed)
    selected = rng.sample(raw["missions"], 100)
    source = dict(raw)
    source["missions"] = selected
    source["satellites"] = []
    for sat in raw["satellites"]:
        copy = dict(sat)
        elements = dict(sat["orbital_params"])
        elements["mean_anomaly_deg"] = rng.uniform(0, 360)
        elements["right_ascension_of_ascending_node_deg"] = rng.uniform(0, 360)
        copy["orbital_params"] = elements
        source["satellites"].append(copy)
    source["scenario_id"] = f"synthetic_seed_{seed}"
    return source


def evaluate(source_path: Path, physics_path: Path, output: Path,
             seeds: int, first_seed: int) -> None:
    if output.exists():
        raise FileExistsError(f"Output already exists: {output}")
    raw = json.loads(source_path.read_text())
    if len(raw["satellites"]) != 20 or len(raw["missions"]) < 100:
        raise ValueError("Expected 20 satellites and at least 100 target missions")
    physics = json.loads(physics_path.read_text())
    rows = []
    for seed in range(first_seed, first_seed + seeds):
        with TemporaryDirectory() as directory:
            temp = Path(directory)
            sampled = temp / "sampled.json"
            sampled.write_text(json.dumps(resample_source(raw, seed)))
            geometry, _, _ = rebuild(sampled, temp)
            view = transformed(geometry, 1, True, 0.0, physics)
            instance_path = temp / "instance.json"
            instance_path.write_text(json.dumps(view))
            instance = scheduler.load_instance(instance_path)
            for task in instance["tasks"]:
                task["atoms"][0]["volume"] = 0.01
            instance["downlink_guard_seconds"] = 10
            labels = classify_requests(instance, whole_pass=False)
            relay_only = {label["request"] for label in labels
                          if label["label"] == "RELAY_ONLY"}
            direct = {label["request"] for label in labels
                      if label["label"] == "DIRECT"}
            for policy in ("racs", "earliest", "fewest_relays"):
                plans = {}
                for isl_on in (False, True):
                    current = instance if isl_on else dict(instance, isl={})
                    _, selected = scheduler.evaluate(
                        current, policy=policy,
                        weights=scheduler.REFERENCE_WEIGHTS if policy == "racs" else None,
                        plan_filter=batch.physics_feasible)
                    plans[isl_on] = {plan.task_id: plan for plan in selected}
                off, on = plans[False], plans[True]
                gained = set(on) - set(off)
                lost = set(off) - set(on)
                relay_used = {name for name, plan in on.items() if plan.relays}
                rows.append(dict(
                    seed=seed, policy=policy, requests=len(labels),
                    capture_feasible=sum(label["capture_feasible"] for label in labels),
                    direct_possible=len(direct), relay_only_possible=len(relay_only),
                    off_completed=len(off), on_completed=len(on),
                    net_gain=len(on) - len(off), gained=len(gained), lost=len(lost),
                    gained_relay_only=len(gained & relay_only),
                    gained_direct_possible=len(gained & direct),
                    relays_used=len(relay_used),
                    relays_on_relay_only=len(relay_used & relay_only),
                    gained_ids=";".join(sorted(gained)),
                    lost_ids=";".join(sorted(lost))))
        print(f"seed {seed}: " + ", ".join(
            f"{row['policy']} {row['off_completed']}->{row['on_completed']}"
            for row in rows[-3:]), flush=True)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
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
    evaluate(args.source, args.physics, args.output, args.seeds, args.first_seed)


if __name__ == "__main__":
    main()
