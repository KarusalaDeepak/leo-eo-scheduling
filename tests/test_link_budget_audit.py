from datetime import datetime, timedelta, timezone
from pathlib import Path
import random
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import run_link_budget_audit as audit


class LinkBudgetTests(unittest.TestCase):
    def test_fspl_benchmark_and_range_scaling(self):
        self.assertAlmostEqual(float(audit.fspl_db(1000, 8.2e9)), 170.7241, places=4)
        self.assertAlmostEqual(float(audit.fspl_db(2000, 8.2e9) -
                                     audit.fspl_db(1000, 8.2e9)), 6.020600, places=5)
        self.assertAlmostEqual(float(audit.bit_rate_limit(audit.ISL, 500) /
                                     audit.bit_rate_limit(audit.ISL, 1000)), 4.0)

    def test_lower_elevation_reduces_ground_rate_and_tiers_never_round_up(self):
        low, high = audit.bit_rate_limit(audit.S2G, 1500, np.deg2rad([10, 90]))
        self.assertLess(low, high)
        limits = np.array([7_999, 8_001, 15_999, 16_001, 1e10, 1e10])
        np.testing.assert_array_equal(
            audit.mode_bps(audit.ISL, limits, np.array([True] * 5 + [False])),
            [0, 8000, 8000, 16_000, 2_000_000, 0],
        )

    def test_cells_and_control_keep_rate_and_outage_boundaries(self):
        times = np.array([0, 10, 20, 30, 40, 50, 56])
        rates = np.array([0, 2, 2, 0, 3, 3])
        clear = np.array([False, True, True, True, True, True])
        self.assertEqual(list(audit.segments(rates, times)), [(10, 30, 2), (40, 56, 3)])
        self.assertEqual(list(audit.constant_segments(clear, rates, times)),
                         [(10, 30), (30, 40), (40, 56)])

    def test_limb_checks_segment_not_just_endpoints(self):
        a = np.array([[7000., 0, 0], [7000, 0, 0], [7000, 0, 0]])
        b = np.array([[-7000., 0, 0], [7000, 300, 0], [7000, 0, 0]])
        np.testing.assert_array_equal(audit.limb_distance(a, b), [0, 7000, 7000])

    def test_continuous_bounds_enclose_dense_orbit_checks(self):
        start = datetime(2025, 11, 18, 12, tzinfo=timezone.utc)
        elements = dict(epoch="18 Nov 2025 12:00:00.000", semi_major_axis_km=7000.,
                        eccentricity=.01, inclination_deg=20., argument_of_perigee_deg=0.,
                        right_ascension_of_ascending_node_deg=0., mean_anomaly_deg=0.)
        grid = np.array([0, 10, 20, 25])
        orbit = audit.orbit_at(elements, start, grid)
        up = audit.local_up(audit.rotation(start, grid), 0, 300)
        _, _, upper_range, lower_el, _ = audit.ground_bounds(
            orbit, up, audit.RADIUS, np.diff(grid) / 2)
        for i, (begin, end) in enumerate(zip(grid[:-1], grid[1:])):
            t = np.linspace(begin, end, 101)
            dense = audit.orbit_at(elements, start, t)
            normal = audit.local_up(audit.rotation(start, t), 0, 300)
            _, distance, elevation = audit.look(dense, normal, audit.RADIUS)
            self.assertLessEqual(distance.max(), upper_range[i])
            self.assertGreaterEqual(elevation.min(), lower_el[i])


