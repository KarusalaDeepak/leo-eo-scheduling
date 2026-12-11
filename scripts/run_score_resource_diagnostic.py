"""Fixed-state score-term and resource-consumption diagnostic for RACS.

The primary comparison uses the same candidate pool and ledger before each
reference decision. A separate sequential replay measures downstream effects;
the two analyses must not be conflated.
"""
import argparse
import csv
import json
from pathlib import Path
import sys
import tempfile

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import matched_scheduler as m
import rolling_horizon_batch_scheduler as batch
from run_full_track_regime_sweep import transformed


PENALTY_PER_100_LINK_SECONDS = 0.1
TERMS = ('margin', 'spread', 'congestion', 'risk', 'relay', 'delay',
         'booked_link_seconds', 'unused_nominal_gb')


def features(plan):
    return dict(margin=plan.margin, spread=plan.spread,
                congestion=plan.congestion, risk=plan.risk,
                relay=float(len(plan.relays)), delay=plan.delay,
                booked_link_seconds=sum(e-b for _, _, b, e, _, _ in
                                        plan.relays + plan.deliveries),
                unused_nominal_gb=max(0., plan.capacity-plan.volume))


def choice(plans, penalized, penalty_per_100=PENALTY_PER_100_LINK_SECONDS):
    def value(plan):
        penalty = (penalty_per_100 *
                   features(plan)['booked_link_seconds']/100) if penalized else 0.
        return m.score(plan, m.REFERENCE_WEIGHTS)-penalty, -plan.completion, plan.variant
    return max(plans, key=value)


def signature(plan):
    return (tuple(plan.observations), tuple(plan.deliveries), tuple(plan.relays))


def run(instance, penalized=False, collect=False,
        penalty_per_100=PENALTY_PER_100_LINK_SECONDS):
    ledger, accepted, records = m.Ledger(), [], []
    task_map = {task['id']: task for task in instance['tasks']}
    for task in m.ordered_tasks(instance):
        plans = [p for p in m.candidate_plans(instance, task, ledger)
                 if batch.physics_feasible(instance, p)]
        if not plans:
            continue
        selected = choice(plans, penalized, penalty_per_100)
        if collect:
            alternative = choice(plans, True, penalty_per_100)
            earliest = m.select(plans, 'earliest', None)
            fewest = m.select(plans, 'fewest_relays', None)
            for candidate in plans:
                records.append(dict(task=task['id'], pool_size=len(plans),
                                    selected=int(signature(candidate) == signature(selected)),
                                    penalty_selected=int(signature(candidate) == signature(alternative)),
                                    earliest_selected=int(signature(candidate) == signature(earliest)),
                                    fewest_selected=int(signature(candidate) == signature(fewest)),
                                    **features(candidate)))
        m.commit(selected, ledger)
        accepted.append(selected)
    m.validate_schedule(instance, accepted)
    return dict(completed=len(accepted),
                priority=sum(task_map[p.task_id]['priority'] for p in accepted),
                relayed=sum(bool(p.relays) for p in accepted),
                booked_link_seconds=sum(features(p)['booked_link_seconds'] for p in accepted),
                selected={p.task_id: signature(p) for p in accepted}), records


