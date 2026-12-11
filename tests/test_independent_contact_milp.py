from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from independent_contact_milp import (
    _storage_rows,
    enumerate_contact_options,
    limit_instance_requests,
    solve_independent_milp,
)


def _instance(tasks, obs, downlinks, isl=None):
    return {
        "name": "unit-test",
        "tasks": tasks,
        "obs": obs,
        "downlinks": downlinks,
        "isl": isl or {},
        "storage": {"A": 10.0, "B": 10.0},
        "raw": {"physics": {"s2g_capacity_factor": 1.0,
                             "isl_capacity_factor": 1.0}},
    }


def _task(task_id, priority, atom_id, duration, volume, deadline=40):
    return {"id": task_id, "priority": priority, "arrival": 0,
            "deadline": deadline,
            "atoms": [{"id": atom_id, "duration": duration, "volume": volume}]}


def test_independent_enumerator_includes_direct_and_one_hop_options():
    task = _task("R1", 4, "tile1", 2, 0.1)
    instance = _instance(
        [task],
        {"tile1": [("A", 0, 10)]},
        {"A": [("G1", 12, 20, 1.0)], "B": [("G2", 20, 28, 1.0)]},
        {"A": [("B", 14, 18, 1.0)], "B": [("A", 14, 18, 1.0)]},
    )

    routes = {option.route for option in enumerate_contact_options(instance, task)}

    assert routes == {"direct", "one_hop_relay"}


def test_milp_maximizes_priority_before_request_count():
    tasks = [
        _task("high", 100, "tile-high", 20, 0.1),
        _task("low1", 1, "tile-low1", 5, 0.1),
        _task("low2", 1, "tile-low2", 5, 0.1),
    ]
    instance = _instance(
        tasks,
        {"tile-high": [("A", 0, 20)],
         "tile-low1": [("A", 0, 5)],
         "tile-low2": [("A", 10, 15)]},
        {"A": [("G", 20, 25, 1.0),
               ("G", 25, 30, 1.0),
               ("G", 25, 35, 1.0)]},
    )

    summary, selected = solve_independent_milp(instance, time_limit=10)

    assert summary["optimal"] is True
    assert summary["completed_requests"] == 1
    assert summary["delivered_priority"] == 100
    assert {option.task_id for option in selected} == {"high"}
    assert summary["objective_hierarchy"] == (
        "maximize delivered priority, then completed requests, then minimize relay use"
    )
    assert summary["runtime_seconds"] == summary["end_to_end_runtime_seconds"]
    assert summary["end_to_end_runtime_seconds"] >= summary["solver_runtime_seconds"]
    assert summary["option_generation_seconds"] >= 0.0
    assert summary["model_construction_seconds"] >= 0.0


def test_storage_rows_skip_only_when_total_payload_fits_every_buffer():
    task = _task("R1", 4, "tile1", 2, 0.1, deadline=40)
    instance = _instance(
        [task],
        {"tile1": [("A", 0, 10)]},
        {"A": [("G1", 12, 20, 1.0)]},
    )
    options = enumerate_contact_options(instance, task)
    assert options
    assert _storage_rows(instance, options) == []

    instance["storage"]["A"] = 0.05
    assert _storage_rows(instance, options)


def test_request_limit_keeps_only_matching_observation_windows():
    tasks = [
        _task("R1", 2, "tile1", 2, 0.1),
        _task("R2", 1, "tile2", 2, 0.1),
    ]
    instance = _instance(
        tasks,
        {"tile1": [("A", 0, 10)], "tile2": [("B", 0, 10)]},
        {},
    )
    subset = limit_instance_requests(instance, 1)
    assert [task["id"] for task in subset["tasks"]] == ["R1"]
    assert set(subset["obs"]) == {"tile1"}
    assert len(instance["tasks"]) == 2
