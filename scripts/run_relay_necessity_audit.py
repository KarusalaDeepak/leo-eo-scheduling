"""Audit relay necessity on two reconstructed contact-window scenarios.

Inputs must be geometry.json files made by run_consistent_contacts.py, not
raw EOS-Bench sources. The payload, profiles and booking modes match that run.
They are related transformations of two source geometries, not independent
deployment samples.
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import matched_scheduler as scheduler
import rolling_horizon_batch_scheduler as batch
from classify_relay_necessity import classify_requests
from classify_relay_necessity import classify_selected_relays
from run_full_track_regime_sweep import transformed


def write_csv(path: Path, rows: list[dict]) -> None:
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def run(three: Path, twenty: Path, physics_file: Path, output: Path) -> None:
    output.mkdir(parents=True, exist_ok=False)
    physics = json.loads(physics_file.read_text())
    requests, summaries, relay_uses, use_summaries, paired_changes = [], [], [], [], []
    with TemporaryDirectory() as scratch:
        input_path = Path(scratch) / "instance.json"
        for name, source_path in (("three", three), ("twenty", twenty)):
            source = json.loads(source_path.read_text())
            for profile in (0.0, 0.1):
                for mode in ("whole", "shared"):
                    # Keep ISL windows for route-existence labels. Direct routes
                    # are unaffected by this switch and remain comparable with
                    # the archived direct-only audit.
                    view = transformed(source, 1, True, profile, physics)
                    input_path.write_text(json.dumps(view))
                    instance = scheduler.load_instance(input_path)
                    for task in instance["tasks"]:
                        task["atoms"][0]["volume"] = 0.01
                    if mode == "shared":
                        instance["downlink_guard_seconds"] = 10
                    labels = classify_requests(instance, whole_pass=mode == "whole")
                    for label in labels:
                        requests.append(dict(case=name, profile=profile, mode=mode,
                                             request=label["request"],
                                             capture_feasible=int(label["capture_feasible"]),
                                             label=label["label"],
                                             direct_witness=json.dumps(label["direct_witness"],
                                                                       sort_keys=True),
                                             relay_witness=json.dumps(label["relay_witness"],
                                                                      sort_keys=True)))
                    summaries.append(dict(case=name, profile=profile, mode=mode,
                                          requests=len(labels),
                                          capture_feasible=sum(x["capture_feasible"] for x in labels),
                                          direct=sum(x["label"] == "DIRECT" for x in labels),
                                          relay_only=sum(x["label"] == "RELAY_ONLY" for x in labels),
                                          no_route=sum(x["label"] == "NO_ROUTE" for x in labels),
                                          relay_dependence=(sum(x["label"] == "RELAY_ONLY"
                                                                for x in labels) /
                                                            max(1, sum(x["capture_feasible"]
                                                                       for x in labels)))))
                    for policy in ("racs", "earliest", "fewest_relays"):
                        _, no_relay_plans = scheduler.evaluate(
                            dict(instance, isl={}), policy=policy,
                            weights=scheduler.REFERENCE_WEIGHTS if policy == "racs" else None,
                            plan_filter=batch.physics_feasible)
                        _, plans = scheduler.evaluate(
                            instance, policy=policy,
                            weights=scheduler.REFERENCE_WEIGHTS if policy == "racs" else None,
                            plan_filter=batch.physics_feasible)
                        off_ids = {plan.task_id for plan in no_relay_plans}
                        on_ids = {plan.task_id for plan in plans}
                        priorities = {task["id"]: task["priority"]
                                      for task in instance["tasks"]}
                        gains = on_ids - off_ids
                        losses = off_ids - on_ids
                        relay_only_ids = {row["request"] for row in labels
                                          if row["label"] == "RELAY_ONLY"}
                        paired_changes.append(dict(
                            case=name, profile=profile, mode=mode, policy=policy,
                            off_completed=len(off_ids), on_completed=len(on_ids),
                            gained=len(gains), lost=len(losses),
                            gained_relay_only=len(gains & relay_only_ids),
                            gained_priority=sum(priorities[i] for i in gains),
                            lost_priority=sum(priorities[i] for i in losses),
                            gained_requests=json.dumps(sorted(gains)),
                            lost_requests=json.dumps(sorted(losses))))
                        uses = classify_selected_relays(
                            instance, plans, whole_pass=mode == "whole",
                            plan_filter=batch.physics_feasible)
                        for row in uses:
                            relay_uses.append(dict(case=name, profile=profile, mode=mode,
                                                   policy=policy, **row))
                        use_summaries.append(dict(
                            case=name, profile=profile, mode=mode, policy=policy,
                            completed=len(plans), relayed=len(uses),
                            necessary=sum(r["relay_use_reason"] == "necessary_in_isolation"
                                          for r in uses),
                            preference=sum(r["relay_use_reason"] ==
                                           "preference_with_same_pool_direct" for r in uses),
                            generator_limited=sum(r["relay_use_reason"] ==
                                                  "direct_only_under_single_sat_generator"
                                                  for r in uses),
                            unresolved=sum(r["relay_use_reason"] ==
                                           "contention_or_generator_limit" for r in uses),
                            necessary_priority=sum(r["priority"] for r in uses if
                                                   r["relay_use_reason"] == "necessary_in_isolation"),
                            preference_priority=sum(r["priority"] for r in uses if
                                                    r["relay_use_reason"] ==
                                                    "preference_with_same_pool_direct"),
                            generator_limited_priority=sum(r["priority"] for r in uses if
                                                           r["relay_use_reason"] ==
                                                           "direct_only_under_single_sat_generator"),
                            unresolved_priority=sum(r["priority"] for r in uses if
                                                    r["relay_use_reason"] ==
                                                    "contention_or_generator_limit")))
    write_csv(output / "request_labels.csv", requests)
    write_csv(output / "summary.csv", summaries)
    write_csv(output / "relay_use_by_request.csv", relay_uses)
    write_csv(output / "relay_use_summary.csv", use_summaries)
    write_csv(output / "relay_on_off_changes.csv", paired_changes)
    for row in summaries:
        print(row)
    for row in use_summaries:
        if row["relayed"]:
            print(row)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--three", type=Path, required=True)
    parser.add_argument("--twenty", type=Path, required=True)
    parser.add_argument("--physics", type=Path,
                        default=Path("parameters/full_track_physics.json"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    run(args.three, args.twenty, args.physics, args.output)


if __name__ == "__main__":
    main()
