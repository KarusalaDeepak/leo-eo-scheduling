"""Count isolated direct capture/downlink alternatives in the geometry inputs.

This is a route-opportunity diagnostic for the one-tile relay workloads. It is
not an enumeration of all schedules, split deliveries, or relay plans.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path
import statistics
import sys

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import matched_scheduler as scheduler
from run_full_track_regime_sweep import transformed


def count_direct_opportunities(instance: dict, *, whole_pass: bool) -> list[dict]:
    """Count distinct feasible observation-window/downlink-window pairs per task."""
    rows = []
    for task in instance["tasks"]:
        if len(task["atoms"]) != 1:
            raise ValueError("This audit is defined only for the one-tile workloads")
        atom = task["atoms"][0]
        volume = atom["volume"]
        alternatives = set()
        capture_satellites = set()
        downlink_windows = set()

        for sat, obs_start, obs_end in instance["obs"].get(atom["id"], []):
            capture_start = max(obs_start, task["arrival"])
            capture_end = capture_start + atom["duration"]
            if capture_end > min(obs_end, task["deadline"]):
                continue

            for gs, link_start, link_end, nominal_rate in instance["downlinks"].get(sat, []):
                usable_rate = nominal_rate * scheduler.link_factor(instance, "s2g")
                tx_seconds = math.ceil(8 * volume / usable_rate)
                if whole_pass:
                    feasible = (capture_end <= link_start
                                and link_end <= task["deadline"]
                                and link_end - link_start >= tx_seconds)
                else:
                    setup = int(instance.get("downlink_guard_seconds", 0))
                    feasible = (max(link_start, capture_end) + setup + tx_seconds
                                <= min(link_end, task["deadline"]))
                if feasible:
                    alternatives.add((sat, obs_start, obs_end, gs,
                                      link_start, link_end))
                    capture_satellites.add(sat)
                    downlink_windows.add((sat, gs, link_start, link_end))

        rows.append({
            "request": task["id"],
            "imageable": int(any(
                max(b, task["arrival"]) + atom["duration"] <= min(e, task["deadline"])
                for _, b, e in instance["obs"].get(atom["id"], []))),
            "direct_feasible": int(bool(alternatives)),
            "direct_capture_downlink_pairs": len(alternatives),
            "distinct_observing_satellites": len(capture_satellites),
            "distinct_direct_downlink_windows": len(downlink_windows),
        })
    return rows


def run(three_path: Path, twenty_path: Path, output_dir: Path,
        physics_path: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    physics = json.loads(physics_path.read_text())
    detail = []
    for case, path in (("three", three_path), ("twenty", twenty_path)):
        source = json.loads(path.read_text())
        for profile in (0.0, 0.1):
            for mode in ("whole", "shared"):
                view = transformed(source, 1, False, profile, physics)
                if mode == "shared":
                    view["downlink_guard_seconds"] = 10
                instance_path = output_dir / f"_{case}_{profile}_{mode}.json"
                instance_path.write_text(json.dumps(view))
                try:
                    instance = scheduler.load_instance(instance_path)
                finally:
                    instance_path.unlink(missing_ok=True)
                for row in count_direct_opportunities(instance,
                                                     whole_pass=(mode == "whole")):
                    detail.append({"case": case, "profile": profile, "mode": mode,
                                   **row})

    detail_path = output_dir / "direct_route_flexibility_by_request.csv"
    with detail_path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=detail[0].keys())
        writer.writeheader()
        writer.writerows(detail)

    summary = []
    for case in ("three", "twenty"):
        for profile in (0.0, 0.1):
            for mode in ("whole", "shared"):
                group = [r for r in detail if r["case"] == case
                         and r["profile"] == profile and r["mode"] == mode]
                feasible = [r["direct_capture_downlink_pairs"] for r in group
                            if r["direct_feasible"]]
                summary.append({
                    "case": case, "profile": profile, "mode": mode,
                    "requests": len(group),
                    "direct_feasible_requests": len(feasible),
                    "requests_with_multiple_direct_pairs": sum(n > 1 for n in feasible),
                    "median_pairs_if_direct_feasible": (
                        statistics.median(feasible) if feasible else 0),
                    "max_direct_pairs": max(feasible, default=0),
                })
    summary_path = output_dir / "direct_route_flexibility_summary.csv"
    with summary_path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=summary[0].keys())
        writer.writeheader()
        writer.writerows(summary)
    print(summary_path)
    print(detail_path)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--three", type=Path, required=True)
    parser.add_argument("--twenty", type=Path, required=True)
    parser.add_argument("--physics", type=Path,
                        default=Path("parameters/full_track_physics.json"))
    parser.add_argument("--output", type=Path,
                        default=Path("results/route_flexibility"))
    args = parser.parse_args()
    run(args.three, args.twenty, args.output, args.physics)


if __name__ == "__main__":
    main()
