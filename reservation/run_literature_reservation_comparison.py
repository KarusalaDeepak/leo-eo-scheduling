"""Matched generic nominal MILP and static rate-only ablation, not paper replicas."""
import argparse
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import platform
from time import perf_counter

import numpy as np
import scipy
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import lil_matrix

import run_matched_booking_budget as frozen
from run_matched_generator import Headroom, execution_plan, planning_view

CODE = frozen.CODE
ARCHIVE = CODE / 'reservation/results/matched_booking_budget_v1'
RATES = (.10, .14, .16, .18, .20)
FIXED = Headroom(.16, .04, 4)
METHODS = ('racs_u', 'tuned_fixed', 'no_reserve', 'nominal_milp', 'rate_only')
METRICS = (*frozen.METRICS, 'admitted', 'delivered_priority')
TIME_LIMIT = 60.


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def source_hashes():
    return {**frozen.source_hashes(), Path(__file__).name: sha256(Path(__file__)),
            'test_literature_reservation_comparison.py':
                sha256(Path(__file__).with_name('test_literature_reservation_comparison.py'))}


def read_frozen(archive=ARCHIVE):
    protocol = json.loads((archive / 'frozen_protocol.json').read_text())
    expected = dict(seed=frozen.SEED, draws=500, bootstraps=frozen.BOOTSTRAPS,
                    primary_stress='high', selector='fewest_relays', booking='shared',
                    development=[list(x) for x in frozen.design(500, 4)],
                    test=[list(x) for x in frozen.design(600, 6)],
                    stress={k: asdict(v) for k, v in frozen.LEVELS.items()},
                    common_caps_seconds={'40_regular': 1700, '40_sparse': 1169,
                                         '80_regular': 2782, '80_sparse': 2422},
                    racs_u={k: asdict(frozen.reserve('q95', v))
                            for k, v in frozen.LEVELS.items()})
    for key, value in expected.items():
        if protocol[key] != value:
            raise ValueError(f'Frozen configuration mismatch: {key}')
    if any(protocol['fixed_selected'][k] != v for k, v in asdict(FIXED).items()):
        raise ValueError('Historical fixed selection mismatch')
    return protocol


def nominal_milp(nominal, cap, time_limit=TIME_LIMIT):
    """One full-workload binary solve over the shared templates on an empty ledger."""
    started = perf_counter()
    view, originals = planning_view(nominal, Headroom(0, 0, 0))
    tasks = frozen.m.ordered_tasks(view)
    plans, by_task = [], defaultdict(list)
    for task in tasks:
        # Same six-template generator with direct/fallback/forced-one-hop views
        # as the sequential comparators; never truncate the 40/80 request list.
        for plan in frozen.candidates(view, task, frozen.m.Ledger()):
            by_task[task['id']].append(len(plans))
            plans.append(plan)
    info = dict(workload_tasks=len(tasks), candidate_plans=len(plans),
                tasks_with_candidates=len(by_task), solver_status=None,
                solver_message='no candidates; solver not called', solver_success=False,
                solver_runtime_ms=0., mip_gap=None, mip_dual_bound=None,
                mip_node_count=None, nominal_priority=0.)
    if not plans:
        info['planning_ms'] = (perf_counter()-started)*1000
        return [], info
    constraints = [({i: 1. for i in ids}, -np.inf, 1.) for ids in by_task.values()]
    resources = defaultdict(list)
    for i, plan in enumerate(plans):
        for key, begin, end in plan.reservations:
            resources[key].append((i, begin, end))
    for rows in resources.values():
        for clique in frozen.batch._cliques(rows):
            constraints.append(({i: 1. for i in clique}, -np.inf, 1.))
    for sat, capacity in view['storage'].items():
        events = defaultdict(list)
        for i, plan in enumerate(plans):
            for event_sat, time, amount in plan.events:
                if event_sat == sat:
                    events[time].append((i, amount))
        cumulative = defaultdict(float)
        for time in sorted(events):
            for i, amount in events[time]:
                cumulative[i] += amount
            constraints.append((dict(cumulative), 0., capacity))
    constraints.append(({i: frozen.booked_seconds(p) for i, p in enumerate(plans)},
                        -np.inf, cap))
    matrix = lil_matrix((len(constraints), len(plans)))
    for row, (coefficients, _, _) in enumerate(constraints):
        for col, value in coefficients.items():
            matrix[row, col] = value
    priority = {t['id']: t['priority'] for t in tasks}
    objective = np.array([priority[p.task_id] for p in plans], dtype=float)
    solve_start = perf_counter()
    result = milp(-objective, integrality=np.ones(len(plans)), bounds=Bounds(0, 1),
                  constraints=LinearConstraint(matrix.tocsr(),
                                               [r[1] for r in constraints],
                                               [r[2] for r in constraints]),
                  options={'time_limit': time_limit, 'mip_rel_gap': 0.})
    info.update(solver_status=int(result.status), solver_message=str(result.message),
                solver_success=bool(result.success),
                solver_runtime_ms=1000*(perf_counter()-solve_start))
    for key in ('mip_gap', 'mip_dual_bound', 'mip_node_count'):
        value = getattr(result, key, None)
        info[key] = float(value) if value is not None and np.isfinite(value) else None
    if result.x is None:
        raise RuntimeError(f'No MILP incumbent: {info}')
    if np.max(np.abs(result.x-np.round(result.x))) > 1e-6:
        raise RuntimeError('Nonintegral MILP incumbent')
    selected = [p for p, x in zip(plans, result.x) if x > .5]
    frozen.m.validate_schedule(view, selected)
    physical = [execution_plan(p, originals) for p in selected]
    frozen.m.validate_schedule(nominal, physical)
    if sum(map(frozen.booked_seconds, physical)) > cap + 1e-7:
        raise RuntimeError('MILP cap exceeded')
    info.update(nominal_priority=float(sum(priority[p.task_id] for p in selected)),
                planning_ms=1000*(perf_counter()-started))
    return physical, info


