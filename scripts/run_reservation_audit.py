"""Paired request-level ISL audit on the independently generated ground contacts."""
import argparse
import csv
import json
import tempfile
from pathlib import Path

from run_full_track_regime_sweep import transformed, m, batch

ROOT = Path(__file__).resolve().parents[1]
POLICIES = {"RACS": "multi_path_racs", "Earliest": "multi_path_earliest", "Batch": "batch_racs"}


def route(p):
    if p is None:
        return ""
    # Ignore transmission time: moving a reservation alone does not change its route.
    return json.dumps([sorted((x[0], x[1]) for x in p.observations),
                       sorted((x[0], x[1]) for x in p.relays),
                       sorted((x[0], x[1]) for x in p.deliveries)], ensure_ascii=False)


def write_csv(path, rows):
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--guard", type=int, default=10)
    parser.add_argument("--out", type=Path, default=ROOT / "results/reservation_audit")
    args = parser.parse_args()
    if args.guard < 0:
        parser.error("guard must be nonnegative")
    raw = json.loads((ROOT / "data/geometry_replication/geometry.json").read_text())
    physics = json.loads((ROOT / "parameters/full_track_physics.json").read_text())
    with (ROOT / "results/geometry_replication/full_track_regime_summary.csv").open() as f:
        archive = {(int(r["stations"]), r["isl_enabled"], float(r["urgent_fraction"]), r["policy"]): r
                   for r in csv.DictReader(f)}
    summary, details = [], []
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "geometry.json"
        for guard in (None, args.guard):
            for stations in (1, 2, 4, 8):
                for profile in (0., .10):
                    paired = {}
                    for isl in (False, True):
                        path.write_text(json.dumps(transformed(raw, stations, isl, profile, physics)))
                        instance = m.load_instance(path)
                        if guard is not None:
                            instance["downlink_guard_seconds"] = guard
                        tasks = {t["id"]: t["priority"] for t in instance["tasks"]}
                        for policy, label in POLICIES.items():
                            if policy == "Batch":
                                row, plans = batch.evaluate(instance, 20, label, 1.)
                                assert all(d["status"] == 0 for d in row["batch_diagnostics"])
                            else:
                                _, plans = m.evaluate(instance, policy=policy.lower(),
                                    weights=m.REFERENCE_WEIGHTS if policy == "RACS" else None,
                                    plan_filter=batch.physics_feasible)
                            accepted = {p.task_id:p for p in plans}
                            if guard is None:
                                ref = archive[stations, str(isl), profile, label]
                                actual = (len(accepted), sum(tasks[i] for i in accepted),
                                          sum(tasks[i] >= 10 for i in accepted))
                                assert actual == tuple(int(float(ref[k])) for k in
                                    ("completed", "priority_reward", "urgent_completed")), (label, actual, ref)
                            paired[policy, isl] = accepted
                    for policy in POLICIES:
                        key = dict(rule="whole" if guard is None else "payload", guard_s=guard,
                                   stations=stations, urgent_fraction=profile, policy=policy)
                        off, on = paired[policy, False], paired[policy, True]
                        gains, losses = on.keys()-off.keys(), off.keys()-on.keys()
                        summary.append(dict(**key, off=len(off), on=len(on), gains=len(gains),
                            losses=len(losses), net=len(on)-len(off),
                            gained_via_relay=sum(bool(on[i].relays) for i in gains),
                            total_relayed=sum(bool(p.relays) for p in on.values()),
                            priority_off=sum(tasks[i] for i in off), priority_on=sum(tasks[i] for i in on),
                            urgent_off=sum(tasks[i]>=10 for i in off), urgent_on=sum(tasks[i]>=10 for i in on)))
                        for i in sorted(tasks):
                            state = "gained" if i in gains else "lost" if i in losses else "kept" if i in on else "neither"
                            details.append(dict(**key, request=i, priority=tasks[i], outcome=state,
                                on_relay=int(bool(i in on and on[i].relays)), route_off=route(off.get(i)),
                                route_on=route(on.get(i))))
    args.out.mkdir(parents=True, exist_ok=True)
    write_csv(args.out / "paired_summary.csv", summary)
    write_csv(args.out / "request_transitions.csv", details)
    print(f"{len(summary)} pairs, {len(details)} request comparisons; archived controls matched.")


if __name__ == "__main__":
    main()
