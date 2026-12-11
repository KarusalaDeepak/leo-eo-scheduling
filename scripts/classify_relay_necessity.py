"""Classify isolated one-tile direct and one-hop delivery opportunities.

This is a route-existence audit, not an optimizer or a test of concurrent
schedulability. It intentionally excludes split downlinks and does not charge
other requests' reservations, storage, energy, or spacecraft attitude.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path

import matched_scheduler as scheduler


def transfer_seconds(volume_gb: float, rate_gbps: float) -> int:
    if rate_gbps <= 0:
        raise ValueError("Usable link rate must be positive")
    return max(1, math.ceil(8 * volume_gb / rate_gbps - 1e-12))


def ground_witness(instance: dict, sat: str, ready: int, deadline: int,
                   volume_gb: float, whole_pass: bool) -> dict | None:
    """Return the earliest feasible single-window downlink for one request."""
    setup = int(instance.get("downlink_guard_seconds") or 0)
    if not whole_pass:
        setup += int(instance.get("slot_offset", 0))
    factor = scheduler.link_factor(instance, "s2g")
    witnesses = []
    for station, begin, end, nominal_rate in instance["downlinks"].get(sat, []):
        duration = transfer_seconds(volume_gb, nominal_rate * factor)
        if whole_pass:
            charged_setup = setup if instance.get("whole_pass_with_setup") else 0
            if ready > begin or end > deadline or end - begin < charged_setup + duration:
                continue
            finish = begin + charged_setup + duration
            reserved_end = end
            start = begin
        else:
            start = max(begin, ready)
            finish = start + setup + duration
            reserved_end = finish
            if finish > min(end, deadline):
                continue
        witnesses.append(dict(satellite=sat, ground_station=station,
                              start=start, finish=finish, reserved_end=reserved_end,
                              window_start=begin, window_end=end))
    return min(witnesses, key=lambda w: (w["finish"], w["satellite"],
                                      w["ground_station"], w["start"])) if witnesses else None


def classify_request(instance: dict, task: dict, *, whole_pass: bool) -> dict:
    """Find direct and one-hop witnesses without other requests' bookings."""
    if len(task["atoms"]) != 1:
        raise ValueError("Isolated route labels require exactly one tile per request")
    atom = task["atoms"][0]
    captures = []
    direct = []
    relay = []
    for sat, begin, end in instance["obs"].get(atom["id"], []):
        finish = max(begin, task["arrival"]) + atom["duration"]
        if finish > min(end, task["deadline"]):
            continue
        capture = dict(satellite=sat, start=finish - atom["duration"], finish=finish,
                       window_start=begin, window_end=end)
        captures.append(capture)
        ground = ground_witness(instance, sat, finish, task["deadline"],
                                atom["volume"], whole_pass)
        if ground is not None:
            direct.append(dict(capture=capture, downlink=ground,
                               completion=ground["finish"]))
        for other, link_begin, link_end, rate in instance["isl"].get(sat, []):
            if other == sat:
                continue
            duration = transfer_seconds(atom["volume"],
                                        rate * scheduler.link_factor(instance, "isl"))
            hop_start = max(finish, link_begin)
            hop_end = hop_start + duration
            if hop_end > min(link_end, task["deadline"]):
                continue
            relay_ground = ground_witness(instance, other, hop_end, task["deadline"],
                                          atom["volume"], whole_pass)
            if relay_ground is not None:
                relay.append(dict(capture=capture,
                                  hop=dict(source=sat, relay=other, start=hop_start,
                                           finish=hop_end, window_start=link_begin,
                                           window_end=link_end),
                                  downlink=relay_ground,
                                  completion=relay_ground["finish"]))
    best = lambda routes: min(routes, key=lambda r: (r["completion"],
                         r["capture"]["satellite"],
                         r["downlink"]["ground_station"])) if routes else None
    label = "DIRECT" if direct else "RELAY_ONLY" if relay else "NO_ROUTE"
    return dict(request=task["id"], capture_feasible=bool(captures), label=label,
                direct_witness=best(direct), relay_witness=best(relay))


def classify_requests(instance: dict, *, whole_pass: bool) -> list[dict]:
    return [classify_request(instance, task, whole_pass=whole_pass)
            for task in instance["tasks"]]


def classify_selected_relays(instance: dict, plans: list, *, whole_pass: bool,
                             plan_filter=None) -> list[dict]:
    """Conservatively distinguish physical need from a generated-plan choice.

    A route constructible only by the single-satellite generator is not a
    ranking preference within the six-template pool. Keep that case separate
    from both same-pool preference and unresolved contention/search limits.
    """
    labels = {row["request"]: row for row in classify_requests(instance,
                                                                whole_pass=whole_pass)}
    by_id = {plan.task_id: plan for plan in plans}
    ledger = scheduler.Ledger()
    rows = []
    for task in scheduler.ordered_tasks(instance):
        plan = by_id.get(task["id"])
        if plan is None:
            continue
        if plan.relays:
            label = labels[task["id"]]
            if label["label"] == "RELAY_ONLY":
                reason = "necessary_in_isolation"
            elif label["label"] == "DIRECT":
                same_pool = scheduler.candidate_plans(instance, task, ledger,
                                                       single=False)
                if plan_filter is not None:
                    same_pool = [candidate for candidate in same_pool
                                 if plan_filter(instance, candidate)]
                if any(not candidate.relays for candidate in same_pool):
                    reason = "preference_with_same_pool_direct"
                else:
                    single_sat = scheduler.candidate_plans(instance, task, ledger,
                                                            single=True)
                    if plan_filter is not None:
                        single_sat = [candidate for candidate in single_sat
                                      if plan_filter(instance, candidate)]
                    reason = ("direct_only_under_single_sat_generator"
                              if any(not candidate.relays for candidate in single_sat)
                              else "contention_or_generator_limit")
            else:
                reason = "outside_audit_scope"
            rows.append(dict(request=task["id"], isolated_label=label["label"],
                             relay_use_reason=reason, priority=task["priority"]))
        scheduler.commit(plan, ledger)
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("instance", type=Path, help="Scheduler-schema JSON instance")
    parser.add_argument("--mode", choices=("whole", "shared"), required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    instance = scheduler.load_instance(args.instance)
    if args.mode == "shared" and instance.get("downlink_guard_seconds") is None:
        instance["downlink_guard_seconds"] = 10
    rows = classify_requests(instance, whole_pass=args.mode == "whole")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        for row in rows:
            writer.writerow({key: json.dumps(value, sort_keys=True) if isinstance(value, dict)
                             else value for key, value in row.items()})
    counts = {label: sum(row["label"] == label for row in rows)
              for label in ("DIRECT", "RELAY_ONLY", "NO_ROUTE")}
    print(json.dumps(counts, sort_keys=True))


if __name__ == "__main__":
    main()
