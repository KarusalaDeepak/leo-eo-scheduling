import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import matched_scheduler as m
from run_independent_milp_comparison import solve_fixed_pool


def plan(task_id, capture_start, priority_unused=0):
    capture_end = capture_start + 1
    tx_end = capture_end + 1
    return m.Plan(
        task_id=task_id,
        observations=[(task_id + "_atom", "sat", capture_start, capture_end, .01)],
        deliveries=[("sat", "gs", capture_end, tx_end, 1.0, .01)],
        relays=[],
        reservations=[("sat:sat", capture_start, capture_end),
                     ("sat:sat", capture_end, tx_end),
                     ("gs:gs", capture_end, tx_end)],
        events=[("sat", capture_end, .01), ("sat", tx_end, -.01)],
        completion=tx_end,
        volume=.01,
        capacity=.125,
        margin=.5,
        congestion=.08,
        risk=.04,
        spread=1.0,
        delay=0.0,
        variant="test",
    )


class IndependentMilpTests(unittest.TestCase):
    def test_solver_selects_higher_priority_under_shared_satellite_conflict(self):
        instance = {
            "tasks": [
                {"id": "high", "priority": 8, "arrival": 0, "deadline": 10,
                 "atoms": [{"id": "high_atom", "duration": 1, "volume": .01}]},
                {"id": "low", "priority": 3, "arrival": 0, "deadline": 10,
                 "atoms": [{"id": "low_atom", "duration": 1, "volume": .01}]},
            ],
            "storage": {"sat": 1.0},
            "obs": {"high_atom": [("sat", 0, 10)], "low_atom": [("sat", 0, 10)]},
            "downlinks": {"sat": [("gs", 0, 10, 1.0)]},
            "isl": {},
            "downlink_guard_seconds": 0,
            "one_per_pass": False,
            "raw": {"physics": {"s2g_capacity_factor": 1.0,
                                 "isl_capacity_factor": 1.0}},
        }
        chosen, info = solve_fixed_pool(
            instance, [plan("high", 0), plan("low", 0)], time_limit=5.0)
        self.assertEqual([item.task_id for item in chosen], ["high"])
        self.assertTrue(info["success"])
        self.assertEqual(info["gap"], 0.0)

    def test_solver_selects_both_nonconflicting_plans(self):
        instance = {
            "tasks": [
                {"id": "a", "priority": 2, "arrival": 0, "deadline": 10,
                 "atoms": [{"id": "a_atom", "duration": 1, "volume": .01}]},
                {"id": "b", "priority": 2, "arrival": 0, "deadline": 10,
                 "atoms": [{"id": "b_atom", "duration": 1, "volume": .01}]},
            ],
            "storage": {"sat": 1.0},
            "obs": {"a_atom": [("sat", 0, 10)], "b_atom": [("sat", 0, 10)]},
            "downlinks": {"sat": [("gs", 0, 10, 1.0)]},
            "isl": {},
            "downlink_guard_seconds": 0,
            "one_per_pass": False,
            "raw": {"physics": {"s2g_capacity_factor": 1.0,
                                 "isl_capacity_factor": 1.0}},
        }
        chosen, info = solve_fixed_pool(
            instance, [plan("a", 0), plan("b", 2)], time_limit=5.0)
        self.assertEqual({item.task_id for item in chosen}, {"a", "b"})
        self.assertTrue(info["success"])


if __name__ == "__main__":
    unittest.main()
