"""Regression checks for the camera mask and relay outcome accounting."""
from pathlib import Path
import sys
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
from run_consistent_contacts import RADIUS, visible
from run_fov_sensitivity import outcome_sets


class FieldOfViewTests(unittest.TestCase):
    def test_wider_cone_admits_off_nadir_target_but_not_far_side(self):
        theta = np.deg2rad([0., 1.4, 180.])
        normal = np.column_stack((np.cos(theta), np.sin(theta), np.zeros_like(theta)))
        xyz = np.tile([RADIUS+500, 0, 0], (3, 1))
        np.testing.assert_array_equal(visible(xyz, normal, 0, 15, 0), [True, False, False])
        np.testing.assert_array_equal(visible(xyz, normal, 0, 22.5, 0), [True, True, False])

    def test_net_zero_can_hide_necessary_delivery_and_displacement(self):
        gained, lost, needed = outcome_sets({'direct_a', 'direct_b'},
                                             {'direct_a', 'relay_only'},
                                             {'direct_a', 'direct_b'})
        self.assertEqual(gained, {'relay_only'})
        self.assertEqual(lost, {'direct_b'})
        self.assertEqual(needed, {'relay_only'})
