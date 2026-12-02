"""Nested coefficient selection and robustness audit for RACS.

This runner fixes three weaknesses of the original experiment:

* score weights, margin mixture and margin scales are selected using development
  fleet groups only;
* the score family and random-forest baseline receive the same number of
  candidate configurations and the same outer grouping;
* stress severity, the deadline floor and priority reporting bands are explicit
  sensitivity factors rather than hidden constants.

The raw DataPort JSON files are intentionally not redistributed.  Consequently,
this script never fabricates missing results: it requires ``--dataset-dir`` and
writes its protocol before starting evaluation.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import hashlib
import itertools
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import time

import numpy as np
import pandas as pd
import sklearn
from sklearn.ensemble import RandomForestRegressor

import matched_scheduler as m
from parameter_registry import (
    CALIBRATION_SEED,
    DEADLINE_FLOOR_SENSITIVITY_SECONDS,
    LEGACY_MARGIN_CONFIG,
    MODEL_SEARCH_BUDGET,
    REPORTING_PRIORITY_BANDS,
    MarginConfig,
    RandomForestConfig,
    StressProfile,
    write_registry,
)
from run_matched_evaluation import learning_examples


NAMED_STRESSES = ("base", "tight_deadline", "reduced_bandwidth", "high_volume", "combined")
CHECKPOINT_SCHEMA_VERSION = 1
PROTOCOL_SCHEMA_VERSION = 2


def _utc_now():
    return datetime.now(timezone.utc).isoformat()


def _canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha256_bytes(value):
    return hashlib.sha256(value).hexdigest()


def _sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _atomic_write_text(path, text):
    """Replace one output atomically so interruption cannot leave a valid-looking partial file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(text)
    os.replace(temporary, path)


def _atomic_write_json(path, value):
    _atomic_write_text(path, json.dumps(value, indent=2, sort_keys=True) + "\n")


def _atomic_write_frame(path, frame):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    frame.to_csv(temporary, index=False)
    os.replace(temporary, path)


def _write_checkpoint(path, protocol_sha256, payload):
    _atomic_write_json(path, {
        "checkpoint_schema_version": CHECKPOINT_SCHEMA_VERSION,
        "protocol_sha256": protocol_sha256,
        "payload": payload,
    })


def _read_checkpoint(path, protocol_sha256):
    path = Path(path)
    if not path.exists():
        return None
    checkpoint = json.loads(path.read_text())
    if checkpoint.get("checkpoint_schema_version") != CHECKPOINT_SCHEMA_VERSION:
        raise ValueError(f"Unsupported checkpoint schema in {path}")
    if checkpoint.get("protocol_sha256") != protocol_sha256:
        raise ValueError(
            f"Checkpoint {path} belongs to a different data/code/configuration protocol"
        )
    if "payload" not in checkpoint:
        raise ValueError(f"Checkpoint {path} has no payload")
    return checkpoint["payload"]


def _source_hashes():
    root = Path(__file__).resolve().parents[1]
    sources = [
        Path(__file__).resolve(),
        Path(m.__file__).resolve(),
        root / "scripts" / "parameter_registry.py",
        root / "scripts" / "run_matched_evaluation.py",
        root / "requirements.txt",
    ]
    return {str(path.relative_to(root)): _sha256_file(path) for path in sources}


def _git_state(root):
    try:
        revision = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=root, text=True,
            capture_output=True, check=True,
        ).stdout.strip()
        status = subprocess.run(
            ["git", "status", "--porcelain"], cwd=root, text=True,
            capture_output=True, check=True,
        ).stdout
        return {"revision": revision, "dirty": bool(status.strip())}
    except (FileNotFoundError, subprocess.CalledProcessError):
        return {"revision": None, "dirty": None}


def _update_progress(manifest_path, manifest, stage, completed, total, status="running"):
    manifest.setdefault("stages", {})[stage] = {
        "status": status,
        "completed_units": int(completed),
        "total_units": int(total),
    }
    manifest["updated_utc"] = _utc_now()
    _atomic_write_json(manifest_path, manifest)


@dataclass(frozen=True)
class ScoreConfig:
    weights: dict
    margin: MarginConfig


