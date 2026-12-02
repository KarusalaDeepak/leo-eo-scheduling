"""Build a no-simulation audit from the already verified RACS result files.

This does not replace the raw-data robustness run.  It records exactly which
coefficient questions are answered by existing evidence and which require a new
run through ``run_parameter_robustness.py``.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from parameter_registry import registry_rows, write_registry


ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "results" / "parameter_audit"


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    write_registry(OUT / "parameter_registry.json")
    write_registry(ROOT / "parameters" / "parameter_registry.json")

    folds = json.loads((ROOT / "results/weight_calibration/fold_weights.json").read_text())
    keys = list(folds[0]["weights"])
    vectors = np.asarray([[fold["weights"][key] for key in keys] for fold in folds])
    stability = []
    for i, first in enumerate(folds):
        for j in range(i + 1, len(folds)):
            second = folds[j]
            a, b = vectors[i], vectors[j]
            stability.append(dict(
                first_heldout=first["heldout_satellites"],
                second_heldout=second["heldout_satellites"],
                same_candidate=first["candidate"] == second["candidate"],
                l1_distance=float(np.abs(a-b).sum()),
                max_absolute_difference=float(np.abs(a-b).max()),
                cosine_similarity=float(a.dot(b)/(np.linalg.norm(a)*np.linalg.norm(b))),
            ))
    pd.DataFrame(stability).to_csv(OUT / "weight_stability.csv", index=False)

    heldout = pd.read_csv(ROOT / "results/weight_calibration/heldout_results.csv")
    heldout["policy"] = heldout["policy"].replace({"default": "legacy_reference"})
    metrics = ["completion", "reward", "congestion", "fairness"]
    outcome = heldout.groupby("policy")[metrics].mean().reset_index()
    outcome.to_csv(OUT / "heldout_outcome_summary.csv", index=False)

    runtime_files = [
        ROOT / "results/weight_calibration/search_results.csv",
        ROOT / "results/weight_calibration/heldout_results.csv",
        ROOT / "results/weight_calibration/term_ablations.csv",
    ]
    runtime_frames = [pd.read_csv(path) for path in runtime_files]
    runtime = dict(
        evaluated_schedules=sum(len(frame) for frame in runtime_frames),
        summed_scheduler_runtime_seconds=float(sum(frame.runtime_ms.sum()
                                                   for frame in runtime_frames) / 1000),
        mean_scheduler_runtime_ms=float(pd.concat(runtime_frames).runtime_ms.mean()),
        approximate_protocol_to_final_output_seconds=float(
            (ROOT / "results/weight_calibration/heldout_results.csv").stat().st_mtime
            - (ROOT / "results/weight_calibration/protocol.json").stat().st_mtime
        ),
        wall_time_note=("Approximate wall time uses saved file modification times; summed scheduler "
                        "runtime excludes CSV/JSON serialization and report construction."),
    )
    (OUT / "calibration_runtime.json").write_text(json.dumps(runtime, indent=2) + "\n")

    scale = pd.read_csv(ROOT / "results/margin_scale_sensitivity/overall_summary.csv")
    scale.to_csv(OUT / "margin_scale_evidence.csv", index=False)

    evidence = pd.DataFrame([
        dict(question="six score weights", status="partly addressed",
             evidence="33-candidate leave-one-fleet-size-out search",
             result="three folds selected candidate 6; one selected equal weights; calibrated and equal policies had identical completion/reward",
             required_next="treat calibrated result as primary and legacy weights as reference only"),
        dict(question="margin time/capacity scales", status="sensitivity completed",
             evidence="3x3 factor-of-two grid; 405 validated schedules",
             result="mean completion 65.42--65.56%; not a development-only selection",
             required_next="select in nested development folds or retain only as sensitivity"),
        dict(question="0.55/0.45 margin mixture", status="not yet evaluated",
             evidence="none in saved runs",
             result="no numerical claim permitted",
             required_next="run joint weight/mix/scale search on raw benchmark"),
        dict(question="random-forest baseline hyperparameters", status="not fairly tuned",
             evidence="one hand-set 64-tree configuration",
             result="baseline comparison is exploratory",
             required_next="run equal 33-configuration nested RF search"),
        dict(question="single stress severities", status="not factorially evaluated",
             evidence="one setting for each stress and one joint setting",
             result="conclusions apply only to those controlled transformations",
             required_next="run 4x4x4 severity factorial"),
        dict(question="60-second stressed-deadline floor", status="disclosed but unswept",
             evidence="legacy parser and current registry",
             result="not a physical or mission-derived constant",
             required_next="report clipping counts and compare 1/30/60/120 seconds"),
        dict(question="priority bands", status="reporting-only choice",
             evidence="bands do not enter scheduling decisions",
             result="can change Jain summary but not accepted tasks",
             required_next="report per-priority completion and alternative bins"),
    ])
    evidence.to_csv(OUT / "evidence_status.csv", index=False)

    candidate_counts = pd.Series([fold["candidate"] for fold in folds]).value_counts().sort_index()
    report = [
        "RACS PARAMETER AUDIT (EXISTING VERIFIED RESULTS)",
        "",
        "This report uses saved validated outputs only; it does not manufacture a raw-data rerun.",
        "The fixed 2.8/0.4/2.2/1.6/0.15/0.15 vector is now a legacy reference, not an implicit default.",
        "",
        "Outer-fold selected candidate counts:",
        candidate_counts.to_string(),
        "",
        "Pairwise selected-weight stability:",
        pd.DataFrame(stability).to_string(index=False),
        "",
        "Held-out mean outcomes:",
        outcome.to_string(index=False),
        "",
        "Runtime record:",
        json.dumps(runtime, indent=2),
        "",
        "Evidence status:",
        evidence.to_string(index=False),
        "",
        "The comprehensive raw-data rerun remains pending until the nine DataPort JSON files are supplied.",
    ]
    (OUT / "README.txt").write_text("\n".join(report) + "\n")
    # CSV form of the registry is convenient for manuscript/thesis tables.
    registry = pd.DataFrame(registry_rows())
    for column in ["value", "sensitivity"]:
        registry[column] = registry[column].map(lambda value: json.dumps(value, sort_keys=True))
    registry.to_csv(OUT / "parameter_registry.csv", index=False)
    print("\n".join(report))


if __name__ == "__main__":
    main()
