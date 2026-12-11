"""Checks for the sensitivity audit's bounded direct-route search."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import run_relay_assumption_sensitivity as sensitivity


def test_checked_direct_ids_includes_split_route_from_capacity_rule(monkeypatch):
    calls = []

    def fake_direct_delivery(instance, satellite, volume, ready, deadline,
                             ledger, mode, whole_pass):
        calls.append(mode)
        return object() if mode == "capacity" else None

    monkeypatch.setattr(sensitivity.scheduler, "direct_delivery",
                        fake_direct_delivery)
    instance = {
        "tasks": [{"id": "image-1", "arrival": 0, "deadline": 100,
                   "atoms": [{"id": "tile-1", "duration": 5, "volume": 3.0}]}],
        "obs": {"tile-1": [("sat-1", 10, 30)]},
    }
    direct = sensitivity.checked_direct_ids(instance, [])
    assert direct == {"image-1"}
    assert calls == ["early", "capacity"]
