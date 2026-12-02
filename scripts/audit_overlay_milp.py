"""Replay the overlay MILPs and compare delivery totals with the archived runs."""
import argparse
import csv
import hashlib
from itertools import product
import json
from pathlib import Path
import platform
import tempfile
from unittest.mock import patch

import numpy as np
import scipy
from scipy.optimize import milp

from run_full_track_regime_sweep import batch, m, transformed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('overlay', type=Path)
    parser.add_argument('physics', type=Path)
    parser.add_argument('reference', type=Path)
    parser.add_argument('out', type=Path)
    args = parser.parse_args()
    data = json.loads(args.overlay.read_text())
    physics = json.loads(args.physics.read_text())
    with args.reference.open(newline='') as stream:
        expected = {(int(r['stations']), r['isl_enabled'] == 'True',
                     float(r['urgent_fraction']), r['policy']): r
                    for r in csv.DictReader(stream) if r['policy'].startswith('batch_')}

    rows = []
    calls = []

    def record(*args, **kwargs):
        result = milp(*args, **kwargs)
        calls.append(dict(incumbent=result.x is not None,
                          objective=None if result.fun is None else -float(result.fun),
                          upper_bound=None if getattr(result, 'mip_dual_bound', None) is None
                          else -float(result.mip_dual_bound), message=result.message))
        return result

    with tempfile.TemporaryDirectory() as temp, patch.object(batch, 'milp', record):
        view = Path(temp) / 'overlay.json'
        for stations, relay, modified in product((1, 2, 4, 8), (False, True), (0., .1)):
            view.write_text(json.dumps(transformed(data, stations, relay, modified, physics)))
            instance = m.load_instance(view)
            for policy in ('batch_racs', 'batch_earliest', 'batch_margin'):
                calls.clear()
                outcome, _ = batch.evaluate(instance, 20, policy, 1.)
                archived = expected.pop((stations, relay, modified, policy))
                for key in ('completed', 'priority_reward', 'urgent_completed'):
                    if int(float(archived[key])) != outcome[key]:
                        raise ValueError(f'Archived mismatch: {stations, relay, modified, policy, key}')
                diagnostics = outcome['batch_diagnostics']
                nonempty = [d for d in diagnostics if d['plans']]
                if len(calls) != len(nonempty):
                    raise ValueError('Expected one solver call per nonempty block')
                logged = iter(calls)
                for row in diagnostics:
                    call = next(logged) if row['plans'] else dict(
                        incumbent=False, objective=None, upper_bound=None, message='No candidates')
                    rows.append(dict(stations=stations, relay=relay, modified=modified,
                                     policy=policy, **row, **call))
        if expected:
            raise ValueError('Not all archived configurations were checked')

    args.out.mkdir(parents=True, exist_ok=False)
    with (args.out / 'overlay_blocks.csv').open('x', newline='') as stream:
        fields = list(dict.fromkeys(k for row in rows for k in row))
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    nonempty = [r for r in rows if r['plans']]
    finite = [float(r['mip_gap']) for r in nonempty
              if r.get('mip_gap') is not None and np.isfinite(r['mip_gap'])]
    summary = dict(total_blocks=len(rows), skipped=len(rows)-len(nonempty),
                   statuses={status: sum(r['status'] == status for r in nonempty)
                             for status in sorted({r['status'] for r in nonempty})},
                   without_incumbent=sum(not r['incumbent'] for r in nonempty),
                   gap_count=len(finite), max_relative_gap=float(max(finite)) if finite else None,
                   archived_configurations_matched=len(rows)//5, scipy=scipy.__version__,
                   python=platform.python_version(),
                   input_sha256={p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                                 for p in (args.overlay, args.physics, args.reference)})
    (args.out / 'overlay_solver_summary.json').write_text(json.dumps(summary, indent=2) + '\n')
    print(json.dumps(summary, indent=2))


if __name__ == '__main__':
    main()
