from copy import deepcopy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"scripts"))
import matched_scheduler as m
import run_capture_first_routing_comparison as routing
import run_cgs_adaptation_comparison as cgs


def fixture():
    task = dict(id="t", arrival=0, deadline=100, priority=5,
                atoms=[dict(id="a", duration=2, volume=1.)])
    instance = dict(
        tasks=[task], obs={"a": [("A", 0, 2), ("B", 10, 12)]},
        downlinks={"A": [], "B": [("G", 20, 50, 8.)]},
        isl={"A": [], "B": []}, storage={"A": 4., "B": 4.},
        downlink_guard_seconds=10, one_per_pass=False,
        raw={"satellites": [{"id": "A"}, {"id": "B"}],
             "physics": {"s2g_capacity_factor": 1., "isl_capacity_factor": 1.}})
    return instance, task


class ContactGraphSchedulingAdaptation(unittest.TestCase):
    def test_continues_after_unroutable_earliest_pickup(self):
        instance, task = fixture()
        candidates = cgs.candidate_pickups(instance, task, m.Ledger())
        self.assertEqual([p.observations[0][1] for p in candidates], ["A", "B"])
        plan = cgs.cgs_request(instance, task, m.Ledger())
        self.assertIsNotNone(plan)
        self.assertEqual(plan.observations[0][1], "B")
        self.assertEqual(plan.completion, 31)
        m.validate_schedule(instance, [plan])

    def test_does_not_commit_capture_without_complete_route(self):
        instance, _ = fixture()
        instance["downlinks"] = {"A": [], "B": []}
        states, stats = cgs.schedule(instance, "cgs_matched_order")
        self.assertEqual(states, [])
        self.assertEqual(stats["completed"], 0)
        self.assertEqual(stats["orphan_captures"], 0)
        self.assertEqual(stats["final_buffer_gb"], 0.)

    def test_cgs_order_modes_are_explicit_and_deterministic(self):
        instance, task = fixture()
        later = deepcopy(task)
        later.update(id="late", arrival=5, deadline=120)
        later["atoms"][0]["id"] = "late-atom"
        instance["tasks"].append(later)
        instance["obs"]["late-atom"] = [("B", 12, 14)]
        matched = cgs.request_order(instance, "matched")
        arrival = cgs.request_order(instance, "arrival")
        self.assertEqual(arrival[0]["id"], "t")
        self.assertEqual([t["id"] for t in matched],
                         [t["id"] for t in m.ordered_tasks(instance)])
        self.assertEqual(cgs.request_order(instance, "arrival"),
                         cgs.request_order(instance, "arrival"))

    def test_feasibility_is_validated_with_shared_resources(self):
        instance, _ = fixture()
        states, stats = cgs.schedule(instance, "cgs_matched_order")
        self.assertEqual(stats["completed"], 1)
        self.assertTrue(stats["validated"])
        self.assertEqual(stats["completed_validated"], 1)
        self.assertEqual(stats["capture_only_validated"], 0)
        self.assertEqual(states[0].observations[0][1], "B")

    def test_rescue_mode_keeps_original_racs_when_it_finds_a_plan(self):
        instance, _ = fixture()
        ordinary, ordinary_stats = cgs.schedule(instance, "racs")
        rescue, rescue_stats = cgs.schedule(instance, "racs_rescue")
        self.assertEqual(ordinary, rescue)
        self.assertEqual(ordinary_stats["delivered_priority"],
                         rescue_stats["delivered_priority"])
        self.assertEqual(rescue_stats["rescue_searches"], 0)

    def test_fewest_relays_rescue_uses_same_fallback_trigger(self):
        instance, _ = fixture()
        with patch.object(m, "candidate_plans", return_value=[]):
            states, stats = cgs.schedule(instance, "fewest_relays_rescue")
        self.assertEqual(stats["completed"], 1)
        self.assertEqual(stats["rescued_requests"], 1)
        self.assertTrue(stats["validated"])

    def test_rescue_mode_recovers_when_six_template_generator_returns_none(self):
        instance, _ = fixture()
        with patch.object(m, "candidate_plans", return_value=[]):
            states, stats = cgs.schedule(instance, "racs_rescue")
        self.assertEqual(stats["completed"], 1)
        self.assertEqual(stats["rescued_requests"], 1)
        self.assertEqual(states[0].observations[0][1], "B")

    def test_event_boundary_route_matches_exhaustive_integer_start_scan(self):
        instance, task = fixture()
        instance["downlinks"] = {"A": [], "B": [("G", 20, 50, 8.)]}
        instance["isl"] = {"A": [("B", 2, 10, 8.)], "B": []}
        instance["storage"]["B"] = 1.
        pickup = routing.empty_plan(task, ("a", "A", 0, 2, 1.))
        ledger = m.Ledger()
        m.commit(pickup, ledger)
        ledger.storage["B"] = [(0, 1.), (6, -1.)]
        optimized = routing.route(instance, task, pickup, ledger)
        with patch.object(routing, "earliest_event_boundary_starts",
                          side_effect=lambda ledger, source, relay, begin, end, duration:
                          range(begin, end-duration+1)):
            exhaustive = routing.route(instance, task, pickup, ledger)
        self.assertEqual(optimized, exhaustive)
        self.assertEqual(optimized.relays[0][2:4], (5, 6))


if __name__ == "__main__":
    unittest.main()
