"""Regression tests for the frozen-pool comparison, without external inputs."""
from dataclasses import asdict
import hashlib
import itertools
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import matched_scheduler as m
import run_fixed_candidate_audit as audit


def task(name, deadline, priority):
    return dict(id=name, arrival=0, deadline=deadline, priority=priority,
                atoms=[dict(id=name, duration=10, volume=1.)])


def fixture():
    return dict(name='toy', stress='base', satellites=1, deadline_floor_clips=0,
                tasks=[task('early', 50, 2), task('late', 90, 9)],
                obs={'early': [('A', 0, 20)], 'late': [('A', 0, 20)]},
                downlinks={'A': [('G', 30, 40, .8), ('G', 41, 51, .8)]},
                isl={}, storage={'A': 2.})


class FixedCandidateAuditTests(unittest.TestCase):
    def test_selectors_consume_one_pool_and_revalidate_every_schedule(self):
        instance = fixture()
        with patch.object(m, 'candidate_plans', wraps=m.candidate_plans) as generate, \
                patch.object(m, 'validate_schedule', wraps=m.validate_schedule) as validate:
            pool_bytes, rows, selected, _ = audit.audit_case(instance, 5.)
        self.assertEqual(generate.call_count, 2)
        self.assertTrue(all(call.args[2] == m.Ledger() for call in generate.call_args_list))
        self.assertEqual(validate.call_count, 4)
        digest = hashlib.sha256(pool_bytes).hexdigest()
        pool = json.loads(pool_bytes)
        self.assertEqual(len(pool), 2)
        self.assertEqual({r['pool_sha256'] for r in rows}, {digest})
        self.assertEqual(selected, dict(racs=[0], earliest=[0], block_milp=[1], milp=[1]))
        self.assertEqual([r['reward'] for r in rows], [2, 2, 9, 9])
        for policy, indices in selected.items():
            self.assertTrue(all(0 <= i < len(pool) for i in indices), policy)
        self.assertTrue(rows[-1]['milp_optimal'])
        self.assertEqual(rows[-1]['mip_gap'], 0.)
        self.assertEqual(rows[-1]['reward_upper_bound'], 9.)
        self.assertEqual(audit.audit_case(instance, 5.)[0], pool_bytes)
        # Dynamic generation genuinely has a different option after the first commit.
        ledger = m.Ledger()
        m.commit(validate.call_args_list[0].args[1][0], ledger)
        self.assertTrue(m.candidate_plans(instance, instance['tasks'][1], ledger))

    def test_twenty_request_blocks_commit_before_seeing_the_next_block(self):
        instance = fixture()
        instance['tasks'].extend(task(f'no_route_{i}', 51 + i, 1) for i in range(19))
        _, rows, selected, blocks = audit.audit_case(instance, 5.)
        self.assertEqual([(b['start'], b['requests'], b['candidates']) for b in blocks],
                         [(0, 20, 1), (20, 1, 1)])
        self.assertTrue(all(b['milp_optimal'] for b in blocks))
        self.assertEqual(selected['block_milp'], [0])
        self.assertEqual(selected['milp'], [1])
        self.assertEqual([r['reward'] for r in rows], [2, 2, 2, 9])

    def test_sparse_constraints_match_validator_for_half_open_and_storage(self):
        instance = fixture()
        instance['obs']['late'] = [('A', 10, 20)]
        instance['storage']['A'] = 1.
        first, second = instance['tasks']
        plan0 = m.candidate_plans(instance, first, m.Ledger())[0]
        plan1 = m.candidate_plans(instance, second, m.Ledger(busy={'gs:G': [(30, 40)]}))[0]
        pool = (plan0, plan1)
        objective = np.array([2., 9.])

        for capacity in (1., 2.):
            with self.subTest(capacity=capacity):
                instance['storage']['A'] = capacity
                constraints, counts = audit.pool_constraints(instance, pool)
                self.assertEqual(counts['resource'], 0)  # Observations touch, but never overlap.
                self.assertGreater(counts['buffer'], 0) if capacity == 1 else self.assertEqual(counts['buffer'], 0)
                for mask in itertools.product((0, 1), repeat=len(pool)):
                    with self.subTest(mask=mask):
                        plans = [p for p, bit in zip(pool, mask) if bit]
                        try:
                            m.validate_schedule(instance, plans)
                        except AssertionError:
                            valid = False
                        else:
                            valid = True
                        loads = constraints.A @ mask
                        self.assertEqual(valid, bool(np.all(constraints.lb <= loads)
                                                     and np.all(loads <= constraints.ub)))
                chosen, _ = audit.solve_model(objective, constraints, 5.)
                blocks, _ = audit.solve_blocks(instance['tasks'], pool, objective,
                                               constraints, 5., block_size=1)
                self.assertEqual(chosen, [1] if capacity == 1 else [0, 1])
                self.assertEqual(blocks, [0] if capacity == 1 else [0, 1])

    def test_pool_hash_covers_payload_and_order(self):
        instance = fixture()
        pool = [asdict(p) for p in audit.build_pool(instance, m.ordered_tasks(instance))]
        before = audit.canonical_json(pool)
        self.assertNotEqual(before, audit.canonical_json(pool[::-1]))
        pool[0]['deliveries'][0] = (*pool[0]['deliveries'][0][:-1], 0.5)
        self.assertNotEqual(before, audit.canonical_json(pool))

    def test_empty_pool_is_trivial_and_does_not_call_scipy(self):
        instance = fixture()
        instance['obs'].clear()
        with patch.object(audit, 'milp') as solver:
            pool_bytes, rows, selected, blocks = audit.audit_case(instance, 5.)
        solver.assert_not_called()
        self.assertEqual(pool_bytes, b'[]')
        self.assertEqual(selected, {policy: [] for policy in audit.POLICIES})
        self.assertTrue(all(r['validated'] and r['reward'] == 0 for r in rows))
        self.assertTrue(rows[-1]['milp_optimal'])
        self.assertIsNone(rows[-1]['milp_status'])
        self.assertEqual(blocks[0]['candidates'], 0)

    def test_missing_incumbent_does_not_become_a_zero_reward_certificate(self):
        result = SimpleNamespace(x=None, status=1, message='Time limit reached')
        with patch.object(audit, 'milp', return_value=result):
            _, rows, selected, blocks = audit.audit_case(fixture(), 5.)
        self.assertIsNone(selected['milp'])
        self.assertIsNone(rows[-1]['reward'])
        self.assertIsNone(rows[-1]['reward_upper_bound'])
        self.assertFalse(rows[-1]['validated'])
        self.assertFalse(rows[-1]['milp_optimal'])
        self.assertTrue(blocks[0]['fallback_empty'])
        self.assertEqual(selected['block_milp'], [])

    def test_input_verification_rejects_missing_and_changed_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            workload = directory / 'workload.json'
            manifest = directory / 'manifest.json'
            digest = hashlib.sha256(b'{}').hexdigest()
            manifest.write_text(json.dumps([dict(file=workload.name, sha256=digest)]))
            with self.assertRaisesRegex(ValueError, 'missing'):
                audit.verified_inputs(directory, manifest)
            workload.write_bytes(b'[]')
            with self.assertRaisesRegex(ValueError, 'SHA-256 mismatch'):
                audit.verified_inputs(directory, manifest)
            workload.write_bytes(b'{}')
            self.assertEqual(audit.verified_inputs(directory, manifest), [(workload, digest)])


if __name__ == '__main__':
    unittest.main()
