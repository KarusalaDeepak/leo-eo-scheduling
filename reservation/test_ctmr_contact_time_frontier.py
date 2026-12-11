"""Small algebra and protocol checks for the CTMR contact-time frontier."""
import unittest

from run_ctmr_contact_time_frontier import (
    fixed_settings, optimistic_fixed_at_time, paired_summary,
)
from run_uacg_experiment import LEVELS


class FrontierTests(unittest.TestCase):
    def test_100_way_grid_is_present(self):
        self.assertGreaterEqual(len(fixed_settings(LEVELS["high"])), 100)

    def test_interpolation_matches_expected_time(self):
        rows = [dict(setting="a", reserved_seconds=10., priority_fraction=.5,
                     on_time_fraction=.4),
                dict(setting="b", reserved_seconds=20., priority_fraction=.7,
                     on_time_fraction=.6)]
        answer = optimistic_fixed_at_time(rows, 15.)
        self.assertAlmostEqual(answer["priority_fraction"], .6)
        self.assertAlmostEqual(answer["on_time_fraction"], .5)

    def test_no_extrapolation(self):
        rows = [dict(setting="a", reserved_seconds=10., priority_fraction=.5,
                     on_time_fraction=.4)]
        answer = optimistic_fixed_at_time(rows, 20.)
        self.assertAlmostEqual(answer["priority_fraction"], .5)

    def test_less_time_with_more_priority_is_not_penalized(self):
        rows = [dict(setting="efficient", reserved_seconds=10.,
                     priority_fraction=.8, on_time_fraction=.7),
                dict(setting="larger", reserved_seconds=20.,
                     priority_fraction=.6, on_time_fraction=.6)]
        answer = optimistic_fixed_at_time(rows, 15.)
        self.assertEqual(answer["left_setting"], "efficient")
        self.assertAlmostEqual(answer["priority_fraction"], .8)

    def test_paired_summary_uses_workloads(self):
        rows = [dict(case=i, density=40, contact_mix="regular", cap_multiplier=1.,
                     ctmr_priority_fraction=.7, frontier_priority_fraction=.6,
                     ctmr_on_time_fraction=.5, frontier_on_time_fraction=.6)
                for i in range(3)]
        result = paired_summary(rows, bootstraps=20)
        self.assertAlmostEqual(result[0]["difference"], -.1 if result[0]["metric"] ==
                               "on_time_fraction" else .1)


if __name__ == "__main__":
    unittest.main()
