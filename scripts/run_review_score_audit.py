"""Paired RACS score ablation/sensitivity audit on the paper's two geometries.

The audit holds workload, contact windows, request order, feasibility checks,
candidate generation, and tie-breaking constant. Only the plan-ranking score
changes. It is a diagnostic on two supplied benchmark geometries, not a sample
of independent operational constellations.
"""
from __future__ import annotations

import argparse
import copy
import csv
import hashlib
import json
import math
from pathlib import Path
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import matched_scheduler as m
import rolling_horizon_batch_scheduler as batch
from run_full_track_regime_sweep import transformed


def sigmoid(value: float) -> float:
    return 1.0 / (1.0 + math.exp(-max(-60.0, min(60.0, value))))


def terms(plan, task, instance, capacity_basis="nominal"):
    """Recompute score features from the exact selected plan.

    ``plan.capacity`` is nominal booked capacity. Since every evaluated S2G
    link in this protocol has one common usable-rate factor, multiplying by
    that factor gives the corresponding usable-capacity score feature without
    changing the feasibility test or the candidate set.
    """
    cfg = instance["margin_config"]
    capacity = plan.capacity
    if capacity_basis == "usable":
        capacity *= float(instance["raw"].get("physics", {}).get("s2g_capacity_factor", 1.0))
    time_margin = sigmoid((task["deadline"] - plan.completion) / cfg.time_scale_seconds)
    capacity_margin = sigmoid((capacity - plan.volume) / cfg.capacity_scale_gb)
    margin = cfg.time_mix * time_margin + (1.0 - cfg.time_mix) * capacity_margin
    rho = plan.volume / max(capacity, 1e-9)
    risk = min(1.0, rho) * (1.0 - margin)
    return {
        "time_margin": time_margin,
        "capacity_margin": capacity_margin,
        "margin": margin,
        "spread": plan.spread,
        "congestion": rho,
        "risk": risk,
        "relay": float(len(plan.relays)),
        "delay": plan.delay,
    }


def score(plan, task, instance, variant, weights, capacity_basis="nominal"):
    x = terms(plan, task, instance, capacity_basis)
    margin = x["margin"]
    if variant == "no_deadline_margin":
        margin -= instance["margin_config"].time_mix * x["time_margin"]
    elif variant == "no_capacity_margin":
        margin -= (1.0 - instance["margin_config"].time_mix) * x["capacity_margin"]
    active = {
        "margin": margin,
        "spread": x["spread"],
        "congestion": x["congestion"],
        "risk": x["risk"],
        "relay": x["relay"],
        "delay": x["delay"],
    }
    if variant.startswith("zero_"):
        active[variant.removeprefix("zero_")] = 0.0
    if variant in active:
        active[variant] = 0.0
    return (weights["margin"] * active["margin"]
            + weights["spread"] * active["spread"]
            - weights["congestion"] * active["congestion"]
            - weights["risk"] * active["risk"]
            - weights["relay"] * active["relay"]
            - weights["delay"] * active["delay"])


def run_policy(instance, variant, weights, capacity_basis="nominal", order="lifetime"):
    ledger = m.Ledger()
    accepted = []
    selected = []
    task_map = {task["id"]: task for task in instance["tasks"]}
    for task in m.ordered_tasks(instance, order=order):
        plans = m.candidate_plans(instance, task, ledger)
        plans = [plan for plan in plans if batch.physics_feasible(instance, plan)]
        if not plans:
            continue
        plan = max(plans, key=lambda p: (score(p, task, instance, variant, weights,
                                               capacity_basis),
                                         -p.completion, p.variant))
        m.commit(plan, ledger)
        accepted.append(plan)
        selected.append(plan)
    m.validate_schedule(instance, accepted)
    accepted_ids = {plan.task_id for plan in accepted}
    return {
        "completed": len(accepted),
        "offered": len(instance["tasks"]),
        "completion": len(accepted) / max(1, len(instance["tasks"])),
        "priority_points": sum(task_map[i]["priority"] for i in accepted_ids),
        "priority_fraction": sum(task_map[i]["priority"] for i in accepted_ids)
                           / max(1, sum(t["priority"] for t in instance["tasks"])),
        "relay_requests": sum(bool(plan.relays) for plan in accepted),
        "selected_plan_count": len(selected),
        "selected_plan_signature": hashlib.sha256(json.dumps(
            [(p.task_id, p.variant, p.completion,
              [(d[0], d[1], d[2], d[3]) for d in p.deliveries],
              [(r[0], r[1], r[2], r[3]) for r in p.relays]) for p in selected],
            sort_keys=True).encode()).hexdigest(),
    }


