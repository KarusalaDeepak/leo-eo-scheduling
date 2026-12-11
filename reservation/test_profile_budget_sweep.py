"""Regression checks for profile-matched reservation experiments."""
import unittest

import numpy as np

from run_profile_budget_sweep import candidate_reserves, choose
from run_correlated_stress_audit import scaled
from run_reliability_pilot import Trials
from run_uacg_experiment import LEVELS, contact_draws


class ProfileBudgetSweepTests(unittest.TestCase):
    def test_grid_contains_each_profile_quantile_and_prior_fixed(self):
        grid = candidate_reserves()
        self.assertEqual(len(grid), len(set(grid)))
        self.assertEqual(len(grid), 12)

    def test_profile_and_pooled_selection_use_only_supplied_rows(self):
        rows = []
        for level, a, b in (('low', .8, .7), ('moderate', .6, .9), ('high', .4, .95)):
            rows.extend((dict(cap_level=1.0, level=level, method=f'fixed_{i:02}',
                              on_time_fraction=value, reserved_seconds=100+i)
                         for i, value in enumerate((a, b))))
        picked = choose(rows, ('a', 'b'), 1.0)
        self.assertEqual(picked['low'], 0)
        self.assertEqual(picked['moderate'], 1)
        self.assertEqual(picked['high'], 1)
        self.assertEqual(picked['pooled'], 1)

    def test_independent_draws_are_backward_compatible(self):
        contact = ('s2g', 'sat-1', 'ground-1', 10, 30)
        trials = Trials(23, 50, None, 'independent')
        rate, close, setup = contact_draws(trials, contact, LEVELS['high'])
        key = ('s2g', ('sat-1', 'ground-1'), 10, 30)
        np.testing.assert_array_equal(rate, 1 + .20*(2*trials.draw(('rate', key))-1))
        np.testing.assert_array_equal(close, 30-20*.05*trials.draw(('end', key)))
        np.testing.assert_array_equal(setup, 4*(2*trials.draw(('setup', key))-1))

    def test_shared_endpoint_draws_differ_but_are_repeatable(self):
        contact = ('s2g', 'sat-1', 'ground-1', 10, 30)
        first = contact_draws(Trials(23, 50, None, 'shared-endpoint'),
                              contact, LEVELS['high'])
        replay = contact_draws(Trials(23, 50, None, 'shared-endpoint'),
                               contact, LEVELS['high'])
        independent = contact_draws(Trials(23, 50, None, 'independent'),
                                    contact, LEVELS['high'])
        for x, y in zip(first, replay):
            np.testing.assert_array_equal(x, y)
        self.assertTrue(np.any(first[0] != independent[0]))
        self.assertEqual(scaled(LEVELS['high'], 1.25).setup_seconds, 5.0)


if __name__ == '__main__':
    unittest.main()