@dataclass(frozen=True)
class LearnedConfig:
    forest: RandomForestConfig
    margin: MarginConfig


def _normalized(weights):
    values = np.asarray([weights[k] for k in m.REFERENCE_WEIGHTS], dtype=float)
    if not np.isfinite(values).all() or (values < 0).any() or values.sum() <= 0:
        raise ValueError("weights must be finite, nonnegative and nonzero")
    return dict(zip(m.REFERENCE_WEIGHTS, map(float, values / values.sum())))


def margin_candidates():
    return [
        MarginConfig(seconds, gb, mix)
        for seconds, gb, mix in itertools.product(
            (900.0, 1800.0, 3600.0),
            (1.0, 2.0, 4.0),
            (0.0, 0.25, 0.50, 0.55, 0.75, 1.0),
        )
    ]


def score_configurations():
    """Exactly 33 deterministic joint weight/margin candidates."""
    rng = np.random.default_rng(CALIBRATION_SEED)
    configs = [
        ScoreConfig(_normalized(m.REFERENCE_WEIGHTS), LEGACY_MARGIN_CONFIG),
        ScoreConfig({k: 1 / len(m.REFERENCE_WEIGHTS) for k in m.REFERENCE_WEIGHTS},
                    MarginConfig(1800.0, 2.0, 0.50)),
    ]
    margins = margin_candidates()
    for index, vector in enumerate(rng.dirichlet(np.ones(len(m.REFERENCE_WEIGHTS)),
                                                 MODEL_SEARCH_BUDGET - 2)):
        # Cycle through a seeded permutation so mixtures and scales are searched
        # jointly without increasing the score family's budget.
        margin = margins[rng.permutation(len(margins))[index % len(margins)]]
        configs.append(ScoreConfig(dict(zip(m.REFERENCE_WEIGHTS, map(float, vector))), margin))
    assert len(configs) == MODEL_SEARCH_BUDGET
    return configs


def learned_configurations():
    """Exactly 33 deterministic RF/margin candidates (same budget as RACS)."""
    reference = LearnedConfig(
        RandomForestConfig(64, 5, 5, 1.0), LEGACY_MARGIN_CONFIG
    )
    forest_grid = [
        RandomForestConfig(trees, depth, leaf, features)
        for trees, depth, leaf, features in itertools.product(
            (32, 64, 128), (3, 5, 8, None), (2, 5, 10), (0.5, 0.75, 1.0)
        )
    ]
    joint = [LearnedConfig(forest, margin)
             for forest, margin in itertools.product(forest_grid, margin_candidates())
             if LearnedConfig(forest, margin) != reference]
    order = np.random.default_rng(CALIBRATION_SEED).permutation(len(joint))
    configs = [reference] + [joint[i] for i in order[:MODEL_SEARCH_BUDGET - 1]]
    assert len(configs) == MODEL_SEARCH_BUDGET
    return configs


def select_development_only(frame, heldout_satellites, metric="reward"):
    """Choose a candidate without reading any held-out metric value."""
    required = {"candidate", "satellites", "instance", "stress", metric}
    if not required.issubset(frame):
        raise ValueError(f"selection frame is missing {sorted(required-set(frame))}")
    development = frame[frame.satellites != heldout_satellites].copy()
    if development.empty:
        raise ValueError("selection needs at least one development fleet group")
    if not np.isfinite(development[metric]).all():
        raise ValueError("development scores must be finite")
    counts = development.groupby(["candidate", "satellites", "instance", "stress"]).size()
    expected = counts.groupby(["satellites", "instance", "stress"]).max()
    if len(counts) != len(expected) * development.candidate.nunique() or not (counts == 1).all():
        raise ValueError("every candidate must cover every development condition exactly once")
    # Instances/stresses are averaged within a fleet group, then fleet groups
    # receive equal weight.  Candidate ID is a deterministic final tie-break.
    scores = (development.groupby(["candidate", "satellites"])[metric].mean()
              .groupby("candidate").mean())
    best = scores.max()
    return int(scores[np.isclose(scores, best, rtol=0, atol=1e-12)].index.min())


