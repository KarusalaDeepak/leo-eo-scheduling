"""Regression tests for parameter provenance and development-only selection."""
import sys
from pathlib import Path
import tempfile
import unittest

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import parameter_registry as registry
import run_parameter_robustness as robustness


class ParameterRobustness(unittest.TestCase):
    def test_equal_search_budgets_are_reproducible(self):
        score_a = robustness.score_configurations()
        score_b = robustness.score_configurations()
        learned_a = robustness.learned_configurations()
        learned_b = robustness.learned_configurations()
        self.assertEqual(score_a, score_b)
        self.assertEqual(learned_a, learned_b)
        self.assertEqual(len(score_a), registry.MODEL_SEARCH_BUDGET)
        self.assertEqual(len(learned_a), registry.MODEL_SEARCH_BUDGET)
        for config in score_a:
            self.assertAlmostEqual(sum(config.weights.values()), 1.0)
            config.margin.validate()

    def test_heldout_outcomes_cannot_change_selection(self):
        rows = []
        for candidate in range(3):
            for satellites in (5, 10, 20):
                for stress in ("base", "combined"):
                    rows.append(dict(candidate=candidate, satellites=satellites,
                                     instance=f"S{satellites}", stress=stress,
                                     reward=float(candidate == 1)))
        frame = pd.DataFrame(rows)
        selected = robustness.select_development_only(frame, 20)
        frame.loc[frame.satellites == 20, "reward"] = [1e9, -1e9] * 3
        self.assertEqual(robustness.select_development_only(frame, 20), selected)
        self.assertEqual(selected, 1)

    def test_incomplete_development_grid_is_rejected(self):
        rows = [dict(candidate=candidate, satellites=satellites,
                     instance=f"S{satellites}", stress=stress, reward=0.5)
                for candidate in range(2)
                for satellites in (5, 10, 20)
                for stress in ("base", "combined")]
        frame = pd.DataFrame(rows).drop(index=0)
        with self.assertRaisesRegex(ValueError, "every candidate"):
            robustness.select_development_only(frame, 20)

    def test_factorial_grid_has_all_64_unique_profiles(self):
        profiles = list(robustness.factorial_profiles())
        self.assertEqual(len(profiles), 64)
        self.assertEqual(len({label for label, _ in profiles}), 64)
        for _, profile in profiles:
            profile.validate()

    def test_registry_labels_legacy_values_as_nonuniversal(self):
        rows = {row["parameter"]: row for row in registry.registry_rows()}
        self.assertIn("not a primary", rows["legacy_score_weights"]["status"])
        self.assertIn(60, rows["deadline_floor"]["sensitivity"])
        self.assertEqual(rows["score_search_budget"]["value"],
                         rows["random_forest_search_budget"]["value"])

    def test_checkpoint_round_trip_and_cross_protocol_rejection(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "checkpoint.json"
            payload = {"candidate": 7, "rows": [{"reward": 0.5}]}
            robustness._write_checkpoint(path, "protocol-a", payload)
            self.assertEqual(
                robustness._read_checkpoint(path, "protocol-a"), payload
            )
            with self.assertRaisesRegex(ValueError, "different data/code/configuration"):
                robustness._read_checkpoint(path, "protocol-b")

    def test_paired_evidence_counts_instances_not_stress_rows(self):
        rows = []
        for stress in ("base", "combined"):
            for instance, first, second in (("A", 0.8, 0.7), ("B", 0.6, 0.6)):
                rows.extend([
                    dict(stress=stress, instance=instance, method="selected_racs",
                         completion=first, reward=first),
                    dict(stress=stress, instance=instance, method="selected_random_forest",
                         completion=second, reward=second),
                ])
        evidence = robustness._paired_bootstrap_rows(
            pd.DataFrame(rows), "selected_racs", "selected_random_forest"
        )
        self.assertTrue((evidence.independent_units == 2).all())
        self.assertTrue(((0 <= evidence.p_holm) & (evidence.p_holm <= 1)).all())


if __name__ == "__main__":
    unittest.main()