def run_case(job):
    split, spec, cap, methods, levels, time_limit = job
    nominal = frozen.load_workload(spec)
    schedules, rows = {}, []
    for level in levels:
        trials = frozen.Trials((frozen.SEED, split, spec[0], level),
                               frozen.DRAWS, None, 'independent')
        for name, allowance_dict in methods[level]:
            allowance = Headroom(**allowance_dict)
            key = 'milp' if name == 'nominal_milp' else allowance
            if key not in schedules:
                if name == 'nominal_milp':
                    schedules[key] = nominal_milp(nominal, cap, time_limit)
                else:
                    start = perf_counter()
                    plans = frozen.capped_schedule(nominal, allowance, cap)
                    schedules[key] = plans, dict(planning_ms=1000*(perf_counter()-start))
            plans, info = schedules[key]
            result = frozen.evaluate(nominal, plans, trials, frozen.LEVELS[level])
            if result['reserved_seconds'] > cap + 1e-7:
                raise RuntimeError('Shared cap exceeded')
            priority = {t['id']: t['priority'] for t in nominal['tasks']}
            points = sum(float(frozen.run_reserve_sensitivity.execute_plan(
                nominal, p, trials, frozen.LEVELS[level])[0].mean()) * priority[p.task_id]
                         for p in plans)
            rows.append(dict(split=split, case=spec[0], density=spec[1], contact_mix=spec[2],
                             level=level, method=name, budget_seconds=cap, **asdict(allowance),
                             **result, on_time_fraction=result['delivered']/result['offered'],
                             delivered_priority=points, **info))
    return rows


def select_rate(rows):
    if any(r['split'] != 'development' or r['level'] != frozen.PRIMARY for r in rows):
        raise ValueError('Rate tuning requires development-only primary-stress rows')
    expected = {s[0] for s in frozen.design(500, 4)}
    for i, rate in enumerate(RATES):
        items = [r for r in rows if r['method'] == f'rate_{i}']
        if len(items) != 16 or {r['case'] for r in items} != expected:
            raise ValueError('Incomplete development grid')
        if any((r['rate_loss'], r['end_loss'], r['setup_seconds']) != (rate, 0, 0)
               for r in items):
            raise ValueError('Rate-only must have zero setup and end allowances')
    return frozen.select_fixed(rows, [f'rate_{i}' for i in range(len(RATES))])


