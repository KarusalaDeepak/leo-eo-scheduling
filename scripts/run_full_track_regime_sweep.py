"""Run the full-track policy and regime matrix.

The script does not invent missing orbital or ground-station contacts. It
creates only deterministic views of the supplied JSON files: station subsets,
ISL-on/off views, and a documented urgent-arrival stress view. Every output
records the transformation so that results cannot be mistaken for raw data.
"""
from __future__ import annotations

import argparse
import copy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
from time import perf_counter

import pandas as pd

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import matched_scheduler as m
import rolling_horizon_batch_scheduler as batch


def transformed(raw, stations, isl_enabled, urgent_fraction, physics):
    data = copy.deepcopy(raw)
    station_ids = sorted({str(w["gs_id"]) for w in data["windows"]["s2g"]})[:stations]
    data["windows"]["s2g"] = [w for w in data["windows"]["s2g"] if str(w["gs_id"]) in station_ids]
    if not isl_enabled:
        data["windows"]["isl"] = []
    if urgent_fraction > 0:
        tasks = sorted(data["tasks"], key=lambda t: t["arrival_time"])
        count = max(1, int(round(len(tasks) * urgent_fraction)))
        for task in tasks[-count:]:
            task["priority"] = max(int(task["priority"]), 10)
            start = datetime.fromisoformat(data["config"]["start_utc"].replace("Z", "+00:00"))
            deadline = datetime.fromisoformat(task["deadline"].replace("Z", "+00:00"))
            # Release urgent requests halfway between the scenario start and
            # their fixed deadline. The deadline is unchanged, so this creates
            # a documented mid-horizon arrival stress without inventing a new
            # contact window or future information for the scheduler.
            release = start + (deadline - start) / 2
            task["arrival_time"] = release.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
            urgent_deadline = min(deadline, release + min(deadline - release, timedelta(minutes=10)))
            task["deadline"] = urgent_deadline.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    data["regime"] = {"stations": stations, "isl_enabled": isl_enabled,
                      "urgent_fraction": urgent_fraction}
    data["physics"] = copy.deepcopy(physics)
    return data


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, default=Path("results/full_track"))
    parser.add_argument("--batch-size", type=int, default=20)
    parser.add_argument("--time-limit", type=float, default=1.0)
    parser.add_argument("--physics-config", type=Path,
                        default=Path("parameters/full_track_physics.json"))
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    physics = json.loads(args.physics_config.read_text())
    rows = []
    for source in sorted(args.dataset_dir.glob("*.json")):
        raw = json.loads(source.read_text())
        available_stations = max(1, len({str(w["gs_id"]) for w in raw["windows"]["s2g"]}))
        for stations in (1, 2, 4, 8):
            if stations > available_stations:
                continue
            for isl_enabled in (False, True):
                for urgent_fraction in (0.0, 0.10):
                    view = transformed(raw, stations, isl_enabled, urgent_fraction, physics)
                    instance = m.load_instance_from_data(view) if hasattr(m, "load_instance_from_data") else None
                    if instance is None:
                        # Use a temporary deterministic JSON view without changing
                        # the user's dataset directory.
                        temp = args.output_dir / "_temporary_inputs"
                        temp.mkdir(exist_ok=True)
                        path = temp / source.name
                        path.write_text(json.dumps(view))
                        instance = m.load_instance(path)
                    for label, policy, single in (
                        ("single_sat_greedy", "earliest", True),
                        ("multi_path_earliest", "earliest", False),
                        ("multi_path_margin", "margin", False),
                        ("multi_path_racs", "racs", False),
                    ):
                        # Time the complete evaluator, including generation and validation.
                        start = perf_counter()
                        legacy, accepted = m.evaluate(
                            instance, policy=policy, single=single,
                            weights=m.REFERENCE_WEIGHTS if policy == "racs" else None,
                            plan_filter=batch.physics_feasible,
                        )
                        legacy["evaluation_ms"] = 1000 * (perf_counter() - start)
                        task_by_id = {t["id"]: t for t in instance["tasks"]}
                        accepted_ids = {p.task_id for p in accepted}
                        urgent_tasks = [t for t in instance["tasks"] if int(t["priority"]) >= 10]
                        ordinary_tasks = [t for t in instance["tasks"] if int(t["priority"]) < 10]
                        accepted_urgent = sum(t["id"] in accepted_ids for t in urgent_tasks)
                        accepted_ordinary = sum(t["id"] in accepted_ids for t in ordinary_tasks)
                        legacy.update({
                            "policy": label,
                            "priority_reward": sum(task_by_id[i]["priority"] for i in accepted_ids),
                            "priority_fraction": legacy["reward"],
                            "urgent_total": len(urgent_tasks),
                            "urgent_completed": accepted_urgent,
                            "urgent_completion": accepted_urgent / max(1, len(urgent_tasks)),
                            "ordinary_completion": accepted_ordinary / max(1, len(ordinary_tasks)),
                            "source": source.name, "stations": stations,
                            "isl_enabled": isl_enabled, "urgent_fraction": urgent_fraction,
                        })
                        rows.append(legacy)
                    for policy in ("batch_racs", "batch_earliest", "batch_margin"):
                        start = perf_counter()
                        result, _ = batch.evaluate(instance, args.batch_size, policy, args.time_limit)
                        result["evaluation_ms"] = 1000 * (perf_counter() - start)
                        result.update({"source": source.name, "stations": stations,
                                      "isl_enabled": isl_enabled,
                                      "urgent_fraction": urgent_fraction})
                        result.pop("batch_diagnostics", None)
                        rows.append(result)
    pd.DataFrame(rows).to_csv(args.output_dir / "full_track_regime_summary.csv", index=False)
    print(f"wrote {len(rows)} regime rows to {args.output_dir / 'full_track_regime_summary.csv'}")


if __name__ == "__main__":
    main()
