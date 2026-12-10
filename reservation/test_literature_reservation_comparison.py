"""Fairness, full-workload MILP, tuning isolation, and provenance regressions."""
import copy
from dataclasses import asdict
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import run_literature_reservation_comparison as study


class LiteratureTests(unittest.TestCase):
    def test_frozen_configuration_and_source_manifest(self):
        protocol = study.read_frozen()
        self.assertEqual(len(protocol['development']), 16)
        self.assertEqual(len(protocol['test']), 24)
        self.assertFalse({s[0] for s in protocol['development']} &
                         {s[0] for s in protocol['test']})
        self.assertEqual(protocol['draws'], 500)
        hashes = study.source_hashes()
        self.assertEqual(hashes[Path(study.frozen.m.__file__).name],
                         study.sha256(Path(study.frozen.m.__file__)))
        self.assertIn('rolling_horizon_batch_scheduler.py', hashes)
        self.assertTrue(all(len(h) == 64 for h in hashes.values()))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            changed = copy.deepcopy(protocol)
            changed['draws'] = 100
            (root/'frozen_protocol.json').write_text(json.dumps(changed))
            with self.assertRaisesRegex(ValueError, 'draws'):
                study.read_frozen(root)

    def test_rate_selection_is_development_only(self):
        rows = []
        for i, rate in enumerate(study.RATES):
            for case, _, _ in study.frozen.design(500, 4):
                rows.append(dict(split='development', case=case, level='high',
                                 method=f'rate_{i}', **asdict(study.Headroom(rate, 0, 0)),
                                 on_time_fraction=.5, reserved_seconds=100-i))
        chosen, _ = study.select_rate(rows)
        self.assertEqual(chosen['rate_loss'], .20)
        rows[0]['split'] = 'test'
        with self.assertRaisesRegex(ValueError, 'development-only'):
            study.select_rate(rows)
        rows[0]['split'] = 'development'
        rows[0]['setup_seconds'] = 1
        with self.assertRaisesRegex(ValueError, 'zero setup'):
            study.select_rate(rows)

    def test_full_workload_single_milp_and_zero_safety_margin(self):
        real_candidates = study.frozen.candidates
        real_milp = study.milp
        for density in (40, 80):
            nominal = study.frozen.load_workload((600, density, 'regular'))
            original = copy.deepcopy(nominal)
            with patch.object(study.frozen, 'candidates', wraps=real_candidates) as candidates, \
                    patch.object(study, 'milp', wraps=real_milp) as solver, \
                    patch.object(study, 'planning_view', wraps=study.planning_view) as planning:
                plans, info = study.nominal_milp(nominal, 200)
            self.assertEqual(candidates.call_count, density)
            self.assertEqual(solver.call_count, 1)
            self.assertEqual(info['workload_tasks'], density)
            self.assertEqual(planning.call_args.args[1], study.Headroom(0, 0, 0))
            self.assertTrue(all(not call.args[2].busy and not call.args[2].storage
                                for call in candidates.call_args_list))
            self.assertLessEqual(sum(map(study.frozen.booked_seconds, plans)), 200)
            self.assertEqual(info['solver_status'], 0)
            self.assertEqual(info['mip_gap'], 0.)
            self.assertEqual(nominal, original)
            study.frozen.m.validate_schedule(nominal, plans)
            self.assertEqual(nominal['downlink_guard_seconds'], 10)

    def test_zero_cap_inside_milp(self):
        nominal = study.frozen.load_workload((600, 40, 'regular'))
        plans, info = study.nominal_milp(nominal, 0)
        self.assertEqual(plans, [])
        self.assertEqual(info['nominal_priority'], 0)

    def test_shared_draws_setup_and_replay(self):
        methods = {'high': [('no_reserve', asdict(study.Headroom())),
                            ('equivalent', asdict(study.Headroom()))]}
        with patch.object(study.frozen, 'Trials', wraps=study.frozen.Trials) as trials:
            rows = study.run_case(('test', (633, 80, 'sparse'), 250,
                                   methods, ('high',), 60.))
        self.assertEqual(trials.call_args.args, ( (study.frozen.SEED, 'test', 633, 'high'),
                                                500, None, 'independent'))
        for key in (*study.METRICS, 'setup_seconds', 'end_loss'):
            self.assertEqual(rows[0][key], rows[1][key])
        self.assertEqual(rows[0]['setup_seconds'], 0)
        self.assertEqual(rows[0]['end_loss'], 0)
        self.assertLessEqual(rows[0]['reserved_seconds'], 250)
        self.assertGreater(rows[0]['admitted'], 0)

    def test_no_private_reference_path_in_audit(self):
        self.assertEqual(study.supplement_audit(), {})
        with tempfile.TemporaryDirectory() as directory:
            audit = study.supplement_audit(Path(directory))
            self.assertNotIn(directory, json.dumps(audit))

    def test_portable_command_and_single_diagnostic_per_solve(self):
        self.assertEqual(study.portable_command(4),
                         'python reservation/run_literature_reservation_comparison.py '
                         '--workers 4 --out <fresh-output>')
        methods = {level: [('nominal_milp', asdict(study.Headroom()))]
                   for level in study.frozen.LEVELS}
        rows = study.run_case(('test', (600, 40, 'regular'), 200, methods,
                               tuple(study.frozen.LEVELS), 60.))
        diagnostics = study.solver_diagnostics(rows)
        self.assertEqual(len(diagnostics), 1)
        self.assertEqual(diagnostics[0]['case'], 600)
        self.assertEqual(diagnostics[0]['workload_tasks'], 40)
        self.assertEqual(diagnostics[0]['solver_status'], 0)
        self.assertEqual(diagnostics[0]['mip_gap'], 0.)


if __name__ == '__main__':
    unittest.main()