def paired_summary(rows):
    cases = sorted({(r['case'], r['density'], r['contact_mix']) for r in rows})
    lookup = {(r['level'], r['method'], r['case']): r for r in rows}
    rng = np.random.default_rng(frozen.SEED)
    sample = np.concatenate([rng.choice(
        [i for i, (_, d, c) in enumerate(cases) if (d, c) == stratum],
        (frozen.BOOTSTRAPS, 6)) for stratum in frozen.STRATA], axis=1)
    summaries, pairs = [], []
    for level in frozen.LEVELS:
        arrays = {name: np.array([[lookup[level, name, case][k] for k in METRICS]
                                 for case, _, _ in cases]) for name in METHODS}
        for comparator in METHODS[1:]:
            delta = arrays['racs_u'] - arrays[comparator]
            ci = np.quantile(delta[sample].mean(axis=1), (.025, .975), axis=0)
            counts = [frozen.outcome(x) for x in delta[:, 0]]
            for i, (case, density, mix) in enumerate(cases):
                pairs.append(dict(level=level, comparator=comparator, case=case,
                                  density=density, contact_mix=mix, outcome=counts[i],
                                  **{k: float(v) for k, v in zip(METRICS, delta[i])}))
            for j, metric in enumerate(METRICS):
                summaries.append(dict(level=level, comparator=comparator, metric=metric,
                                      racs_u=float(arrays['racs_u'][:, j].mean()),
                                      comparator_mean=float(arrays[comparator][:, j].mean()),
                                      difference=float(delta[:, j].mean()), lower95=float(ci[0, j]),
                                      upper95=float(ci[1, j]), wins=counts.count('win'),
                                      ties=counts.count('tie'), losses=counts.count('loss')))
    return summaries, pairs


def replay_check(rows, archive=ARCHIVE):
    import csv
    old = list(csv.DictReader((archive/'held_out_workloads.csv').open()))
    lookup = {(r['level'], r['method'], r['case']): r for r in old}
    differences, checked = [], 0
    for row in rows:
        if row['method'] not in ('racs_u', 'tuned_fixed'):
            continue
        previous = lookup[row['level'], row['method'], str(row['case'])]
        checked += 1
        for key in ('offered', 'admitted', 'delivered', *frozen.METRICS,
                    'usable_gb', 'utilized_gb'):
            delta = row[key]-float(previous[key])
            if delta != 0:
                differences.append(dict(case=row['case'], level=row['level'], method=row['method'],
                                        metric=key, archived=float(previous[key]),
                                        current=row[key], difference=delta))
    return dict(rows_checked=checked, exact_match=not differences, differences=differences)


def supplement_audit(reference_source_dir=None):
    if reference_source_dir is None:
        return {}
    records = {}
    paths = [(Path(frozen.m.__file__), reference_source_dir/'Code_and_Manuscript/scripts/matched_scheduler.py')]
    paths += [(Path(module.__file__), reference_source_dir/'Reliability_Pilot'/Path(module.__file__).name)
              for module in (frozen, frozen.run_matched_generator, frozen.run_reliability_pilot,
                             frozen.run_reserve_sensitivity, frozen.run_uacg_experiment)]
    for current, archived in paths:
        if not archived.exists():
            records[current.name] = dict(available=False)
            continue
        a, b = current.read_text(), archived.read_text()
        normalized = b.replace("CODE = ROOT / 'Code_and_Manuscript'", 'CODE = ROOT')
        records[current.name] = dict(available=True, current_sha256=sha256(current),
                                    supplement_sha256=sha256(archived), identical=a == b,
                                    equal_after_path_and_trailing_whitespace=a.rstrip() == normalized.rstrip())
    return records


def save_json(path, value):
    with path.open('x') as stream:
        json.dump(value, stream, indent=2, allow_nan=False)
        stream.write('\n')


def write_rows(path, rows):
    # Solver diagnostics are intentionally blank for nonsolver methods.
    keys = list(dict.fromkeys(k for row in rows for k in row))
    frozen.write_csv(path, [{k: row.get(k) for k in keys} for row in rows])


def portable_command(workers):
    return ('python reservation/run_literature_reservation_comparison.py '
            f'--workers {workers} --out <fresh-output>')


