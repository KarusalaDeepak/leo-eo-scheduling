from pathlib import Path
import sys
from types import SimpleNamespace
import unittest


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
import run_cumulative_battery_audit as audit


class BatteryReplayTests(unittest.TestCase):
    def test_recharge_clips_at_capacity_and_reports_interim_deficit(self):
        rows = [
            audit.Activity("sat", 100, 110, 4., "image"),
            audit.Activity("sat", 110, 120, 4., "downlink"),
        ]
        trace = audit.battery_replay(rows, 5., 360., 150)
        self.assertEqual(trace, [
            (0, "initial", 5.), (100, "image_start", 5.), (110, "image_end", 2.),
            (110, "downlink_start", 2.), (120, "downlink_end", -1.),
            (150, "horizon_end", 2.),
        ])
        self.assertAlmostEqual(audit.event_min_soc(list(reversed(rows)), 5., 360.), -1.)
        self.assertAlmostEqual(audit.event_min_soc(rows, 5., 0.), -3.)

    def test_charge_rate_higher_than_load_does_not_overfill(self):
        row = audit.Activity("sat", 0, 10, 0.5, "image")
        self.assertEqual(audit.event_min_soc([row], 2., 360.), 2.)
        self.assertTrue(all(soc == 2. for _, _, soc in audit.battery_replay([row], 2., 360., 30)))

    def test_audit_rejects_overlapping_or_out_of_horizon_activities(self):
        row = audit.Activity("sat", 4, 10, 1., "image")
        for rows, horizon in (([row, row], 20), ([row], 9)):
            with self.subTest(rows=rows, horizon=horizon), self.assertRaises(ValueError):
                audit.battery_replay(rows, 2., 0., horizon)

    def test_split_delivery_and_both_relay_endpoints_are_charged(self):
        plan = SimpleNamespace(
            task_id="request", observations=[("atom", "a", 0, 8, 1.)],
            relays=[("a", "b", 8, 9, 8., 1.)],
            deliveries=[("b", "g", 9, 20, 8., 0.4), ("b", "g", 20, 31, 8., 0.6)],
        )
        model = audit.Energy(0.25, 25., 10.)
        groups = audit.by_satellite(audit.plan_activities(plan, model, 10))
        self.assertEqual(groups["a"], [
            audit.Activity("a", 0, 8, 2., "image"),
            audit.Activity("a", 8, 9, 10., "relay_tx"),
        ])
        self.assertIn(audit.Activity("b", 8, 9, 10., "relay_rx"), groups["b"])
        self.assertIn(audit.Activity("b", 19, 20, 10., "downlink"), groups["b"])
        self.assertIn(audit.Activity("b", 30, 31, 15., "downlink"), groups["b"])
        self.assertTrue(audit.passes_planwise(groups, 35.))
        self.assertFalse(audit.passes_planwise(groups, 34.))


class FixedPoolBatteryTests(unittest.TestCase):
    def setUp(self):
        physics = dict(s2g_capacity_factor=1., isl_capacity_factor=1., slew_seconds=0.,
                       capture_energy_wh_per_second=0.25, tx_energy_wh_per_gb=25.,
                       relay_energy_wh_per_gb=10., default_initial_soc_wh=2.)
        tasks = [
            dict(id="late", arrival=20, deadline=30, priority=2,
                 atoms=[dict(id="late_atom", volume=0.01, duration=4)]),
            dict(id="early", arrival=0, deadline=15, priority=1,
                 atoms=[dict(id="early_atom", volume=0.01, duration=4)]),
        ]
        self.instance = dict(
            tasks=tasks, obs={"late_atom": [("s", 20, 24)], "early_atom": [("s", 0, 4)]},
            downlinks={"s": [("g", 5, 7, 8.), ("g", 25, 27, 8.)]}, isl={},
            downlink_guard_seconds=0, storage={"s": 1.},
            raw=dict(physics=physics, satellites=[dict(id="s")]),
        )
        self.tasks = audit.racs.ordered_tasks(self.instance)
        self.pool, self.anchor_completed = audit.freeze_pool(
            self.instance, self.tasks, audit.Energy.from_physics(physics)
        )

    def schedule(self, charge_w, cumulative, allowance=2.):
        plans, decisions = audit.schedule(
            self.instance, self.tasks, self.pool, allowance, charge_w, cumulative
        )
        return [p.task_id for p in plans], decisions

    def test_earlier_insertion_rechecks_previously_accepted_later_work(self):
        baseline, b = self.schedule(0., False)
        cumulative, c = self.schedule(0., True)
        self.assertEqual(self.anchor_completed, 2)
        self.assertEqual(baseline, ["late", "early"])
        self.assertEqual(cumulative, ["late"])
        self.assertEqual([d["pool_candidates"] for d in b], [d["pool_candidates"] for d in c])
        self.assertEqual(b[1]["selected_pool_index"], 0)
        self.assertIsNone(c[1]["selected_pool_index"])
        self.assertEqual(c[1]["planwise_candidates"], 1)
        self.assertEqual(c[1]["eligible_candidates"], 0)

    def test_time_based_recharge_can_restore_completion_without_pool_changes(self):
        baseline, _ = self.schedule(0., False)
        self.assertEqual(self.schedule(360., False)[0], baseline)
        self.assertEqual(self.schedule(360., True)[0], baseline)
        self.assertEqual(self.schedule(0., True, allowance=2.5)[0], baseline)
        self.assertEqual(self.schedule(360., True, allowance=1.)[0], [])

    def test_planwise_threshold_matches_the_existing_physics_screen(self):
        plan, groups = self.pool["early"][0]
        for allowance in (1., 1.25, 2.):
            view = dict(self.instance, raw=dict(self.instance["raw"],
                        satellites=[dict(id="s", physics=dict(initial_soc_wh=allowance))]))
            self.assertEqual(audit.passes_planwise(groups, allowance),
                             audit.batch.physics_feasible(view, plan))


if __name__ == "__main__":
    unittest.main()