def variants():
    output = [("reference", "nominal", dict(m.REFERENCE_WEIGHTS))]
    for component in m.REFERENCE_WEIGHTS:
        output.append((f"zero_{component}", "nominal", dict(m.REFERENCE_WEIGHTS)))
    for component in ("no_deadline_margin", "no_capacity_margin", "spread",
                      "congestion", "risk", "relay", "delay"):
        output.append((component, "nominal", dict(m.REFERENCE_WEIGHTS)))
    for component in m.REFERENCE_WEIGHTS:
        for multiplier in (0.8, 1.2):
            weights = dict(m.REFERENCE_WEIGHTS)
            weights[component] *= multiplier
            output.append((f"{component}_weight_x{multiplier:.1f}", "nominal", weights))
    output.append(("usable_capacity_score", "usable", dict(m.REFERENCE_WEIGHTS)))
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, required=True,
                        help="Directory containing three/geometry.json and twenty/geometry.json")
    parser.add_argument("--physics", type=Path, default=ROOT / "parameters/full_track_physics.json")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    physics = json.loads(args.physics.read_text())
    rows = []
    source_hashes = {}
    for case in ("three", "twenty"):
        source = args.data_root / case / "geometry.json"
        raw_bytes = source.read_bytes()
        source_hashes[case] = hashlib.sha256(raw_bytes).hexdigest()
        raw = json.loads(raw_bytes)
        for profile in (0.0, 0.1):
            for isl in (False, True):
                view = transformed(raw, 1, isl, profile, physics)
                for mode in ("whole", "whole_setup", "shared"):
                    data = copy.deepcopy(view)
                    if mode in ("whole_setup", "shared"):
                        data["downlink_guard_seconds"] = 10
                    if mode == "whole_setup":
                        # Reserve each pass exclusively, but charge the same
                        # setup delay as shared mode. This separates setup
                        # treatment from reservation granularity.
                        data["whole_pass_with_setup"] = True
                    input_path = args.output / "_audit_instance.json"
                    input_path.write_text(json.dumps(data))
                    instance = m.load_instance(input_path)
                    # The loader intentionally exposes booking mode separately
                    # from the raw scenario; set the guard on its runtime view.
                    if mode in ("whole_setup", "shared"):
                        instance["downlink_guard_seconds"] = 10
                    if mode == "whole_setup":
                        instance["whole_pass_with_setup"] = True
                    for task in instance["tasks"]:
                        for atom in task["atoms"]:
                            atom["volume"] = 0.01
                    condition = dict(case=case, profile=profile, isl=int(isl), mode=mode,
                                     setup_seconds=(0 if mode == "whole" else 10),
                                     tasks=len(instance["tasks"]))
                    for variant, basis, weights in variants():
                        outcome = run_policy(instance, variant, weights, basis)
                        rows.append({**condition, "variant": variant,
                                     "capacity_basis": basis, **outcome})
                    for order in ("deadline", "priority", "volume"):
                        outcome = run_policy(instance, "reference",
                                             dict(m.REFERENCE_WEIGHTS), order=order)
                        rows.append({**condition, "variant": f"order_{order}",
                                     "capacity_basis": "nominal", **outcome})
        print(f"finished {case}", flush=True)
    (args.output / "score_audit.csv").write_text(
        "\n".join([",".join(rows[0].keys())]
                 + [",".join(str(row[k]) for k in rows[0]) for row in rows]) + "\n")
    reference = {(r["case"], r["profile"], r["isl"], r["mode"]): r
                 for r in rows if r["variant"] == "reference"}
    summary = []
    for variant in dict.fromkeys(r["variant"] for r in rows):
        if variant == "reference":
            continue
        current = [r for r in rows if r["variant"] == variant]
        deltas = [r for r in current if (r["case"], r["profile"], r["isl"], r["mode"]) in reference]
        diffs = [{key: r[key] - reference[(r["case"], r["profile"], r["isl"], r["mode"])][key]
                  for key in ("completion", "priority_points", "relay_requests")}
                 for r in deltas]
        signatures_changed = sum(
            r["selected_plan_signature"] != reference[(r["case"], r["profile"], r["isl"], r["mode"])]["selected_plan_signature"]
            for r in deltas)
        summary.append({
            "variant": variant,
            "conditions": len(deltas),
            "selected_plan_changes": signatures_changed,
            "completion_wins": sum(d["completion"] > 0 for d in diffs),
            "completion_ties": sum(d["completion"] == 0 for d in diffs),
            "completion_losses": sum(d["completion"] < 0 for d in diffs),
            "completion_delta_mean_pp": 100 * float(np.mean([d["completion"] for d in diffs])),
            "priority_wins": sum(d["priority_points"] > 0 for d in diffs),
            "priority_ties": sum(d["priority_points"] == 0 for d in diffs),
            "priority_losses": sum(d["priority_points"] < 0 for d in diffs),
            "priority_delta_mean_points": float(np.mean([d["priority_points"] for d in diffs])),
            "relay_fewer": sum(d["relay_requests"] < 0 for d in diffs),
            "relay_same": sum(d["relay_requests"] == 0 for d in diffs),
            "relay_more": sum(d["relay_requests"] > 0 for d in diffs),
            "relay_delta_mean_requests": float(np.mean([d["relay_requests"] for d in diffs])),
        })
    with (args.output / "score_audit_summary.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(summary[0]))
        writer.writeheader()
        writer.writerows(summary)
    manifest = {
        "protocol": "paired score ablation and one-at-a-time +/-20% weight sensitivity",
        "geometry_cases": ["three", "twenty"],
        "profiles": [0.0, 0.1],
        "isl_enabled": [False, True],
        "booking_modes": {
            "whole": "whole-pass reservation; no separate setup charge (reference protocol)",
            "whole_setup": "whole-pass reservation; same 10-s setup charged before transmission",
            "shared": "shared-pass reservations; 10-s setup charged per booking"},
        "request_order_ablation": {
            "reference": "lifetime, then priority, data volume and identifier",
            "alternatives": ["deadline", "priority", "volume"],
            "all other scheduler components held fixed": True},
        "payload_gb": 0.01,
        "reference_weights": m.REFERENCE_WEIGHTS,
        "usable_capacity_variant": "score margin and occupancy use nominal booked capacity times the scenario's S2G usable-rate factor; feasibility and candidate generation are unchanged",
        "source_sha256": source_hashes,
        "rows": len(rows),
    }
    (args.output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    (args.output / "_audit_instance.json").unlink()
    print(f"wrote {len(rows)} paired outcomes to {args.output}", flush=True)


if __name__ == "__main__":
    main()
