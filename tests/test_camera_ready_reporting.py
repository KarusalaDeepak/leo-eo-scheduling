"""Check that camera-ready rows cannot silently reuse an older experiment profile."""
import sys
from pathlib import Path
import unittest

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from build_weight_calibration_report import camera_ready_comparison_rows


class CameraReadyReportingTests(unittest.TestCase):
    def test_joint_row_uses_joint_profile_for_all_metrics(self):
        legacy = pd.DataFrame([
            dict(stress=s, policy='equal', completion=.6, reward=.7,
                 congestion=.111, fairness=.8, runtime_ms=10.)
            for s in ('base', 'combined')
        ])
        joint = pd.DataFrame([
            dict(stress=s, method='selected_racs', completion_mean=.6,
                 reward_mean=.7, congestion_mean=.338, fairness_mean=.8,
                 runtime_ms_mean=69.)
            for s in ('base', 'combined')
        ])
        text = camera_ready_comparison_rows(legacy, joint)
        equal, selected = text.splitlines()[1:3]
        self.assertIn('0.111', equal)
        self.assertIn('0.338', selected)
        self.assertIn('69.0', selected)
        self.assertNotIn('0.111', selected)

    def test_missing_or_duplicate_joint_summary_is_rejected(self):
        legacy = pd.DataFrame([
            dict(stress=s, policy='equal', completion=.6, reward=.7,
                 congestion=.1, fairness=.8, runtime_ms=10.)
            for s in ('base', 'combined')
        ])
        joint = pd.DataFrame([dict(stress='base', method='selected_racs')])
        with self.assertRaises(ValueError):
            camera_ready_comparison_rows(legacy, joint)
        with self.assertRaises(ValueError):
            camera_ready_comparison_rows(legacy, pd.concat([joint, joint]))


if __name__ == '__main__':
    unittest.main()