def write_csv(path, rows):
    with path.open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-root', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--payload-gb', type=float, default=.01)
    parser.add_argument('--penalty-per-100', type=float,
                        default=PENALTY_PER_100_LINK_SECONDS)
    args = parser.parse_args()
    if args.payload_gb <= 0:
        parser.error('--payload-gb must be positive')
    if args.penalty_per_100 < 0:
        parser.error('--penalty-per-100 must be nonnegative')
    args.output.mkdir(parents=True, exist_ok=False)
    physics = json.loads((ROOT / 'parameters/full_track_physics.json').read_text())
    sample_rows, outcome_rows = [], []
    for case in ('three', 'twenty'):
        raw = json.loads((args.data_root / case / 'geometry.json').read_text())
        for profile in (0., .10):
            for isl in (False, True):
                view = transformed(raw, 1, isl, profile, physics)
                with tempfile.TemporaryDirectory() as tmp:
                    path = Path(tmp) / 'instance.json'
                    path.write_text(json.dumps(view))
                    instance = m.load_instance(path)
                instance['downlink_guard_seconds'] = 10
                for task in instance['tasks']:
                    for atom in task['atoms']:
                        atom['volume'] = args.payload_gb
                baseline, samples = run(instance, collect=True,
                                        penalty_per_100=args.penalty_per_100)
                penalized, _ = run(instance, penalized=True,
                                   penalty_per_100=args.penalty_per_100)
                key = dict(case=case, profile=profile, isl=int(isl))
                sample_rows.extend(dict(**key, **row) for row in samples)
                common = baseline['selected'].keys() & penalized['selected'].keys()
                outcome_rows.append(dict(**key, reference_completed=baseline['completed'],
                    penalized_completed=penalized['completed'],
                    reference_priority=baseline['priority'], penalized_priority=penalized['priority'],
                    reference_relayed=baseline['relayed'], penalized_relayed=penalized['relayed'],
                    reference_link_seconds=baseline['booked_link_seconds'],
                    penalized_link_seconds=penalized['booked_link_seconds'],
                    changed_common_plans=sum(baseline['selected'][i] != penalized['selected'][i]
                                             for i in common),
                    gained_requests=len(penalized['selected'].keys()-baseline['selected'].keys()),
                    lost_requests=len(baseline['selected'].keys()-penalized['selected'].keys())))
                print(f'{case} profile={profile} isl={isl} done', flush=True)
    write_csv(args.output / 'candidate_terms.csv', sample_rows)
    write_csv(args.output / 'sequential_outcomes.csv', outcome_rows)
    summary = []
    for term in TERMS:
        values = np.array([r[term] for r in sample_rows], dtype=float)
        varying = {}
        pools = {}
        for row in sample_rows:
            pools.setdefault((row['case'],row['profile'],row['isl'],row['task']), []).append(row)
        multi = [p for p in pools.values() if len(p)>1]
        varying['multi_candidate_pools'] = len(multi)
        varying['pools_with_variation'] = sum(np.ptp([r[term] for r in p])>1e-9 for p in multi)
        summary.append(dict(term=term, candidate_count=len(values), mean=float(values.mean()),
                            std=float(values.std()), min=float(values.min()),
                            max=float(values.max()), **varying))
    write_csv(args.output / 'term_variation.csv', summary)
    pools = {}
    for row in sample_rows:
        pools.setdefault((row['case'],row['profile'],row['isl'],row['task']), []).append(row)
    same_state = []
    for name in ('earliest_selected', 'fewest_selected', 'penalty_selected'):
        multi = [pool for pool in pools.values() if len(pool)>1]
        changed = sum(any(row[name] != row['selected'] for row in pool) for pool in multi)
        same_state.append(dict(selector=name, multi_candidate_states=len(multi),
                               different_choices=changed,
                               same_choices=len(multi)-changed))
    write_csv(args.output / 'fixed_state_rankings.csv', same_state)
    matrix = np.array([[r[t] for t in TERMS] for r in sample_rows], dtype=float)
    correlations = []
    for i, first in enumerate(TERMS):
        for j, second in enumerate(TERMS):
            if j <= i:
                continue
            x,y = matrix[:,i],matrix[:,j]
            value = float(np.corrcoef(x,y)[0,1]) if np.std(x)>1e-12 and np.std(y)>1e-12 else None
            correlations.append(dict(first=first,second=second,correlation=value))
    write_csv(args.output / 'term_correlations.csv', correlations)
    (args.output / 'protocol.json').write_text(json.dumps(dict(
        cases=('three','twenty'), profiles=(0.,.10), isl=(False,True),
        mode='shared-pass, 10-second setup', payload_gb=args.payload_gb,
        penalty_per_100_link_seconds=args.penalty_per_100,
        warning='Two source geometries with repeated transformations, not independent deployments.'),
        indent=2)+'\n')


if __name__ == '__main__':
    main()
