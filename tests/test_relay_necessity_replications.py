"""Regression checks for seeded relay-necessity workloads."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from run_relay_necessity_replications import resample_source


def test_seeded_resampling_is_reproducible_and_does_not_mutate_input():
    raw = {
        "scenario_id": "original",
        "missions": [{"id": str(i)} for i in range(120)],
        "satellites": [{"id": "sat1", "orbital_params": {
            "mean_anomaly_deg": 15.0,
            "right_ascension_of_ascending_node_deg": 25.0}}],
    }
    first = resample_source(raw, 26001)
    same = resample_source(raw, 26001)
    other = resample_source(raw, 26002)
    assert first == same
    assert first != other
    assert len(first["missions"]) == 100
    assert len({task["id"] for task in first["missions"]}) == 100
    assert raw["missions"][0]["id"] == "0"
    assert raw["satellites"][0]["orbital_params"]["mean_anomaly_deg"] == 15.0