def factorial_profiles():
    for deadline, bandwidth, volume in itertools.product(
        (1.0, 0.85, 0.70, 0.55),
        (1.0, 0.80, 0.65, 0.50),
        (1.0, 1.20, 1.35, 1.50),
    ):
        label = f"d{deadline:.2f}_b{bandwidth:.2f}_v{volume:.2f}"
        yield label, StressProfile(deadline, bandwidth, volume)


def _forest(config):
    return RandomForestRegressor(
        n_estimators=config.n_estimators,
        max_depth=config.max_depth,
        min_samples_leaf=config.min_samples_leaf,
        max_features=config.max_features,
        random_state=config.random_state,
        n_jobs=1,
    )


def _examples(paths, sizes_by_path, allowed_sizes, margin, cache):
    X, y = [], []
    key_margin = tuple(asdict(margin).values())
    for path in paths:
        if sizes_by_path[path] not in allowed_sizes:
            continue
        key = (path, key_margin)
        if key not in cache:
            cache[key] = learning_examples(m.load_instance(
                path, margin_config=margin, deadline_floor_seconds=1
            ))
        xs, ys = cache[key]
        X.extend(xs); y.extend(ys)
    if not y:
        raise ValueError("no training examples for requested fleet groups")
    return X, y


def run_score_search(paths, configs, out, protocol_sha256, manifest_path, manifest):
    rows = []
    for candidate, config in enumerate(configs):
        checkpoint = out / "checkpoints" / "score_search" / f"candidate_{candidate:02d}.json"
        payload = _read_checkpoint(checkpoint, protocol_sha256)
        if payload is None:
            candidate_rows = []
            for path in paths:
                for stress in NAMED_STRESSES:
                    instance = m.load_instance(path, stress, margin_config=config.margin,
                                               deadline_floor_seconds=1)
                    row, _ = m.evaluate(instance, weights=config.weights)
                    candidate_rows.append(dict(row, candidate=candidate))
            payload = {"candidate": candidate, "rows": candidate_rows}
            _write_checkpoint(checkpoint, protocol_sha256, payload)
            source = "computed"
        else:
            if payload.get("candidate") != candidate:
                raise ValueError(f"Candidate identity mismatch in {checkpoint}")
            source = "resumed"
        rows.extend(payload["rows"])
        _update_progress(manifest_path, manifest, "score_search",
                         candidate + 1, len(configs))
        print(f"score configuration {candidate+1}/{len(configs)} ({source})", flush=True)
    frame = pd.DataFrame(rows)
    frame = frame.sort_values(["candidate", "satellites", "instance", "stress"]).reset_index(drop=True)
    _atomic_write_frame(out / "score_search.csv", frame)
    _update_progress(manifest_path, manifest, "score_search",
                     len(configs), len(configs), "complete")
    return frame


