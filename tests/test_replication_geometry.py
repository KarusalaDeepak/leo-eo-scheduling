from datetime import datetime, timezone
from pathlib import Path
import sys
import unittest
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from build_geometry_replication import intervals, positions


class GeometryTests(unittest.TestCase):
    def test_camera_cone_rejects_far_side_and_off_axis_target(self):
        from run_consistent_contacts import visible
        xyz=np.array([[7000.,0,0]]*3)
        angles=np.deg2rad([0.,180.,10.])
        normals=np.column_stack((np.cos(angles),np.sin(angles),np.zeros(3)))
        np.testing.assert_array_equal(visible(xyz,normals,0.,22.5,0.),[True,False,False])

    def test_sample_bounds(self):
        self.assertEqual(list(intervals([True,True,False,True,False,True,True],np.arange(7)*10)),
                         [(0,10),(50,60)])

    def test_circular_orbit_at_epoch_and_quarter_period(self):
        e = dict(epoch='18 Nov 2025 12:00:00.000', semi_major_axis_km=7000, eccentricity=0,
                 inclination_deg=90, right_ascension_of_ascending_node_deg=0,
                 argument_of_perigee_deg=0,mean_anomaly_deg=0)
        dt = np.pi/2 * np.sqrt(7000**3/398600.4418)
        xyz = positions(e,datetime(2025,11,18,12,tzinfo=timezone.utc),np.array([0,dt]))
        np.testing.assert_allclose(xyz, [[7000,0,0],[0,0,7000]],atol=1e-8)
