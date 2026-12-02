"""Frozen EOS-Bench transfer audit with an explicit simulated delivery overlay.

EOS-Bench supplies orbital, spacecraft, mission, and observation-window fields.
The audited local subset supplies no ground stations, S2G contacts, task release
times, or delivery deadlines.  This adapter therefore adds only the deterministic
fields declared in ``parameters/eos_bench_transfer_protocol.json`` and labels
them as simulation.  It never interprets them as provider or field measurements.

The script uses already frozen RACS/equal weights and never tunes on EOS-Bench.
Every saved schedule is checked by ``matched_scheduler.validate_schedule``.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import platform
import subprocess

import numpy as np
import pandas as pd
from scipy.stats import wilcoxon

import matched_scheduler as m


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PROTOCOL = ROOT / "parameters" / "eos_bench_transfer_protocol.json"
DEFAULT_OUTPUT = ROOT / "results" / "eos_bench_transfer_audit"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def load_protocol(path: Path) -> dict:
    protocol = json.loads(path.read_text())
    if protocol.get("status") != "controlled_simulation_transfer_audit":
        raise ValueError("Protocol must identify a controlled simulation transfer audit.")
    if not protocol["inputs"].get("no_external_retuning"):
        raise ValueError("EOS-Bench audit must prohibit external retuning.")
    overlay = protocol["simulated_ground_service_overlay"]
    for key in ("first_window_offset_seconds", "period_seconds",
                "window_duration_seconds", "rate_gbps"):
        if float(overlay[key]) <= 0:
            raise ValueError(f"Overlay {key} must be positive.")
    if overlay["window_duration_seconds"] > overlay["period_seconds"]:
        raise ValueError("Overlay windows may not exceed the service period.")
    expected = set(m.REFERENCE_WEIGHTS)
    for name in ("candidate6_weights", "equal_weights"):
        weights = protocol["policies"][name]
        if set(weights) != expected or not all(float(value) >= 0 for value in weights.values()):
            raise ValueError(f"Invalid frozen {name}.")
    return protocol


def parse_utc(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def integral_seconds(delta_seconds: float, label: str) -> int:
    rounded = round(delta_seconds)
    if abs(delta_seconds - rounded) > 1e-6:
        raise ValueError(f"{label} is not aligned to integral seconds: {delta_seconds}")
    return int(rounded)


def verify_source(eos_root: Path, protocol: dict) -> dict:
    source = protocol["source"]
    repo = eos_root / "repo"
    try:
        commit = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"],
            check=True, capture_output=True, text=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError) as exc:
        raise ValueError(f"Cannot verify EOS-Bench repository commit: {exc}") from exc
    if commit != source["repository_commit"]:
        raise ValueError(f"EOS-Bench commit mismatch: expected {source['repository_commit']}, got {commit}")

    metadata_path = eos_root / "hf_dataset_api.json"
    metadata = json.loads(metadata_path.read_text())
    if metadata.get("sha") != source["huggingface_revision"]:
        raise ValueError("Hugging Face revision does not match the frozen protocol.")

    archive_hashes = {}
    for name, expected in source["archive_sha256"].items():
        archive = eos_root / "archives" / name
        if not archive.is_file():
            raise ValueError(f"Missing frozen archive: {archive}")
        observed = sha256(archive)
        if observed != expected:
            raise ValueError(f"Archive hash mismatch for {name}.")
        archive_hashes[name] = observed
    return {
        "repository_commit": commit,
        "huggingface_revision": metadata["sha"],
        "metadata_sha256": sha256(metadata_path),
        "archive_sha256": archive_hashes,
        "license_status": source["license_status"],
    }


def discover_inputs(eos_root: Path, protocol: dict) -> list[Path]:
    paths = []
    for subset in protocol["inputs"]["subsets"]:
        directory = eos_root / "extracted" / subset
        if not directory.is_dir():
            raise ValueError(f"Missing frozen EOS-Bench subset: {directory}")
        paths.extend(sorted(directory.glob("*.json")))
    if len(paths) != int(protocol["inputs"]["expected_files"]):
        raise ValueError(f"Expected {protocol['inputs']['expected_files']} files, found {len(paths)}.")
    if len({path.resolve() for path in paths}) != len(paths):
        raise ValueError("Duplicate EOS-Bench input path.")
    return paths


def adapt_eos_scenario(path: Path, protocol: dict) -> tuple[dict, dict]:
    """Map one EOS scenario to RACS while keeping added fields auditable."""
    data = json.loads(path.read_text())
    required_top = {"scenario_id", "metadata", "satellites", "missions", "observation_windows"}
    missing = required_top - set(data)
    if missing:
        raise ValueError(f"{path.name}: missing EOS fields {sorted(missing)}")
    if data.get("ground_stations") or data.get("communication_windows"):
        raise ValueError(f"{path.name}: protocol assumes no provider delivery layer; audit separately.")

    metadata = data["metadata"]
    start = parse_utc(metadata["creation_time"])
    horizon = integral_seconds(float(metadata["duration"]), "metadata.duration")
    if horizon <= 0:
        raise ValueError(f"{path.name}: nonpositive scenario duration.")

    satellites = {}
    sensors = {}
    all_sensor_rates = []
    for sat in data["satellites"]:
        sid = str(sat["id"])
        if sid in satellites:
            raise ValueError(f"{path.name}: duplicate satellite {sid}.")
        storage = float(sat.get("satellite_specs", {}).get("max_data_storage_GB", 0))
        if not np.isfinite(storage) or storage <= 0:
            raise ValueError(f"{path.name}: satellite {sid} has no positive storage value.")
        satellites[sid] = storage
        sat_sensors = {}
        for sensor in sat.get("observation_capability", {}).get("sensors", []):
            sensor_id = str(sensor["sensor_id"])
            rate = float(sensor.get("data_rate_Mbps", 0))
            if sensor_id in sat_sensors or not np.isfinite(rate) or rate <= 0:
                raise ValueError(f"{path.name}: invalid sensor/rate {sid}/{sensor_id}.")
            sat_sensors[sensor_id] = rate
            all_sensor_rates.append(rate)
        if not sat_sensors:
            raise ValueError(f"{path.name}: satellite {sid} has no usable sensor.")
        sensors[sid] = sat_sensors
    if not all_sensor_rates:
        raise ValueError(f"{path.name}: no positive sensor data rate.")
    payload_rate_mbps = max(all_sensor_rates)

    missions = {}
    for mission in data["missions"]:
        mission_id = str(mission["id"])
        if mission_id in missions:
            raise ValueError(f"{path.name}: duplicate mission {mission_id}.")
        duration_value = float(mission.get("observation_requirement", {}).get("duration_s", 0))
        duration = integral_seconds(duration_value, f"mission {mission_id} duration")
        priority = int(mission["priority"])
        if duration <= 0 or priority <= 0:
            raise ValueError(f"{path.name}: invalid duration/priority for {mission_id}.")
        missions[mission_id] = {"duration": duration, "priority": priority}

    obs = defaultdict(list)
    provider_time_windows = 0
    discarded_short = 0
    seen_windows = set()
    for record in data["observation_windows"]:
        mission_id = str(record["mission_id"])
        sat_id = str(record["satellite_id"])
        sensor_id = str(record["sensor_id"])
        if mission_id not in missions:
            raise ValueError(f"{path.name}: observation references unknown mission {mission_id}.")
        if sat_id not in satellites:
            raise ValueError(f"{path.name}: observation references unknown satellite {sat_id}.")
        if sensor_id not in sensors[sat_id]:
            raise ValueError(f"{path.name}: observation references unknown sensor {sat_id}/{sensor_id}.")
        for window in record.get("time_windows", []):
            provider_time_windows += 1
            begin = integral_seconds((parse_utc(window["start_time"]) - start).total_seconds(),
                                     f"{mission_id} observation start")
            end = integral_seconds((parse_utc(window["end_time"]) - start).total_seconds(),
                                   f"{mission_id} observation end")
            if begin < 0 or end > horizon or end <= begin:
                raise ValueError(f"{path.name}: invalid/out-of-horizon window {mission_id}/{sat_id}: {begin},{end}")
            key = (mission_id, sat_id, begin, end)
            if key in seen_windows:
                continue
            seen_windows.add(key)
            if end - begin < missions[mission_id]["duration"]:
                discarded_short += 1
                continue
            obs["obs::" + mission_id].append((sat_id, begin, end))
    for windows in obs.values():
        windows.sort(key=lambda row: (row[1], row[0], row[2]))

    tasks = []
    for mission_id, mission in missions.items():
        volume = payload_rate_mbps * mission["duration"] / 8000.0
        tasks.append({
            "id": "req::" + mission_id,
            "priority": mission["priority"],
            "arrival": int(protocol["mapping"]["release_seconds"]),
            "deadline": horizon,
            "atoms": [{
                "id": "obs::" + mission_id,
                "duration": mission["duration"],
                "volume": volume,
            }],
        })

    overlay = protocol["simulated_ground_service_overlay"]
    downlinks = defaultdict(list)
    first = int(overlay["first_window_offset_seconds"])
    period = int(overlay["period_seconds"])
    duration = int(overlay["window_duration_seconds"])
    rate = float(overlay["rate_gbps"])
    ground_station = str(overlay["ground_station_id"])
    overlay_windows = []
    for begin in range(first, horizon - duration + 1, period):
        overlay_windows.append((ground_station, begin, begin + duration, rate))
    if not overlay_windows:
        raise ValueError(f"{path.name}: frozen overlay produces no delivery window.")
    for sat_id in satellites:
        downlinks[sat_id] = list(overlay_windows)

    subset = path.parent.name
    instance = {
        "name": f"{subset}/{path.stem}",
        "stress": "eos_simulated_delivery_overlay",
        "tasks": tasks,
        "obs": dict(obs),
        "downlinks": dict(downlinks),
        "isl": {},
        "raw": {
            "source": "EOS-Bench",
            "source_file": str(path),
            "provider_fields": ["metadata", "satellites", "missions", "observation_windows"],
            "simulated_fields": ["release", "deadline", "ground_station", "s2g_windows", "s2g_rate"],
        },
        "storage": satellites,
        "satellites": len(satellites),
        "discarded_obs": discarded_short,
        "deadline_floor_seconds": None,
        "deadline_floor_clips": 0,
        "margin_config": m.LEGACY_MARGIN_CONFIG,
    }
    manifest = {
        "file": str(path),
        "subset": subset,
        "sha256": sha256(path),
        "scenario_id": str(data["scenario_id"]),
        "scenario_start_utc": start.isoformat(),
        "horizon_seconds": horizon,
        "satellites": len(satellites),
        "missions": len(missions),
        "provider_observation_records": len(data["observation_windows"]),
        "provider_time_windows": provider_time_windows,
        "retained_time_windows": sum(len(rows) for rows in obs.values()),
        "discarded_short_windows": discarded_short,
        "missions_without_retained_opportunity": sum("obs::" + mid not in obs for mid in missions),
        "payload_rate_mbps_from_provider": payload_rate_mbps,
        "provider_ground_stations": len(data.get("ground_stations", [])),
        "provider_communication_windows": len(data.get("communication_windows", [])),
        "simulated_ground_stations": 1,
        "simulated_windows_per_satellite": len(overlay_windows),
        "simulated_rate_gbps": rate,
        "simulated_release_seconds": int(protocol["mapping"]["release_seconds"]),
        "simulated_deadline_seconds": horizon,
        "simulated_isl_windows": 0,
    }
    return instance, manifest


def policy_specs(protocol: dict):
    policies = protocol["policies"]
    return [
        ("single_margin", "margin", True, None, [0]),
        ("full_earliest", "earliest", False, None, [0]),
        ("full_margin", "margin", False, None, [0]),
        ("full_congestion", "congestion", False, None, [0]),
        ("full_random", "random", False, None, policies["random_seeds"]),
        ("full_racs_equal", "racs", False, policies["equal_weights"], [0]),
        ("full_racs_candidate6", "racs", False, policies["candidate6_weights"], [0]),
    ]


def holm_adjust(pvalues: pd.Series) -> pd.Series:
    order = list(pvalues.sort_values().index)
    adjusted = pd.Series(index=pvalues.index, dtype=float)
    running = 0.0
    total = len(order)
    for rank, index in enumerate(order):
        running = max(running, min(1.0, (total - rank) * float(pvalues.loc[index])))
        adjusted.loc[index] = running
    return adjusted


def paired_evidence(frame: pd.DataFrame, protocol: dict) -> pd.DataFrame:
    metric_columns = ["completion", "reward", "congestion", "runtime_ms"]
    units = frame.groupby(["instance", "policy"], as_index=False)[metric_columns].mean()
    completion = units.pivot(index="instance", columns="policy", values="completion")
    reference = protocol["policies"]["primary"]
    rows = []
    rng = np.random.default_rng(int(protocol["statistics"]["bootstrap_seed"]))
    n_resamples = int(protocol["statistics"]["paired_bootstrap_resamples"])
    for comparator in sorted(column for column in completion.columns if column != reference):
        paired = completion[[reference, comparator]].dropna()
        diff = (paired[reference] - paired[comparator]).to_numpy(dtype=float)
        if not len(diff):
            continue
        boots = rng.choice(diff, size=(n_resamples, len(diff)), replace=True).mean(axis=1)
        nonzero = diff[np.abs(diff) > 1e-12]
        if len(nonzero):
            test = wilcoxon(nonzero, zero_method="wilcox", alternative="two-sided", method="auto")
            pvalue = float(test.pvalue)
        else:
            pvalue = 1.0
        rows.append({
            "comparison": f"{reference} vs {comparator}",
            "reference": reference,
            "comparator": comparator,
            "scenario_units": len(diff),
            "mean_completion_delta": float(diff.mean()),
            "ci_low": float(np.quantile(boots, 0.025)),
            "ci_high": float(np.quantile(boots, 0.975)),
            "wilcoxon_p": pvalue,
            "wins": int(np.sum(diff > 1e-12)),
            "ties": int(np.sum(np.abs(diff) <= 1e-12)),
            "losses": int(np.sum(diff < -1e-12)),
        })
    result = pd.DataFrame(rows)
    if len(result):
        result["holm_p"] = holm_adjust(result["wilcoxon_p"])
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--eos-root", type=Path, required=True,
                        help="Local EOS-Bench audit root containing repo/, archives/, and extracted/.")
    parser.add_argument("--protocol", type=Path, default=DEFAULT_PROTOCOL)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()

    protocol = load_protocol(args.protocol)
    output = args.output_dir
    output.mkdir(parents=True, exist_ok=True)
    # Save the frozen protocol before opening or evaluating any source outcome.
    effective_protocol = json.loads(json.dumps(protocol))
    effective_protocol["protocol_source_sha256"] = sha256(args.protocol)
    (output / "protocol.json").write_text(json.dumps(effective_protocol, indent=2) + "\n")

    source_audit = verify_source(args.eos_root, protocol)
    paths = discover_inputs(args.eos_root, protocol)
    instances, input_manifest = [], []
    for path in paths:
        instance, manifest = adapt_eos_scenario(path, protocol)
        instances.append(instance)
        input_manifest.append(manifest)
    (output / "input_manifest.json").write_text(json.dumps(input_manifest, indent=2) + "\n")

    rows = []
    schedule_path = output / "schedules.jsonl"
    with schedule_path.open("w") as schedule_file:
        for instance in instances:
            for label, selector, single, weights, seeds in policy_specs(protocol):
                for seed in seeds:
                    row, plans = m.evaluate(
                        instance, policy=selector, single=single, seed=int(seed), weights=weights
                    )
                    row["policy"] = label
                    row["source_subset"] = instance["name"].split("/", 1)[0]
                    row["evidence_type"] = "EOS_provider_observation_plus_simulated_delivery_overlay"
                    rows.append(row)
                    schedule_file.write(json.dumps({
                        "instance": instance["name"],
                        "policy": label,
                        "seed": int(seed),
                        "plans": [asdict(plan) for plan in plans],
                    }, sort_keys=True) + "\n")
            print(f"validated {instance['name']}", flush=True)

    frame = pd.DataFrame(rows)
    frame.to_csv(output / "instance_results.csv", index=False)
    unit_frame = frame.groupby(["source_subset", "instance", "policy"], as_index=False).agg(
        completion=("completion", "mean"),
        reward=("reward", "mean"),
        congestion=("congestion", "mean"),
        fairness=("fairness", "mean"),
        runtime_ms=("runtime_ms", "mean"),
        candidates=("candidates", "mean"),
        completed=("completed", "mean"),
        tasks=("tasks", "first"),
    )
    summary = unit_frame.groupby("policy", as_index=False).agg(
        scenario_units=("instance", "nunique"),
        completion_mean=("completion", "mean"),
        completion_sd=("completion", "std"),
        reward_mean=("reward", "mean"),
        congestion_mean=("congestion", "mean"),
        fairness_mean=("fairness", "mean"),
        runtime_ms_mean=("runtime_ms", "mean"),
        candidates_mean=("candidates", "mean"),
    )
    summary.to_csv(output / "comparison_summary.csv", index=False)
    paired_evidence(frame, protocol).to_csv(output / "paired_statistics.csv", index=False)

    manifest = {
        "completed_utc": datetime.now(timezone.utc).isoformat(),
        "protocol_id": protocol["protocol_id"],
        "claim_boundary": protocol["claim_boundary"],
        "source_audit": source_audit,
        "input_files": len(paths),
        "source_subsets": protocol["inputs"]["subsets"],
        "evaluated_schedule_rows": len(frame),
        "validated_schedule_rows": len(frame),
        "validation": "Every saved schedule passed matched_scheduler.validate_schedule during evaluation.",
        "retuning": "none",
        "python": platform.python_version(),
        "platform": platform.platform(),
        "source_sha256": {
            Path(__file__).name: sha256(Path(__file__)),
            Path(m.__file__).name: sha256(Path(m.__file__)),
            args.protocol.name: sha256(args.protocol),
        },
        "output_sha256": {
            name: sha256(output / name)
            for name in ("protocol.json", "input_manifest.json", "schedules.jsonl",
                         "instance_results.csv", "comparison_summary.csv", "paired_statistics.csv")
        },
    }
    (output / "run_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(summary.to_string(index=False), flush=True)


if __name__ == "__main__":
    main()
