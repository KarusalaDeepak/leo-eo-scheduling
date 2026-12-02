import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
SCRIPT = SCRIPTS / "run_camera_ready_diagnostics.py"
SPEC = importlib.util.spec_from_file_location("camera_ready_diagnostics", SCRIPT)
d = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(d)


class DummyPlan:
    def __init__(self, observations, deliveries, relays):
        self.observations = observations
        self.deliveries = deliveries
        self.relays = relays


class CameraReadyDiagnosticsTests(unittest.TestCase):
    def test_macro_and_pooled_completion_have_different_denominators(self):
        rows = [{"tasks": 2, "completed": 0}, {"tasks": 8, "completed": 8}]
        result = d.completion_aggregation(rows, "completed")
        self.assertEqual(result["scenario_count"], 2)
        self.assertEqual(result["total_requests"], 10)
        self.assertEqual(result["completed_requests"], 8)
        self.assertEqual(result["macro_mean_completion"], 0.5)
        self.assertEqual(result["pooled_request_completion"], 0.8)

    def test_completion_aggregation_rejects_empty_or_zero_task_scenarios(self):
        for rows in ([], [{"tasks": 0, "completed": 0}]):
            with self.assertRaises(ValueError):
                d.completion_aggregation(rows, "completed")

    def test_mechanism_indicators_overlap_without_double_counting_requests(self):
        plans = [
            DummyPlan(
                [("a", "s1", 0, 1, 1), ("b", "s2", 0, 1, 1)],
                [("s1", "g", 1, 2, 8, 1), ("s1", "g", 2, 3, 8, 1)],
                [("s2", "s1", 1, 2, 8, 1)],
            ),
            DummyPlan(
                [("c", "s1", 0, 1, 1)],
                [("s1", "g", 1, 2, 8, 1)],
                [],
            ),
        ]
        counts = d.mechanism_counts(plans)
        self.assertEqual(counts["completed_requests"], 2)
        self.assertEqual(counts["multiple_s2g_windows"], 1)
        self.assertEqual(counts["multiple_observing_satellites"], 1)
        self.assertEqual(counts["one_hop_relay_used"], 1)
        self.assertEqual(counts["same_transmitter_multiple_s2g_windows"], 1)

    def test_milp_summary_uses_all_cases_for_mean_and_nonempty_for_wins(self):
        rows = [
            dict(plans="2", success="True", mip_gap="0", milp_reward="5",
                 frozen_greedy_reward="3", milp_completion="0.75",
                 frozen_greedy_completion="0.50", stress="combined", satellites="40"),
            dict(plans="0", success="True", mip_gap="0", milp_reward="0",
                 frozen_greedy_reward="0", milp_completion="0",
                 frozen_greedy_completion="0", stress="base", satellites="5"),
        ]
        summary = d.summarize_milp_rows(rows)
        self.assertEqual(summary["cases"], 2)
        self.assertEqual(summary["nonempty_cases"], 1)
        self.assertEqual(summary["milp_reward_higher_nonempty_cases"], 1)
        self.assertAlmostEqual(summary["mean_completion_difference_percentage_points_all_cases"], 12.5)

    def test_dataset_file_set_and_hash_are_enforced(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dataset = root / "dataset"
            dataset.mkdir()
            sample = dataset / "sample.json"
            sample.write_text("{}")
            audit = root / "audit.json"
            audit.write_text(json.dumps([{"file": "sample.json", "sha256": d.sha256(sample)}]))
            self.assertEqual(d.verified_dataset_paths(dataset, audit), [sample])
            (dataset / "unexpected.json").write_text("{}")
            with self.assertRaisesRegex(ValueError, "unexpected"):
                d.verified_dataset_paths(dataset, audit)


if __name__ == "__main__":
    unittest.main()