def run_learned_nested(paths, sizes_by_path, configs, out, protocol_sha256,
                       manifest_path, manifest):
    """Nested RF selection with the same 33-setting budget as the score family."""
    sizes = sorted(set(sizes_by_path.values()))
    cache, search_rows, outer_rows, folds = {}, [], [], []
    total_search_units = len(sizes) * len(configs)
    complete_search_units = 0
    for outer in sizes:
        development = [size for size in sizes if size != outer]
        if len(development) < 2:
            raise ValueError("nested tuning needs at least three fleet-size groups")
        for candidate, config in enumerate(configs):
            checkpoint = (out / "checkpoints" / "rf_inner_search"
                          / f"outer_{outer}_candidate_{candidate:02d}.json")
            payload = _read_checkpoint(checkpoint, protocol_sha256)
            if payload is None:
                candidate_rows = []
                for inner in development:
                    train_sizes = [size for size in development if size != inner]
                    X, y = _examples(paths, sizes_by_path, train_sizes, config.margin, cache)
                    model = _forest(config.forest).fit(X, y)
                    for path in paths:
                        if sizes_by_path[path] != inner:
                            continue
                        for stress in NAMED_STRESSES:
                            instance = m.load_instance(path, stress, margin_config=config.margin,
                                                       deadline_floor_seconds=1)
                            row, _ = m.evaluate(instance, policy="learned", model=model)
                            candidate_rows.append(dict(row, outer=outer, candidate=candidate))
                payload = {"outer": outer, "candidate": candidate, "rows": candidate_rows}
                _write_checkpoint(checkpoint, protocol_sha256, payload)
                source = "computed"
            else:
                if payload.get("outer") != outer or payload.get("candidate") != candidate:
                    raise ValueError(f"RF candidate identity mismatch in {checkpoint}")
                source = "resumed"
            search_rows.extend(payload["rows"])
            complete_search_units += 1
            _update_progress(manifest_path, manifest, "rf_inner_search",
                             complete_search_units, total_search_units)
            print(f"RF outer {outer}: configuration {candidate+1}/{len(configs)} "
                  f"({source})", flush=True)
        inner_frame = pd.DataFrame([r for r in search_rows if r["outer"] == outer])
        # Here all rows are development data relative to the outer group; using
        # a sentinel absent group makes the same audited selector applicable.
        selected = select_development_only(inner_frame, -1)
        config = configs[selected]
        checkpoint = out / "checkpoints" / "rf_outer_results" / f"outer_{outer}.json"
        payload = _read_checkpoint(checkpoint, protocol_sha256)
        if payload is None:
            X, y = _examples(paths, sizes_by_path, development, config.margin, cache)
            model = _forest(config.forest).fit(X, y)
            fold = dict(heldout_satellites=outer, selected_candidate=selected,
                        config=dict(forest=asdict(config.forest), margin=asdict(config.margin)))
            heldout_rows = []
            for path in paths:
                if sizes_by_path[path] != outer:
                    continue
                for stress in NAMED_STRESSES:
                    instance = m.load_instance(path, stress, margin_config=config.margin,
                                               deadline_floor_seconds=1)
                    row, _ = m.evaluate(instance, policy="learned", model=model)
                    heldout_rows.append(dict(row, candidate=selected))
            payload = {"outer": outer, "selected_candidate": selected,
                       "fold": fold, "rows": heldout_rows}
            _write_checkpoint(checkpoint, protocol_sha256, payload)
        elif (payload.get("outer") != outer
              or payload.get("selected_candidate") != selected):
            raise ValueError(
                f"Saved RF outer result in {checkpoint} disagrees with reconstructed selection"
            )
        folds.append(payload["fold"])
        outer_rows.extend(payload["rows"])
        _update_progress(manifest_path, manifest, "rf_outer_results",
                         len(folds), len(sizes))
    search_frame = pd.DataFrame(search_rows).sort_values(
        ["outer", "candidate", "satellites", "instance", "stress"]
    ).reset_index(drop=True)
    outer_frame = pd.DataFrame(outer_rows).sort_values(
        ["satellites", "instance", "stress"]
    ).reset_index(drop=True)
    _atomic_write_frame(out / "rf_inner_search.csv", search_frame)
    _atomic_write_frame(out / "rf_outer_results.csv", outer_frame)
    _atomic_write_json(out / "rf_fold_configs.json", folds)
    _update_progress(manifest_path, manifest, "rf_inner_search",
                     total_search_units, total_search_units, "complete")
    _update_progress(manifest_path, manifest, "rf_outer_results",
                     len(sizes), len(sizes), "complete")


def selected_score_folds(search, configs, out):
    rows, folds = [], []
    for outer in sorted(search.satellites.unique()):
        selected = select_development_only(search, outer)
        config = configs[selected]
        heldout = search[(search.satellites == outer) & (search.candidate == selected)].copy()
        rows.append(heldout)
        folds.append(dict(heldout_satellites=int(outer), selected_candidate=selected,
                          weights=config.weights, margin=asdict(config.margin)))
    frame = pd.concat(rows, ignore_index=True)
    frame = frame.sort_values(["satellites", "instance", "stress"]).reset_index(drop=True)
    _atomic_write_frame(out / "score_outer_results.csv", frame)
    _atomic_write_json(out / "score_fold_configs.json", folds)
    return folds