class DirectOpportunityTests(unittest.TestCase):
    def test_split_setup_and_deadline_exactly_match_the_payload(self):
        windows = [(0, 20, 2_000_000), (25, 45, 6_000_000)]
        self.assertTrue(audit.direct_fits(windows, 0, 45, audit.PAYLOAD_BITS, 10))
        self.assertFalse(audit.direct_fits(windows, 1, 45, audit.PAYLOAD_BITS, 10))
        self.assertFalse(audit.direct_fits(windows, 0, 44, audit.PAYLOAD_BITS, 10))
        self.assertFalse(audit.direct_fits(windows, 0, 45, audit.PAYLOAD_BITS + 1, 10))

    def test_overlapping_windows_cannot_double_book_one_radio(self):
        windows = [(0, 15, 10), (0, 15, 10)]
        self.assertFalse(audit.direct_fits(windows, 0, 15, 60, 10))
        self.assertTrue(audit.direct_fits(windows, 0, 15, 50, 10))

    def test_integer_oracle_matches_exhaustive_bookings(self):
        rng = random.Random(42)
        for _ in range(300):
            windows = [(b, rng.randrange(b + 1, 16), rng.randrange(1, 9))
                       for b in (rng.randrange(13) for _ in range(rng.randrange(1, 6)))]
            ready, deadline, guard = rng.randrange(5), rng.randrange(8, 16), rng.randrange(4)
            best = [0] * (deadline + 1)
            for t in range(ready + 1, deadline + 1):
                best[t] = max([best[t - 1]] +
                              [best[s] + (t - s - guard) * rate
                               for b, e, rate in windows if t <= e
                               for s in range(max(ready, b), t - guard)])
            with self.subTest(windows=windows, ready=ready, deadline=deadline, guard=guard):
                self.assertFalse(audit.direct_fits(windows, ready, deadline, best[-1] + 1, guard))
                if best[-1]:
                    self.assertTrue(audit.direct_fits(windows, ready, deadline, best[-1], guard))

    def test_matched_scheduler_distinguishes_relay_use_from_necessity(self):
        start = datetime(2025, 1, 1, tzinfo=timezone.utc)
        def iso(s):
            return (start + timedelta(seconds=s)).isoformat()

        def interval(b, e):
            return dict(start=iso(b), end=iso(e))

        tasks, obs = [], []
        for tid, priority, begin in (("first", 3, 0), ("optional", 2, 4), ("necessary", 1, 23)):
            tasks.append(dict(id=tid, priority=priority, arrival_time=iso(0), deadline=iso(100),
                              atomic_tasks=[dict(id=tid, duration=3, vol_gb=.01)]))
            obs.append(dict(sat_id="A", atomic_task_id=tid, **interval(begin, begin + 3)))
        instance = dict(instance_name="synthetic", tasks=tasks,
                        config=dict(start_utc=iso(0), downlink_guard_seconds=10),
                        physics=dict(s2g_capacity_factor=.8, isl_capacity_factor=.85),
                        satellites=[dict(id=s, storage_gb=1) for s in ("A", "B")],
                        windows=dict(obs=obs,
                                     s2g=[dict(sat_id=s, gs_id="one", bandwidth_gbps=.05, **interval(b, e))
                                          for s, b, e in (("A", 10, 22), ("B", 60, 100))],
                                     isl=[dict(s1="A", s2="B", capacity_gbps=.01, **interval(b, e))
                                          for b, e in ((27, 38), (40, 55))]))
        with TemporaryDirectory() as temp, patch.object(audit, "validate_execution"):
            path = Path(temp) / "input.json"
            audit.write_json(path, instance)
            row, requests, schedules = audit.compare(path, ())
            loaded = audit.load_instance(path)
            self.assertEqual(audit.isl_opportunity(loaded, "A", "B", 26, 100, audit.PAYLOAD_BITS),
                             (37, 127_500_000))
            self.assertTrue(audit.pair_fits(loaded, "A", "B", 26, 100, audit.PAYLOAD_BITS))
            self.assertFalse(audit.pair_fits(loaded, "A", "B", 46, 100, audit.PAYLOAD_BITS))
        self.assertEqual((row["completed_off"], row["completed_on"]), (1, 3))
        self.assertEqual((row["relayed_on"], row["relay_necessary_on"]), (2, 1))
        by_id = {r["request"]: r for r in requests}
        self.assertTrue(by_id["optional"]["direct_possible"])
        self.assertFalse(by_id["optional"]["relay_necessary"])
        self.assertTrue(by_id["necessary"]["relay_necessary"])
        self.assertEqual(len(schedules["on"]["plans"]), 3)


if __name__ == "__main__":
    unittest.main()
