"""Regression tests for the feasibility defects found during manuscript review."""
import sys
from pathlib import Path
import unittest
from dataclasses import replace
import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import matched_scheduler as m


def fixture():
    task=dict(id='t',arrival=0,deadline=100,priority=5,
              atoms=[dict(id='a',duration=10,volume=1)])
    instance=dict(tasks=[task],obs={'a':[('A',0,10)]},
                  downlinks={'B':[('G',30,50,1.)]},
                  isl={'A':[('B',10,30,1.)]},storage={'A':2.,'B':2.})
    return instance,task


class Constraints(unittest.TestCase):
    def test_fewest_relays_precedes_finish_then_uses_earliest_tie_break(self):
        from types import SimpleNamespace
        def plan(n, finish, variant):
            return SimpleNamespace(relays=[None]*n, completion=finish, variant=variant)
        plans=[plan(1,1,'a'), plan(0,8,'b'), plan(0,6,'c'), plan(0,6,'d')]
        self.assertIs(m.select(plans,'fewest_relays',None),plans[3])
        self.assertIs(m.select(plans,'earliest',None),plans[0])

    def test_capture_rule_ranks_partial_pass_by_payload_finish(self):
        i,t=fixture()
        t['deadline']=60
        t['atoms'][0]['volume']=.01
        i.update(obs={'a':[('A',0,10),('B',0,10)]},
                 downlinks={'A':[('G',0,100,.5)],'B':[('G',30,55,.5)]},
                 downlink_guard_seconds=10)
        for blocked, expected in [(False,'A'),(True,'B')]:
            ledger=m.Ledger(busy={'sat:A':[(10,60)]} if blocked else {})
            p=m.build_plan(i,t,ledger,('downlink','early'))
            self.assertEqual(p.observations[0][1],expected)
            self.assertEqual(p.completion,41 if blocked else 21)

    def test_effective_isl_duration_and_short_contact(self):
        i,t=fixture()
        i['raw']={'physics':{'isl_capacity_factor':0.85}}
        p=m.build_plan(i,t,m.Ledger(),('earliest','early'))
        self.assertEqual(p.relays[0][2:4],(10,20))  # ceil(8 / 0.85)
        m.validate_schedule(i,[p])
        i['isl']['A']=[('B',10,19,1.)]
        self.assertIsNone(m.build_plan(i,t,m.Ledger(),('earliest','early')))

    def test_derated_whole_pass_splits_volume(self):
        i,_=fixture()
        i.update(raw={'physics':{'s2g_capacity_factor':0.5}},
                 downlinks={'A':[('G',0,8,1.),('G',8,16,1.)]})
        _,ds,_,_=m.direct_delivery(i,'A',1.,0,16,m.Ledger(),'early',False)
        self.assertEqual([d[5] for d in ds],[.5,.5])

    def test_one_start_anywhere_but_no_reuse(self):
        i,_=fixture()
        i.update(raw={'physics':{'s2g_capacity_factor':1.}},one_per_pass=True,
                 downlink_guard_seconds=1,downlinks={'A':[('G',0,100,1.)]})
        used,ds,_,_=m.direct_delivery(i,'A',1.,11,50,m.Ledger(),'early',False)
        self.assertEqual(ds[0][2:4],(11,20))
        self.assertIsNone(m.direct_delivery(i,'A',1.,20,50,used,'early',False))

    def test_guarded_pass_reuse_and_deadline(self):
        i, _ = fixture()
        i.update(downlinks={'A':[('G',0,100,0.5)]}, downlink_guard_seconds=10,
                 raw={'physics':{'s2g_capacity_factor':0.8}})
        ledger = m.Ledger(busy={'gs:G':[(20,40)], 'sat:A':[(30,50)]})
        def send(state, ready, deadline):
            return m.direct_delivery(i,'A',0.01,ready,deadline,state,'early',False)
        first = send(ledger,9,20)
        self.assertEqual(first[1][0][2:4], (9,20))
        self.assertIsNone(send(first[0],9,60))
        second = send(first[0],9,61)
        self.assertEqual(second[1][0][2:4], (50,61))
        self.assertEqual(ledger.busy['gs:G'], [(20,40)])

    def test_guard_charged_for_each_fragment(self):
        i, _ = fixture()
        i.update(downlinks={'A':[('G',0,11,1.),('G',15,26,1.)]},
                 downlink_guard_seconds=10, raw={'physics':{'s2g_capacity_factor':0.8}})
        args = (i, 'A', 0.2, 0, 26, m.Ledger(), 'early')
        self.assertIsNone(m.direct_delivery(*args, True))
        _, deliveries, _, _ = m.direct_delivery(*args, False)
        self.assertEqual([d[5] for d in deliveries], [0.1,0.1])

    def test_margin_scales_preserve_defaults_and_feasibility(self):
        i,t=fixture()
        original=m.build_plan(i,t,m.Ledger(),('earliest','early'))
        i['margin_scales']=(1800.,2.)
        same=m.build_plan(i,t,m.Ledger(),('earliest','early'))
        self.assertEqual(original, same)
        i['margin_scales']=(900.,1.)
        altered=m.build_plan(i,t,m.Ledger(),('earliest','early'))
        self.assertEqual(original.reservations, altered.reservations)
        self.assertNotEqual(original.margin, altered.margin)

    def test_legacy_margin_uses_exact_archived_capacity_weight(self):
        instance, task = fixture()
        # Delivery ends at the deadline, and the capacity sigmoid rounds to one.
        instance['downlinks'] = {'A': [('G', 10, task['deadline'], 16.0)]}
        plan = m.build_plan(instance, task, m.Ledger(), ('earliest', 'early'))
        self.assertEqual(plan.completion, task['deadline'])
        self.assertEqual(plan.margin, 0.55 * 0.5 + 0.45)

    def test_invalid_margin_scales(self):
        for scales in [(0,2),(-1,2),(1800,float('nan'))]:
            i,t=fixture();i['margin_scales']=scales
            with self.assertRaises(ValueError):
                m.build_plan(i,t,m.Ledger(),('earliest','early'))

    def test_short_observation_not_extended(self):
        i,t=fixture();i['obs']['a']=[('A',0,9)]
        self.assertIsNone(m.build_plan(i,t,m.Ledger(),('earliest','early')))

    def test_relay_both_endpoints_reserved(self):
        i,t=fixture();p=m.build_plan(i,t,m.Ledger(),('earliest','early'))
        self.assertIsNotNone(p)
        self.assertIn(('sat:A',10,18),p.reservations)
        self.assertIn(('sat:B',10,18),p.reservations)
        m.validate_schedule(i,[p])

    def test_relay_conflict_and_bandwidth(self):
        i,t=fixture();busy=m.Ledger(busy={'sat:B':[(10,30)]})
        self.assertIsNone(m.build_plan(i,t,busy,('earliest','early')))
        i['isl']['A']=[('B',10,17,1.)]
        self.assertIsNone(m.build_plan(i,t,m.Ledger(),('earliest','early')))

    def test_ground_station_conflict(self):
        i,t=fixture();busy=m.Ledger(busy={'gs:G':[(30,50)]})
        self.assertIsNone(m.build_plan(i,t,busy,('earliest','early')))

    def test_storage_limit(self):
        i,t=fixture();i['storage']['B']=.5
        self.assertIsNone(m.build_plan(i,t,m.Ledger(),('earliest','early')))

    def test_failed_trial_does_not_reserve(self):
        i,t=fixture();i['downlinks']={};ledger=m.Ledger()
        self.assertIsNone(m.build_plan(i,t,ledger,('earliest','early')))
        self.assertEqual(ledger.busy,{})
        self.assertEqual(ledger.storage,{})

    def test_segments_cannot_overlap(self):
        i,t=fixture();i['downlinks']={'A':[('G',20,30,.4),('H',25,35,.4)]}
        i['isl']={}
        self.assertIsNone(m.build_plan(i,t,m.Ledger(),('earliest','early')))

    def test_split_downlink_conserves_payload(self):
        i,t=fixture();i['downlinks']={'A':[('G',20,30,.4),('G',30,40,.4)]}
        p=m.build_plan(i,t,m.Ledger(),('earliest','early'))
        self.assertEqual(len(p.deliveries),2)
        self.assertAlmostEqual(sum(d[5] for d in p.deliveries),1.)
        m.validate_schedule(i,[p])

    def test_validator_catches_missing_relay_reservation(self):
        i,t=fixture();p=m.build_plan(i,t,m.Ledger(),('earliest','early'))
        p.reservations.remove(('sat:B',10,18))
        with self.assertRaises(AssertionError):m.validate_schedule(i,[p])

    def test_validator_catches_false_payload(self):
        i,t=fixture();p=m.build_plan(i,t,m.Ledger(),('earliest','early'))
        p.volume=2.
        with self.assertRaises(AssertionError):m.validate_schedule(i,[p])

    def test_score_actually_selects_alternative(self):
        i,t=fixture();p=m.build_plan(i,t,m.Ledger(),('earliest','early'))
        alternative=replace(p,margin=1.,congestion=.01,risk=0.,variant='alternative')
        self.assertIs(m.select([p,alternative],'racs',np.random.default_rng(0),m.REFERENCE_WEIGHTS),alternative)
        self.assertEqual(m.select([p,alternative],'margin',np.random.default_rng(0)).variant,'alternative')

    def test_racs_refuses_an_implicit_weight_default(self):
        i,t=fixture();p=m.build_plan(i,t,m.Ledger(),('earliest','early'))
        with self.assertRaisesRegex(ValueError,'must be supplied'):
            m.select([p],'racs',np.random.default_rng(0))

    def test_no_forty_satellite_candidate_cap(self):
        i,t=fixture()
        # Only the 41st satellite can observe: the first 40 are already occupied.
        sats=[f'S{k:02}' for k in range(1,42)]
        i['obs']['a']=[(sat,0,10) for sat in sats]
        i['storage']={sat:2. for sat in sats}
        i['isl']={}
        i['downlinks']={sats[-1]:[('G',20,30,1.)]}
        ledger=m.Ledger(busy={'sat:'+sat:[(0,10)] for sat in sats[:-1]})
        plans=m.candidate_plans(i,t,ledger)
        self.assertTrue(plans)
        self.assertTrue(all(p.observations[0][1]=='S41' for p in plans))
        for p in plans:m.validate_schedule(i,[p])

    def test_future_visibility_is_eligible_in_batch_plan(self):
        i,t=fixture();i['obs']['a']=[('A',50,60)]
        i['isl']={};i['downlinks']={'A':[('G',70,80,1.)]}
        plans=m.candidate_plans(i,t,m.Ledger())
        self.assertTrue(plans)
        self.assertEqual(plans[0].observations[0][2],50)
        m.validate_schedule(i,[plans[0]])

    def test_positive_weight_scaling_preserves_ranking(self):
        i,t=fixture();p=m.build_plan(i,t,m.Ledger(),('earliest','early'))
        q=replace(p,margin=1.,congestion=.01,risk=0.,variant='alternative')
        expected=m.select([p,q],'racs',np.random.default_rng(0),m.REFERENCE_WEIGHTS)
        for factor in [.5,.75,1.,1.25,1.5]:
            weights={k:factor*v for k,v in m.REFERENCE_WEIGHTS.items()}
            self.assertIs(m.select([p,q],'racs',np.random.default_rng(0),weights),expected)

    def test_request_order_modes_are_explicit(self):
        i, _ = fixture()
        i['tasks'] = [
            dict(id='low', arrival=0, deadline=100, priority=1,
                 atoms=[dict(id='a1', duration=10, volume=1)]),
            dict(id='high', arrival=0, deadline=200, priority=10,
                 atoms=[dict(id='a2', duration=10, volume=1)]),
        ]
        self.assertEqual([t['id'] for t in m.ordered_tasks(i, 'lifetime')],
                         ['low', 'high'])
        self.assertEqual([t['id'] for t in m.ordered_tasks(i, 'priority')],
                         ['high', 'low'])
        with self.assertRaises(ValueError):
            m.ordered_tasks(i, 'unsupported')


if __name__=='__main__': unittest.main()