def run_sensitivities(paths, sizes_by_path, fold_rows, out, protocol_sha256,
                      manifest_path, manifest):
    by_size = {row["heldout_satellites"]: row for row in fold_rows}
    factorial, floors, bands = [], [], []
    band_sets = {
        "reported_3_3_4": REPORTING_PRIORITY_BANDS,
        "two_equal_width": ((1, 5), (6, 10)),
        "five_equal_width": ((1, 2), (3, 4), (5, 6), (7, 8), (9, 10)),
    }
    for path_index, path in enumerate(paths):
        size = sizes_by_path[path]
        selected = by_size[size]
        weights = selected["weights"]
        margin = MarginConfig(**selected["margin"])
        checkpoint = out / "checkpoints" / "sensitivities" / f"{path.stem}.json"
        payload = _read_checkpoint(checkpoint, protocol_sha256)
        if payload is None:
            path_factorial, path_floors, path_bands = [], [], []
            for label, profile in factorial_profiles():
                instance = m.load_instance(path, label, stress_profile=profile,
                                           margin_config=margin, deadline_floor_seconds=1)
                row, _ = m.evaluate(instance, weights=weights)
                path_factorial.append(dict(row, deadline_factor=profile.deadline_factor,
                                           bandwidth_factor=profile.bandwidth_factor,
                                           volume_factor=profile.volume_factor))
            for floor in DEADLINE_FLOOR_SENSITIVITY_SECONDS:
                for stress in NAMED_STRESSES:
                    instance = m.load_instance(path, stress, margin_config=margin,
                                               deadline_floor_seconds=floor)
                    row, _ = m.evaluate(instance, weights=weights)
                    path_floors.append(row)
            for name, priority_bands in band_sets.items():
                instance = m.load_instance(path, "combined", margin_config=margin,
                                           deadline_floor_seconds=1)
                row, _ = m.evaluate(instance, weights=weights,
                                    priority_bands=priority_bands)
                path_bands.append(dict(row, band_definition=name,
                                       bands=json.dumps(priority_bands)))
            payload = {"file": path.name, "factorial": path_factorial,
                       "deadline_floors": path_floors, "priority_bands": path_bands}
            _write_checkpoint(checkpoint, protocol_sha256, payload)
            source = "computed"
        else:
            if payload.get("file") != path.name:
                raise ValueError(f"Dataset identity mismatch in {checkpoint}")
            source = "resumed"
        factorial.extend(payload["factorial"])
        floors.extend(payload["deadline_floors"])
        bands.extend(payload["priority_bands"])
        _update_progress(manifest_path, manifest, "sensitivities",
                         path_index + 1, len(paths))
        print(f"sensitivity dataset {path_index+1}/{len(paths)} ({source})", flush=True)
    factorial_frame = pd.DataFrame(factorial).sort_values(
        ["satellites", "instance", "deadline_factor", "bandwidth_factor", "volume_factor"]
    ).reset_index(drop=True)
    floor_frame = pd.DataFrame(floors).sort_values(
        ["satellites", "instance", "deadline_floor_seconds", "stress"]
    ).reset_index(drop=True)
    band_frame = pd.DataFrame(bands).sort_values(
        ["satellites", "instance", "band_definition"]
    ).reset_index(drop=True)
    _atomic_write_frame(out / "stress_factorial.csv", factorial_frame)
    _atomic_write_frame(out / "deadline_floor_sensitivity.csv", floor_frame)
    _atomic_write_frame(out / "priority_band_sensitivity.csv", band_frame)
    _update_progress(manifest_path, manifest, "sensitivities",
                     len(paths), len(paths), "complete")


