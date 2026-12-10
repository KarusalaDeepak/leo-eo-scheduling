import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from audit_direct_route_flexibility import count_direct_opportunities


def test_counts_distinct_capture_and_downlink_pairs():
    instance = {
        "downlink_guard_seconds": 10,
        "obs": {"tile": [("satA", 0, 100), ("satB", 0, 100)]},
        "downlinks": {
            "satA": [("gs1", 20, 60, 1.0), ("gs1", 60, 100, 1.0)],
            "satB": [("gs2", 20, 100, 1.0)],
        },
        "tasks": [{"id": "req", "arrival": 0, "deadline": 100,
                   "atoms": [{"id": "tile", "duration": 5, "volume": 0.01}]}],
    }
    rows = count_direct_opportunities(instance, whole_pass=False)
    assert rows == [{
        "request": "req", "imageable": 1, "direct_feasible": 1,
        "direct_capture_downlink_pairs": 3,
        "distinct_observing_satellites": 2,
        "distinct_direct_downlink_windows": 3,
    }]


def test_whole_pass_requires_capture_before_contact():
    instance = {
        "downlink_guard_seconds": 0,
        "obs": {"tile": [("satA", 0, 100)]},
        "downlinks": {"satA": [("gs1", 20, 60, 1.0)]},
        "tasks": [{"id": "req", "arrival": 0, "deadline": 100,
                   "atoms": [{"id": "tile", "duration": 25, "volume": 0.01}]}],
    }
    assert count_direct_opportunities(instance, whole_pass=True)[0][
        "direct_capture_downlink_pairs"] == 0
