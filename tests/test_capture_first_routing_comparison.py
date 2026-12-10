"""Synthetic regression tests; no restricted benchmark records."""
from collections import Counter
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import json
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
import matched_scheduler as m
import run_capture_first_routing_comparison as c


def fixture():
    task = dict(id='t', arrival=0, deadline=100, priority=5,
                atoms=[dict(id='a', duration=2, volume=1.)])
    instance = dict(tasks=[task], obs={'a': [('A', 0, 2)]},
                    downlinks={'A': [('G', 50, 100, 8.)], 'B': [('G', 10, 40, 8.)]},
                    isl={'A': [('B', 2, 10, 8.)]}, storage={'A': 4., 'B': 4.},
                    downlink_guard_seconds=10,
                    raw={'satellites': [{'id': 'A'}, {'id': 'B'}],
                         'physics': {'s2g_capacity_factor': 1., 'isl_capacity_factor': 1.}})
    return instance, task


def committed(instance, task):
    ledger = m.Ledger()
    captured, _ = c.capture(instance, task, ledger)
    m.commit(captured, ledger)
    return captured, ledger


class CaptureFirst(unittest.TestCase):
    def test_verified_provenance_never_exports_local_input_path(self):
        raw = dict(config=dict(input_sha256='provider-hash',
                               contact_model_version='common-geometry-v2', step_seconds=10),
                   windows=dict(obs=[], s2g=[], isl=[]), satellites=[{}]*20, tasks=[{}]*100)
        payload = json.dumps(raw).encode()
        expected = dict(twenty=dict(source_sha256='provider-hash',
                                   window_sha256=c.digest(json.dumps(raw['windows'], sort_keys=True).encode())))
        with patch.object(Path, 'read_bytes', return_value=payload), \
                patch.object(Path, 'read_text', return_value=json.dumps(expected)), \
                patch.object(c, 'GEOMETRY_SHA256', c.digest(payload)):
            _, provenance = c.verified_geometry(Path('/private/local/input/geometry.json'))
        self.assertNotIn('path', provenance)
        self.assertNotIn('/private/', json.dumps(provenance))
        self.assertEqual(provenance['filename'], 'geometry.json')
        self.assertEqual(provenance['schema'], 'common-geometry-v2')
        self.assertEqual(provenance['sha256'], c.digest(payload))

    def test_capture_never_reads_downlinks(self):
        class Forbidden(dict):
            def get(self, *args):
                raise AssertionError('Capture inspected delivery contacts')
        i, t = fixture()
        i['downlinks'] = Forbidden()
        i['isl'] = Forbidden()
        p, reason = c.capture(i, t, m.Ledger())
        self.assertEqual(reason, 'captured')
        self.assertEqual(p.observations, [('a', 'A', 0, 2, 1.)])

    def test_failed_route_keeps_capture_and_buffer(self):
        i, _ = fixture()
        i.update(downlinks={}, isl={})
        states, stats = c.schedule(i, 'capture_first')
        self.assertEqual((stats['captured'], stats['completed'], stats['orphan_captures']), (1, 0, 1))
        self.assertEqual(stats['final_buffer_gb'], 1.)
        self.assertEqual(stats['capture_only_validated'], 1)
        self.assertEqual(states[0].reservations, [('sat:A', 0, 2)])

    def test_orphan_buffer_blocks_later_capture_without_rollback(self):
        i, t = fixture()
        second = deepcopy(t)
        second.update(id='u', deadline=101)
        second['atoms'][0]['id'] = 'b'
        i['tasks'].append(second)
        i['obs']['b'] = [('A', 2, 4)]
        i.update(downlinks={}, isl={}, storage={'A': 1., 'B': 1.})
        states, stats = c.schedule(i, 'capture_first')
        self.assertEqual([p.task_id for p in states], ['t'])
        self.assertEqual(stats['buffer_blocked'], 1)
        self.assertEqual(stats['final_buffer_gb'], 1.)

    def test_orphan_capture_reserves_imaging_interval(self):
        i, t = fixture()
        second = deepcopy(t)
        second['id'], second['atoms'][0]['id'] = 'u', 'b'
        i['tasks'].append(second)
        i['obs']['b'] = [('A', 0, 2)]
        i.update(downlinks={}, isl={})
        _, stats = c.schedule(i, 'capture_first')
        self.assertEqual(stats['captured'], 1)
        self.assertEqual(stats['capture_unavailable'], 1)

    def test_failed_buffer_admission_has_no_side_effect(self):
        i, t = fixture()
        i['storage']['A'] = .5
        ledger = m.Ledger()
        before = deepcopy(ledger)
        self.assertEqual(c.capture(i, t, ledger), (None, 'buffer_blocked'))
        self.assertEqual(ledger, before)

    def test_alternate_capture_if_first_buffer_is_full(self):
        i, t = fixture()
        i['obs']['a'].append(('B', 0, 2))
        i['storage']['A'] = .5
        p, _ = c.capture(i, t, m.Ledger())
        self.assertEqual(p.observations[0][1], 'B')

    def test_existing_planwise_energy_gate_on_capture(self):
        i, t = fixture()
        i['raw']['physics'].update(capture_energy_wh_per_second=1., default_initial_soc_wh=1.)
        self.assertIsNone(c.capture(i, t, m.Ledger())[0])

    def test_relay_beats_feasible_direct_and_has_all_resources(self):
        i, t = fixture()
        captured, ledger = committed(i, t)
        before = deepcopy(ledger)
        p = c.route(i, t, captured, ledger)
        self.assertEqual(p.completion, 21)
        self.assertEqual(p.relays[0][2:4], (2, 3))
        self.assertIn(('sat:A', 2, 3), p.reservations)
        self.assertIn(('sat:B', 2, 3), p.reservations)
        self.assertIn(('isl:A:B', 2, 3), p.reservations)
        self.assertIn(('gs:G', 10, 21), p.reservations)
        self.assertEqual(ledger, before)
        m.validate_schedule(i, [p])

    def test_later_first_hop_can_be_required_by_receiver_storage(self):
        i, t = fixture()
        i['downlinks'].pop('A')
        i['storage']['B'] = 1.
        captured, ledger = committed(i, t)
        # First feasible ISL time overflows B. A later time after release fits.
        ledger.storage['B'] = [(0, 1.), (6, -1.)]
        p = c.route(i, t, captured, ledger)
        self.assertEqual(p.relays[0][2:4], (5, 6))
        self.assertEqual(p.completion, 21)

    def test_free_slot_and_ground_conflicts_respected(self):
        i, t = fixture()
        i['downlinks'].pop('A')
        captured, ledger = committed(i, t)
        ledger.busy = dict(ledger.busy, **{'sat:B': [(2, 5)], 'gs:G': [(10, 20)]})
        p = c.route(i, t, captured, ledger)
        self.assertEqual(p.relays[0][2:4], (5, 6))
        self.assertEqual(p.deliveries[0][2:4], (20, 31))

    def test_no_two_relay_path(self):
        i, t = fixture()
        i['storage']['C'] = 4.
        i['downlinks'] = {'C': [('G', 20, 50, 8.)]}
        i['isl']['B'] = [('C', 10, 20, 8.)]
        captured, ledger = committed(i, t)
        self.assertIsNone(c.route(i, t, captured, ledger))

    def test_setup_charged_per_fragment_and_contact_endpoint_hard(self):
        i, t = fixture()
        i.update(isl={}, downlinks={'A': [('G', 2, 13, 4.), ('G', 20, 31, 4.)]})
        states, stats = c.schedule(i, 'capture_first')
        self.assertEqual(stats['completed'], 1)
        self.assertEqual([d[5] for d in states[0].deliveries], [.5, .5])
        i['downlinks']['A'][-1] = ('G', 20, 30, 4.)
        _, stats = c.schedule(i, 'capture_first')
        self.assertEqual((stats['completed'], stats['orphan_captures']), (0, 1))

    def test_rates_derated_and_deadline_enforced(self):
        i, t = fixture()
        i['raw']['physics'].update(isl_capacity_factor=.5, s2g_capacity_factor=.5)
        captured, ledger = committed(i, t)
        p = c.route(i, t, captured, ledger)
        self.assertEqual(p.relays[0][2:4], (2, 4))
        self.assertEqual(p.completion, 22)
        t['deadline'] = 21
        self.assertIsNone(c.route(i, t, captured, ledger))

    def test_routing_energy_failure_retains_capture(self):
        i, _ = fixture()
        i['raw']['physics'].update(tx_energy_wh_per_gb=2., default_initial_soc_wh=1.)
        _, stats = c.schedule(i, 'capture_first')
        self.assertEqual((stats['captured'], stats['completed'], stats['final_buffer_gb']), (1, 0, 1.))

    def test_buffer_validator_rejects_corrupt_orphan_and_ledger(self):
        i, t = fixture()
        captured, ledger = committed(i, t)
        self.assertTrue(c.validate_state(i, [captured], ledger)['validated'])
        with self.assertRaisesRegex(ValueError, 'capture-only'):
            c.validate_state(i, [replace(captured, events=[])], ledger)
        with self.assertRaisesRegex(ValueError, 'Ledger differs'):
            c.validate_state(i, [captured], m.Ledger())
        i['storage']['A'] = .5
        with self.assertRaisesRegex(ValueError, 'buffer violation'):
            c.validate_state(i, [captured], ledger)

    def test_validator_detects_conflict_between_orphan_and_completed_route(self):
        i, t = fixture()
        captured, ledger = committed(i, t)
        routed = c.route(i, t, captured, ledger)
        other = deepcopy(t)
        other['id'], other['atoms'][0]['id'] = 'u', 'b'
        i['tasks'].append(other)
        i['obs']['b'] = [('B', 2, 4)]
        orphan = c.empty_plan(other, ('b', 'B', 2, 4, 1.))
        full = m.Ledger()
        m.commit(routed, full)
        m.commit(orphan, full)
        with self.assertRaisesRegex(ValueError, 'resource conflict'):
            c.validate_state(i, [routed, orphan], full)

    def test_validator_checks_orphan_deadline_and_volume(self):
        i, t = fixture()
        captured, ledger = committed(i, t)
        with self.assertRaisesRegex(ValueError, 'capture'):
            c.validate_state(i, [replace(captured, volume=2.)], ledger)
        t['deadline'] = 1
        with self.assertRaisesRegex(ValueError, 'capture'):
            c.validate_state(i, [captured], ledger)

    def test_joint_policies_match_existing_evaluator(self):
        i, _ = fixture()
        for policy in ('racs', 'earliest'):
            plans, stats = c.schedule(i, policy)
            ledger, expected = m.Ledger(), []
            for task in m.ordered_tasks(i):
                candidates = [p for p in m.candidate_plans(i, task, ledger)
                              if c.batch.physics_feasible(i, p)]
                if candidates:
                    chosen = m.select(candidates, policy, None,
                                      m.REFERENCE_WEIGHTS if policy == 'racs' else None)
                    m.commit(chosen, ledger)
                    expected.append(chosen)
            self.assertEqual(plans, expected)
            self.assertEqual(stats['completed'], len(expected))

    def test_all_policies_use_same_order(self):
        i, _ = fixture()
        original = m.ordered_tasks
        for policy in c.POLICIES:
            with patch.object(m, 'ordered_tasks', wraps=original) as ordered:
                c.schedule(i, policy)
            ordered.assert_called_once_with(i)

    def test_domain_rejects_overlap_variable_rates_and_multiple_atoms(self):
        for change in ('overlap', 'rates', 'atoms', 'guard'):
            i, t = fixture()
            if change == 'overlap':
                i['downlinks']['A'].append(('H', 60, 90, 8.))
            elif change == 'rates':
                i['downlinks']['A'].append(('H', 101, 120, 4.))
            elif change == 'atoms':
                t['atoms'].append(dict(id='b', duration=1, volume=1.))
            else:
                i['downlink_guard_seconds'] = 0
            with self.assertRaises(ValueError):
                c.schedule(i, 'capture_first')

    def test_capture_committed_exactly_once(self):
        i, _ = fixture()
        states, stats = c.schedule(i, 'capture_first')
        self.assertEqual(stats['completed'], 1)
        self.assertEqual(Counter(states[0].events)[('A', 2, 1.)], 1)
        self.assertEqual(stats['final_buffer_gb'], 0.)

    def test_bounded_router_matches_exhaustive_integer_time_oracle(self):
        # Enumerate BOTH transfer start times independently of the router's
        # free-segment helper on a tiny one-packet (11-second downlink) domain.
        for release in range(3, 9):
            i, t = fixture()
            t['deadline'] = 30
            i['downlinks'] = {'B': [('G', 8, 30, 8.)]}
            i['storage']['B'] = 1.
            captured, ledger = committed(i, t)
            ledger.storage['B'] = [(0, 1.), (release, -1.)]
            ledger.busy['gs:G'] = [(10, 14)]
            feasible = []
            for rb in range(2, 10):
                re = rb+1
                if not m.available(ledger, ('sat:A', 'sat:B', 'isl:A:B'), rb, re):
                    continue
                for db in range(max(8, re), 20):
                    de = db+11
                    if de > 30 or not m.available(ledger, ('sat:B', 'gs:G'), db, de):
                        continue
                    events = [('A', re, -1.), ('B', re, 1.), ('B', de, -1.)]
                    if m.buffer_valid(i, ledger, events):
                        feasible.append(de)
            result = c.route(i, t, captured, ledger)
            self.assertEqual(result.completion if result else None,
                             min(feasible) if feasible else None)


if __name__ == '__main__':
    unittest.main()