def _paired_bootstrap_rows(frame, first_method, second_method):
    """Paired instance-level uncertainty; stress transforms remain separate analyses."""
    rows = []
    for stress, subframe in frame.groupby("stress"):
        table = subframe.pivot(index="instance", columns="method",
                               values=["completion", "reward"])
        for metric in ("completion", "reward"):
            paired = table[metric][[first_method, second_method]].dropna()
            differences = (paired[first_method] - paired[second_method]).to_numpy(dtype=float)
            if not len(differences):
                continue
            rng = np.random.default_rng(CALIBRATION_SEED)
            boot = rng.choice(differences, size=(10000, len(differences)), replace=True).mean(axis=1)
            observed = abs(float(differences.mean()))
            null = np.asarray([
                abs(float(np.mean(differences * np.asarray(signs))))
                for signs in itertools.product((-1.0, 1.0), repeat=len(differences))
            ])
            p_value = float(np.mean(null >= observed - 1e-15))
            rows.append({
                "stress": stress,
                "metric": metric,
                "comparison": f"{first_method} minus {second_method}",
                "independent_units": len(differences),
                "mean_delta": float(differences.mean()),
                "ci_low": float(np.quantile(boot, 0.025)),
                "ci_high": float(np.quantile(boot, 0.975)),
                "paired_sign_permutation_p": p_value,
                "wins": int((differences > 1e-12).sum()),
                "ties": int((np.abs(differences) <= 1e-12).sum()),
                "losses": int((differences < -1e-12).sum()),
            })
    evidence = pd.DataFrame(rows)
    if evidence.empty:
        return evidence
    # Completion and reward are separate predeclared families across five
    # stress profiles. Holm correction is therefore applied within metric.
    evidence["p_holm"] = np.nan
    for _, indices in evidence.groupby("metric").groups.items():
        ordered = sorted(indices, key=lambda index: evidence.loc[index, "paired_sign_permutation_p"])
        adjusted = []
        for rank, index in enumerate(ordered):
            adjusted.append((len(ordered) - rank)
                            * evidence.loc[index, "paired_sign_permutation_p"])
        adjusted = np.minimum(1.0, np.maximum.accumulate(adjusted))
        evidence.loc[ordered, "p_holm"] = adjusted
    return evidence.sort_values(["metric", "stress"]).reset_index(drop=True)


def write_result_summaries(out, include_rf):
    score = pd.read_csv(out / "score_outer_results.csv")
    score["method"] = "selected_racs"
    frames = [score]
    if include_rf:
        learned = pd.read_csv(out / "rf_outer_results.csv")
        learned["method"] = "selected_random_forest"
        frames.append(learned)
    outer = pd.concat(frames, ignore_index=True)
    metrics = ["completion", "reward", "congestion", "fairness", "runtime_ms"]
    summary = (outer.groupby(["stress", "method"])[metrics]
               .agg(["mean", "std", "count"]).reset_index())
    summary.columns = ["_".join(part for part in column if part)
                       if isinstance(column, tuple) else column
                       for column in summary.columns]
    _atomic_write_frame(out / "outer_method_summary.csv", summary)
    if include_rf:
        evidence = _paired_bootstrap_rows(
            outer, "selected_racs", "selected_random_forest"
        )
        _atomic_write_frame(out / "paired_racs_rf_evidence.csv", evidence)

    factorial = pd.read_csv(out / "stress_factorial.csv")
    factorial_summary = (factorial.groupby(
        ["deadline_factor", "bandwidth_factor", "volume_factor"]
    )[["completion", "reward", "deadline_floor_clips"]].mean().reset_index())
    _atomic_write_frame(out / "stress_factorial_summary.csv", factorial_summary)

    floors = pd.read_csv(out / "deadline_floor_sensitivity.csv")
    floor_summary = (floors.groupby(["deadline_floor_seconds", "stress"])
                     [["completion", "reward", "deadline_floor_clips"]]
                     .mean().reset_index())
    _atomic_write_frame(out / "deadline_floor_summary.csv", floor_summary)

    bands = pd.read_csv(out / "priority_band_sensitivity.csv")
    invariance = bands.groupby("instance")[["completed", "reward"]].nunique()
    if (invariance > 1).any().any():
        raise AssertionError("Reporting-only priority bands changed a scheduling outcome")
    band_summary = (bands.groupby("band_definition")
                    [["completion", "reward", "fairness"]].mean().reset_index())
    _atomic_write_frame(out / "priority_band_summary.csv", band_summary)


