import unittest

import matched_scheduler as scheduler


class WholePassSetupTest(unittest.TestCase):
    def test_setup_is_charged_and_entire_pass_is_reserved(self):
        instance = {
            "downlinks": {"SAT-A": [("GS-1", 0, 30, 0.4)]},
            "downlink_guard_seconds": 10,
            "whole_pass_with_setup": True,
            "raw": {"physics": {"s2g_capacity_factor": 1.0}},
        }
        ledger = scheduler.Ledger()
        result = scheduler.direct_delivery(
            instance, "SAT-A", 0.01, 0, 30, ledger, "time", single=False
        )
        self.assertIsNotNone(result)
        _, deliveries, reservations, events = result
        self.assertEqual(deliveries[0][2:4], (0, 11))
        self.assertIn(("sat:SAT-A", 0, 30), reservations)
        self.assertIn(("gs:GS-1", 0, 30), reservations)
        self.assertEqual(events, [("SAT-A", 11, -0.01)])

        committed = scheduler.Ledger()
        scheduler.commit(
            scheduler.Plan(
                task_id="first", observations=[], deliveries=[], relays=[],
                reservations=reservations, events=events, completion=11,
                volume=0.01, capacity=0.0, margin=0.0, congestion=0.0,
                risk=0.0, spread=0.0, delay=0.0, variant="test"
            ), committed
        )
        blocked = scheduler.direct_delivery(
            instance, "SAT-A", 0.01, 0, 30, committed, "time", single=False
        )
        self.assertIsNone(blocked)


if __name__ == "__main__":
    unittest.main()
