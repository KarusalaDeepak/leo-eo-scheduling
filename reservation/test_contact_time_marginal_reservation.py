"""Regression checks for the contact-time-constrained reservation pilot."""
import unittest

from run_contact_time_marginal_reservation import (
    ctmr_schedule, heterogeneous_workload, paired_summary, reserve_menu, run_one,
    workload_specs,
)
from run_matched_booking_budget import booked_seconds
from run_reliability_pilot import m
from run_uacg_experiment import LEVELS


class ContactTimeReservationTests(unittest.TestCase):
    def test_reserve_menu_uses_declared_stress_and_increases_padding(self):
        menu = reserve_menu(LEVELS["high"])
        self.assertGreaterEqual(len(menu), 4)
        self.assertEqual(menu[0].rate_loss, 0)
        self.assertEqual(list(menu), sorted(menu, key=lambda h: h.rate_loss))
        self.assertGreater(menu[-1].end_loss, menu[0].end_loss)

    def test_development_and_test_indices_do_not_overlap(self):
        development = {s[0] for s in workload_specs(8000, 15)}
        test = {s[0] for s in workload_specs(7000, 15)}
        self.assertEqual((len(development), len(test)), (60, 60))
        self.assertFalse(development & test)

    def test_zero_contact_time_limit_accepts_nothing(self):
        nominal = heterogeneous_workload((7000, 40, "regular"))
        plans, info = ctmr_schedule(nominal, LEVELS["high"], 0,
                                    (7000, 1., "high"), draws=4, prices=(0,))
        self.assertEqual(plans, [])
        self.assertEqual(info["booked_seconds"], 0)

    def test_schedule_obeys_limit_and_is_repeatable(self):
        nominal = heterogeneous_workload((7000, 40, "regular"))
        a, ai = ctmr_schedule(nominal, LEVELS["high"], 250,
                              (7000, 1., "high"), draws=8, prices=(0, .02))
        b, bi = ctmr_schedule(nominal, LEVELS["high"], 250,
                              (7000, 1., "high"), draws=8, prices=(0, .02))
        self.assertEqual([p.task_id for p in a], [p.task_id for p in b])
        self.assertEqual(ai["booked_seconds"], bi["booked_seconds"])
        self.assertLessEqual(sum(booked_seconds(p) for p in a), 250)
        m.validate_schedule(nominal, a)

    def test_summary_only_reports_evaluated_stress(self):
        rows = [dict(case=1, density=40, contact_mix="regular",
                     cap_multiplier=1., stress="high", method=method,
                     priority_fraction=score, on_time_fraction=score,
                     reserved_seconds=10., unused_gb=1.)
                for method, score in (("ctmr", .8), ("matched_tuned_fixed", .7))]
        summary = paired_summary(rows, bootstraps=10)
        self.assertEqual(len(summary), 4)
        self.assertTrue(all(row["stress"] == "high" for row in summary))
        self.assertAlmostEqual(summary[0]["difference"], .1)

    def test_realized_time_match_never_books_more_than_fixed(self):
        fixed = reserve_menu(LEVELS["high"])[-2]
        rows = run_one((7000, 40, "regular"), 1., "high",
                       {"40_regular": 250}, fixed,
                       planning_draws=4, evaluation_draws=8,
                       match_realized_time=True)
        baseline, proposed = rows
        self.assertEqual(baseline["method"], "matched_tuned_fixed")
        self.assertEqual(proposed["method"], "ctmr")
        self.assertLessEqual(proposed["reserved_seconds"], baseline["reserved_seconds"])


if __name__ == "__main__":
    unittest.main()
