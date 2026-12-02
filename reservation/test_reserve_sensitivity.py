import unittest
from types import SimpleNamespace

import numpy as np

from run_reserve_sensitivity import execute_plan, plan_schedule, reserve, workload
from run_reliability_pilot import Trials, success
from run_uacg_experiment import LEVELS, Uncertainty, losses


class ReserveSensitivityTests(unittest.TestCase):
    def test_quantiles_monotonically_increase_allowance(self):
        pads = [reserve(q,LEVELS['high']) for q in ('q90','q95','q99')]
        self.assertEqual([p.setup_seconds for p in pads],[4,4,4])
        self.assertTrue(pads[0].rate_loss < pads[1].rate_loss < pads[2].rate_loss)
        self.assertTrue(pads[0].end_loss < pads[1].end_loss < pads[2].end_loss)

    def test_partial_relay_cannot_send_missing_data_to_ground(self):
        view = dict(isl={'s':[('t',1,11,.5)]},downlinks={'t':[('g',11,23,1.)]},
                    downlink_guard_seconds=2)
        p = SimpleNamespace(observations=[('a','s',0,1,1.)],
                            relays=[('s','t',1,11,.5,1.)],
                            deliveries=[('t','g',11,23,1.,1.)])
        u = Uncertainty(0.,0.,0.)
        ok,s,g,a,used = execute_plan(view,p,Trials(2,5,None,'independent'),u)
        self.assertFalse(ok.any())
        self.assertEqual(s,22)
        self.assertEqual(g,1.875)
        np.testing.assert_allclose(a,1.875)
        np.testing.assert_allclose(used,1.25)

    def test_on_time_replay_matches_original_single_tile_model(self):
        instance = workload(400,40,'sparse',dict(s2g_capacity_factor=.8,isl_capacity_factor=.85))
        instance['downlink_guard_seconds'] = 10
        u = LEVELS['high']
        plans = plan_schedule(instance,reserve('q95',u),'fewest_relays')
        self.assertTrue(plans)
        draws = Trials(1,30,None,'independent')
        for p in plans:
            ok,_,_,usable,used = execute_plan(instance,p,draws,u)
            np.testing.assert_array_equal(ok,success(losses(instance,p,draws,u)))
            self.assertTrue(np.all(usable>=used-1e-7))

    def test_density_and_regime_change(self):
        physics = {}
        regular = workload(401,40,'regular',physics)
        sparse = workload(401,80,'sparse',physics)
        self.assertEqual(len(sparse['tasks']),80)
        self.assertEqual(len(sparse['obs']),80)
        self.assertLess(sum(map(len,sparse['downlinks'].values())),
                        sum(map(len,regular['downlinks'].values())))
