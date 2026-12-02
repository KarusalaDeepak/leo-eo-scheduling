"""Convert one EOS-Bench scenario to the local RACS JSON schema.

EOS-Bench supplies orbital observation opportunities but not S2G/ISL contacts
in the downloaded scenario file. This adapter therefore preserves the supplied
observation windows and adds a deterministic, explicitly simulated delivery
overlay. The resulting files must be reported as EOS-Bench-plus-overlay, not
as native EOS-Bench communication scenarios.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path


def iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def convert(source: Path, output: Path, task_limit: int = 100) -> None:
    raw = json.loads(source.read_text())
    start = datetime.fromisoformat(raw["metadata"]["creation_time"]).replace(tzinfo=timezone.utc)
    duration = timedelta(seconds=float(raw["metadata"].get("duration", 43200.0)))
    end = start + duration
    satellites = raw["satellites"]
    selected_missions = raw["missions"][:task_limit]
    mission_ids = {m["id"] for m in selected_missions}
    sat_specs = {s["id"]: s for s in satellites}
    tasks = []
    for mission in selected_missions:
        deadline = end
        duration_s = float(mission["observation_requirement"].get("duration_s", 10.0))
        sat_id = next((w["satellite_id"] for w in raw["observation_windows"]
                       if w["mission_id"] == mission["id"]), satellites[0]["id"])
        sensor = sat_specs.get(sat_id, {}).get("observation_capability", {}).get("sensors", [{}])[0]
        rate_mbps = float(sensor.get("data_rate_Mbps", 0.1))
        volume_gb = max(0.01, rate_mbps * duration_s / 8000.0)
        tasks.append({
            "id": mission["id"], "priority": int(round(float(mission.get("priority", 1)))),
            "arrival_time": iso(start), "deadline": iso(deadline),
            "atomic_tasks": [{"id": mission["id"] + "_atom", "duration": int(max(1, duration_s)),
                              "vol_gb": volume_gb}],
        })
    observation_windows = []
    for row in raw["observation_windows"]:
        if row["mission_id"] not in mission_ids:
            continue
        atom = row["mission_id"] + "_atom"
        for window in row.get("time_windows", []):
            observation_windows.append({
                "atomic_task_id": atom, "sat_id": row["satellite_id"],
                "start": window["start_time"].replace("+00:00", "Z"),
                "end": window["end_time"].replace("+00:00", "Z"),
            })
    station_ids = [f"gs{i}" for i in range(1, 9)]
    s2g = []
    cursor = start
    while cursor < end:
        for index, sat in enumerate(satellites):
            begin = cursor + timedelta(seconds=(index * 37) % 300)
            finish = min(begin + timedelta(seconds=240), end)
            if finish > begin:
                s2g.append({"sat_id": sat["id"], "gs_id": station_ids[index % len(station_ids)],
                            "start": iso(begin), "end": iso(finish), "bandwidth_gbps": 0.5})
        cursor += timedelta(seconds=900)
    isl = []
    cursor = start
    while cursor < end:
        for index in range(len(satellites) - 1):
            begin = cursor + timedelta(seconds=(index * 11) % 120)
            finish = min(begin + timedelta(seconds=180), end)
            isl.append({"s1": satellites[index]["id"], "s2": satellites[index + 1]["id"],
                        "start": iso(begin), "end": iso(finish), "capacity_gbps": 1.0})
        cursor += timedelta(seconds=1800)
    result = {
        "instance_name": "EOS-Bench-" + raw["scenario_id"] + "-delivery-overlay",
        "config": {"start_utc": iso(start), "source": str(source),
                    "delivery_overlay": "deterministic synthetic S2G and one-hop ISL"},
        "satellites": [{"id": s["id"], "storage_gb": float(s.get("satellite_specs", {}).get("max_data_storage_GB", 100.0)),
                        "physics": {"initial_soc_wh": float(s.get("satellite_specs", {}).get("max_battery_capacity_Wh", 120.0))}}
                       for s in satellites],
        "tasks": tasks,
        "windows": {"obs": observation_windows, "s2g": s2g, "isl": isl},
        "physics": {"slew_seconds": 20.0, "s2g_capacity_factor": 0.80,
                    "isl_capacity_factor": 0.85, "capture_energy_wh_per_second": 0.25,
                    "tx_energy_wh_per_gb": 25.0, "relay_energy_wh_per_gb": 10.0,
                    "default_initial_soc_wh": 120.0, "default_battery_capacity_wh": 120.0},
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2))
    print(f"wrote {output} with {len(tasks)} tasks, {len(observation_windows)} observation windows, {len(s2g)} S2G windows")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--task-limit", type=int, default=100)
    args = parser.parse_args()
    convert(args.source, args.output, args.task_limit)