def _primary_output_hashes(out, include_rf):
    names = [
        "score_search.csv", "score_fold_configs.json", "score_outer_results.csv",
        "stress_factorial.csv", "stress_factorial_summary.csv",
        "deadline_floor_sensitivity.csv", "deadline_floor_summary.csv",
        "priority_band_sensitivity.csv", "priority_band_summary.csv",
        "outer_method_summary.csv", "parameter_registry.json", "protocol.json",
    ]
    if include_rf:
        names.extend(["rf_inner_search.csv", "rf_outer_results.csv",
                      "rf_fold_configs.json", "paired_racs_rf_evidence.csv"])
    return {name: _sha256_file(out / name) for name in names}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset-dir", type=Path, required=True)
    parser.add_argument("--dataset-archive", type=Path,
                        help="Optional original archive recorded and hashed for provenance.")
    parser.add_argument("--output-dir", type=Path,
                        default=Path("results/parameter_robustness"))
    parser.add_argument("--skip-rf", action="store_true",
                        help="Run score/stress audits only; record that RF tuning was skipped.")
    args = parser.parse_args()
    paths = sorted(args.dataset_dir.resolve().glob("*.json"))
    if not paths:
        raise ValueError("No benchmark JSON instances found; results are not synthesized.")
    if args.dataset_archive is not None and not args.dataset_archive.is_file():
        raise ValueError(f"Dataset archive does not exist: {args.dataset_archive}")
    out = args.output_dir.resolve()
    out.mkdir(parents=True, exist_ok=True)
    base = {path: m.load_instance(path, deadline_floor_seconds=1) for path in paths}
    sizes_by_path = {path: instance["satellites"] for path, instance in base.items()}
    if len(set(sizes_by_path.values())) < 3:
        raise ValueError("Nested score/RF selection requires at least three fleet-size groups.")
    score_configs = score_configurations()
    learned_configs = learned_configurations()
    dataset_inventory = [{
        "file": path.name,
        "bytes": path.stat().st_size,
        "sha256": _sha256_file(path),
        "instance": base[path]["name"],
        "satellites": base[path]["satellites"],
        "tasks": len(base[path]["tasks"]),
    } for path in paths]
    configuration = dict(
        seed=CALIBRATION_SEED,
        named_stresses=list(NAMED_STRESSES),
        factorial_profiles=[dict(label=label, **asdict(profile))
                            for label, profile in factorial_profiles()],
        deadline_floor_sensitivity_seconds=list(DEADLINE_FLOOR_SENSITIVITY_SECONDS),
        priority_band_definitions={
            "reported_3_3_4": REPORTING_PRIORITY_BANDS,
            "two_equal_width": ((1, 5), (6, 10)),
            "five_equal_width": ((1, 2), (3, 4), (5, 6), (7, 8), (9, 10)),
        },
        score_configs=[dict(weights=c.weights, margin=asdict(c.margin)) for c in score_configs],
        learned_configs=[dict(forest=asdict(c.forest), margin=asdict(c.margin))
                         for c in learned_configs],
        rf_skipped=args.skip_rf,
    )
    protocol_core = dict(
        protocol_schema_version=PROTOCOL_SCHEMA_VERSION,
        seed=CALIBRATION_SEED,
        primary_metric="completed-priority fraction",
        outer_group="satellite count; every stress and instance of the count held out",
        score_search_budget=len(score_configs),
        random_forest_search_budget=len(learned_configs),
        deadline_floor_primary_seconds=1,
        configuration_sha256=_sha256_bytes(_canonical_json(configuration).encode()),
        configuration=configuration,
        datasets=dataset_inventory,
        dataset_archive=(None if args.dataset_archive is None else {
            "file": args.dataset_archive.name,
            "bytes": args.dataset_archive.stat().st_size,
            "sha256": _sha256_file(args.dataset_archive),
        }),
        source_sha256=_source_hashes(),
        caveat=("Fleet-size folds are benchmark groups, not independent operators or field "
                "deployments. Factorial stresses are controlled transformations."),
    )
    protocol_sha256 = _sha256_bytes(_canonical_json(protocol_core).encode())
    protocol = dict(protocol_core, protocol_sha256=protocol_sha256)
    protocol_path = out / "protocol.json"
    if protocol_path.exists():
        saved_protocol = json.loads(protocol_path.read_text())
        if saved_protocol.get("protocol_sha256") != protocol_sha256:
            raise ValueError(
                "Output directory contains a different protocol. Use a fresh output directory; "
                "cross-protocol checkpoint reuse is forbidden."
            )
    elif any(out.iterdir()):
        raise ValueError(
            "Refusing to place a new protocol in a nonempty output directory. "
            "Use a fresh directory."
        )
    else:
        # The immutable protocol is committed before any search is evaluated.
        _atomic_write_json(protocol_path, protocol)
    write_registry(out / "parameter_registry.json")

    manifest_path = out / "run_manifest.json"
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text())
        if manifest.get("protocol_sha256") != protocol_sha256:
            raise ValueError("Run manifest does not match the immutable protocol")
        manifest["resume_count"] = int(manifest.get("resume_count", 0)) + 1
        manifest["status"] = "running"
        manifest.pop("error", None)
    else:
        root = Path(__file__).resolve().parents[1]
        manifest = {
            "run_manifest_schema_version": 1,
            "protocol_sha256": protocol_sha256,
            "status": "running",
            "started_utc": _utc_now(),
            "updated_utc": _utc_now(),
            "completed_utc": None,
            "resume_count": 0,
            "command": [sys.executable, str(Path(__file__).resolve()), *sys.argv[1:]],
            "python": {"executable": sys.executable, "version": platform.python_version()},
            "platform": platform.platform(),
            "packages": {
                "numpy": np.__version__, "pandas": pd.__version__,
                "scikit_learn": sklearn.__version__,
            },
            "git": _git_state(root),
            "determinism": {
                "calibration_seed": CALIBRATION_SEED,
                "random_forest_n_jobs": 1,
                "note": ("Runtime columns are machine-dependent; scheduling outcomes and "
                         "selected configurations are deterministic for the recorded inputs."),
            },
            "stages": {},
        }
    _atomic_write_json(manifest_path, manifest)

    completed_marker = out / "COMPLETED"
    if completed_marker.exists() and manifest.get("completed_utc"):
        expected = manifest.get("primary_output_sha256", {})
        current = {name: _sha256_file(out / name) for name in expected}
        if current != expected:
            raise ValueError("A completed run has modified or missing primary outputs")
        print(f"Protocol {protocol_sha256} was already completed and verified.", flush=True)
        return

    tick = time.perf_counter()
    try:
        search = run_score_search(paths, score_configs, out, protocol_sha256,
                                  manifest_path, manifest)
        folds = selected_score_folds(search, score_configs, out)
        _update_progress(manifest_path, manifest, "score_outer_selection",
                         len(folds), len(folds), "complete")
        run_sensitivities(paths, sizes_by_path, folds, out, protocol_sha256,
                          manifest_path, manifest)
        if not args.skip_rf:
            run_learned_nested(paths, sizes_by_path, learned_configs, out,
                               protocol_sha256, manifest_path, manifest)
        else:
            _update_progress(manifest_path, manifest, "rf_inner_search", 0, 0, "skipped")
            _update_progress(manifest_path, manifest, "rf_outer_results", 0, 0, "skipped")
        write_result_summaries(out, include_rf=not args.skip_rf)
        _update_progress(manifest_path, manifest, "summaries", 1, 1, "complete")
        manifest["status"] = "complete"
        manifest["completed_utc"] = _utc_now()
        manifest["updated_utc"] = manifest["completed_utc"]
        manifest["wall_seconds_this_invocation"] = time.perf_counter() - tick
        manifest["primary_output_sha256"] = _primary_output_hashes(
            out, include_rf=not args.skip_rf
        )
        _atomic_write_json(manifest_path, manifest)
        _atomic_write_json(completed_marker, {
            "status": "complete", "protocol_sha256": protocol_sha256,
            "completed_utc": manifest["completed_utc"],
        })
    except BaseException as error:
        manifest["status"] = "interrupted" if isinstance(error, KeyboardInterrupt) else "failed"
        manifest["updated_utc"] = _utc_now()
        manifest["error"] = {"type": type(error).__name__, "message": str(error)}
        manifest["wall_seconds_this_invocation"] = time.perf_counter() - tick
        _atomic_write_json(manifest_path, manifest)
        raise


if __name__ == "__main__":
    main()
