"""Checks the fixed-state score-resource diagnostic's units and selection."""
from types import SimpleNamespace
import unittest

from scripts.run_score_resource_diagnostic import choice, features


def plan(seconds, capacity, completion=100):
    return SimpleNamespace(
        margin=.7, spread=1., congestion=.2, risk=.06, delay=.1,
        relays=[], deliveries=[('s', 'g', 0, seconds, 1., .01)],
        capacity=capacity, volume=.01, completion=completion,
        variant=f'plan_{seconds}')


class ResourceDiagnosticTests(unittest.TestCase):
    def test_link_seconds_and_unused_capacity_have_distinct_units(self):
        values = features(plan(20, .5))
        self.assertEqual(values['booked_link_seconds'], 20)
        self.assertAlmostEqual(values['unused_nominal_gb'], .49)

    def test_penalty_prefers_less_booking_when_other_terms_match(self):
        short, long = plan(10, .5), plan(20, .5)
        # Original score ties; its variant tie-break picks the long plan.
        self.assertIs(choice([short, long], False), long)
        self.assertIs(choice([short, long], True), short)


if __name__ == '__main__':
    unittest.main()