def solver_diagnostics(rows):
    keys = ('case', 'density', 'contact_mix', 'workload_tasks', 'candidate_plans',
            'tasks_with_candidates', 'solver_status', 'solver_message', 'solver_success',
            'solver_runtime_ms', 'planning_ms', 'mip_gap', 'mip_dual_bound',
            'mip_node_count', 'nominal_priority', 'budget_seconds', 'reserved_seconds')
    # The nominal schedule is reused at each stress: count each actual solve once.
    return [{k: row[k] for k in keys} for row in rows
            if row['method'] == 'nominal_milp' and row['level'] == 'low']


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True,
                        help='A fresh output directory; files are written directly here')
    parser.add_argument('--workers', type=int, default=4)
    parser.add_argument('--reference-source-dir', type=Path,
                        help='Optional reservations supplement root; path is not persisted')
    args = parser.parse_args()
    protocol = read_frozen()
    args.out.mkdir(parents=True, exist_ok=False)
    hashes = source_hashes()
    manifest = dict(protocol_version=1, frozen_at_utc=datetime.now(timezone.utc).isoformat(),
                    frozen_configuration=protocol,
                    fixed_policy_provenance='historical development selection; grid not rerun',
                    historical_hash_mismatches={k: dict(current=v, historical=protocol['source_sha256'].get(k))
                        for k, v in frozen.source_hashes().items()
                        if protocol['source_sha256'].get(k) != v},
                    source_sha256=hashes, supplement_comparison=supplement_audit(args.reference_source_dir),
                    archive_sha256={p.name: sha256(p) for p in ARCHIVE.glob('*') if p.is_file()},
                    methods=METHODS, rate_grid=RATES, rate_selection='development high coverage, then less booking, then grid order',
                    nominal_headroom=asdict(Headroom(0, 0, 0)),
                    nominal_milp=dict(label='generic restricted-plan nominal MILP; not Levinson reimplementation',
                                      scope='all 40/80 tasks in one solve', time_limit_seconds=TIME_LIMIT,
                                      mip_rel_gap=0., objective='maximize admitted nominal priority; no tie perturbation',
                                      pool='shared six templates in direct/fallback/forced-one-hop views, deduplicated, empty ledger',
                                      constraints='one plan per task, resource overlap cliques, cumulative storage, shared booking cap',
                                      limitation='fixed empty-ledger slots may disadvantage MILP; not universal optimum'),
                    rate_only_label='static development-tuned rate-only ablation; not Chi RHRS',
                    trials_key='(20261205, split, case, level)', draws=500,
                    bootstrap='10000 paired workload resamples, six per stratum, seed 20261205; pointwise 95% percentile CI',
                    versions=dict(python=platform.python_version(), numpy=np.__version__, scipy=scipy.__version__),
                    command=portable_command(args.workers))
    save_json(args.out/'preregistered_protocol.json', manifest)
    cap = lambda spec: protocol['common_caps_seconds'][f'{spec[1]}_{spec[2]}']
    grid = [(f'rate_{i}', asdict(Headroom(rate, 0, 0))) for i, rate in enumerate(RATES)]
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        jobs = [('development', s, cap(s), {'high': grid}, ('high',), TIME_LIMIT)
                for s in protocol['development']]
        development = []
        for spec, rows in zip(protocol['development'], pool.map(run_case, jobs)):
            development.extend(rows)
            print(f'Development {spec[0]} complete', flush=True)
        chosen, scores = select_rate(development)
        rate = Headroom(**{k: chosen[k] for k in asdict(Headroom())})
        write_rows(args.out/'development_workloads.csv', development)
        write_rows(args.out/'development_rate_summary.csv', scores)
        manifest.update(rate_selected=chosen, selection_frozen_at_utc=datetime.now(timezone.utc).isoformat())
        save_json(args.out/'frozen_protocol.json', manifest)
        print(f'Rate-only frozen before held-out evaluation: {chosen}', flush=True)
        methods = {level: [(name, asdict(allowance)) for name, allowance in zip(
            METHODS, (frozen.reserve('q95', u), FIXED, Headroom(0, 0, 0), Headroom(0, 0, 0), rate))]
                   for level, u in frozen.LEVELS.items()}
        jobs = [('test', s, cap(s), methods, tuple(frozen.LEVELS), TIME_LIMIT)
                for s in protocol['test']]
        held_out = []
        for spec, rows in zip(protocol['test'], pool.map(run_case, jobs)):
            held_out.extend(rows)
            print(f'Held-out {spec[0]} complete', flush=True)
    if source_hashes() != hashes:
        raise RuntimeError('Sources changed during evaluation')
    write_rows(args.out/'held_out_workloads.csv', held_out)
    summary, pairs = paired_summary(held_out)
    write_rows(args.out/'held_out_summary.csv', summary)
    write_rows(args.out/'held_out_pairs.csv', pairs)
    write_rows(args.out/'solver_diagnostics.csv', solver_diagnostics(held_out))
    replay = replay_check(held_out)
    save_json(args.out/'archive_replay_check.json', replay)
    save_json(args.out/'completion.json', dict(completed_at_utc=datetime.now(timezone.utc).isoformat(),
              source_hashes_unchanged=True, archive_replay_exact=replay['exact_match'],
              output_sha256={p.name: sha256(p) for p in args.out.iterdir() if p.is_file()}))
    print(f'Complete; archived replay exact: {replay["exact_match"]}', flush=True)


if __name__ == '__main__':
    main()
