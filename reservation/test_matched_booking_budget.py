"""Checks for the common cap, workload split and matched replay."""
import unittest

from run_matched_booking_budget import (
    LEVELS, PRIMARY, booked_seconds, capped_schedule, design, fixed_grid,
    load_workload, reserve, run_workload, select_fixed,
)


class MatchedBudgetTests(unittest.TestCase):
    def test_development_test_and_existing_workloads_are_disjoint(self):
        development = {spec[0] for spec in design(500, 4)}
        test = {spec[0] for spec in design(600, 6)}
        self.assertEqual((len(development), len(test)), (16, 24))
        self.assertFalse(development & test)
        self.assertTrue(all(i > 435 for i in development | test))

    def test_identical_allowances_give_identical_draw_results(self):
        allowance = reserve('q95', LEVELS[PRIMARY])
        self.assertIn(allowance, fixed_grid())
        rows = run_workload(('test', (633, 80, 'sparse'), 250,
                             {PRIMARY: [('q95', allowance), ('fixed_equivalent', allowance)]},
                             (PRIMARY,)))
        for key in ('delivered', 'on_time_fraction', 'reserved_seconds', 'unused_gb'):
            self.assertEqual(rows[0][key], rows[1][key])
        self.assertGreater(rows[0]['reserved_seconds'], 0)
        self.assertLessEqual(rows[0]['reserved_seconds'], 250)

    def test_zero_cap_allows_no_booking(self):
        nominal = load_workload((500, 40, 'regular'))
        allowance = reserve('q95', LEVELS[PRIMARY])
        self.assertGreater(sum(map(booked_seconds, capped_schedule(nominal, allowance))), 0)
        self.assertEqual(capped_schedule(nominal, allowance, 0), [])

    def test_only_higher_delivery_or_less_time_wins_tuning(self):
        terms = dict(rate_loss=.1, end_loss=.03, setup_seconds=2)
        rows = [dict(method=name, on_time_fraction=coverage, reserved_seconds=seconds, **terms)
                for name, coverage, seconds in [('a', .8, 100), ('b', .7, 50), ('c', .8, 95)]]
        selected, _ = select_fixed(rows, ['a', 'b', 'c'])
        self.assertEqual(selected['method'], 'c')


if __name__ == '__main__':
    unittest.main()
