"""Compare a frozen tuned fixed reserve with RACS-U under identical booking caps."""
import argparse
from concurrent.futures import ProcessPoolExecutor
import csv
from dataclasses import asdict
import hashlib
from itertools import product
import json
from pathlib import Path
import platform

import numpy as np
import scipy

import run_matched_generator
import run_reliability_pilot
import run_reserve_sensitivity
import run_uacg_experiment
from run_matched_generator import Headroom, execution_plan, planning_view
from run_reliability_pilot import CODE, Trials, batch, m
from run_reserve_sensitivity import evaluate, reserve, workload
from run_uacg_experiment import LEVELS, candidates


SEED = 20261205
DRAWS = 500
BOOTSTRAPS = 10000
STRATA = tuple(product((40, 80), ('regular', 'sparse')))
PRIMARY = 'high'
SELECTOR = 'fewest_relays'
PHYSICS = CODE / 'parameters/full_track_physics.json'
METHODS = ('racs_u', 'tuned_fixed', 'old_fixed')
METRICS = ('on_time_fraction', 'reserved_seconds', 'reserved_nominal_gb', 'unused_gb')


def design(offset, repetitions):
    return [(offset + 10*i + j, density, mix)
            for i, (density, mix) in enumerate(STRATA) for j in range(repetitions)]


def fixed_grid():
    return tuple(Headroom(rate, end, setup) for rate, end, setup in product(
        (.10, .14, .16, .18, .20), (.02, .03, .04, .0475, .05), (0, 2, 3, 4)))


def booked_seconds(plan):
    """Link-seconds include setup and count a relay hop and downlink separately."""
    return sum(end-start for _, _, start, end, _, _ in plan.relays + plan.deliveries)


def capped_schedule(nominal, allowance, cap=None):
    view, originals = planning_view(nominal, allowance)
    ledger, plans = m.Ledger(), []
    remaining = cap
    for task in m.ordered_tasks(view):
        if remaining == 0:
            break
        feasible = candidates(view, task, ledger)
        # Filter before ranking: a cheaper candidate can still fit the cap.
        if remaining is not None:
            feasible = [p for p in feasible if booked_seconds(p) <= remaining]
        if not feasible:
            continue
        plan = m.select(feasible, SELECTOR, None, weights=m.REFERENCE_WEIGHTS)
        m.commit(plan, ledger)
        plans.append(plan)
        if remaining is not None:
            remaining -= booked_seconds(plan)
    m.validate_schedule(view, plans)
    physical = [execution_plan(p, originals) for p in plans]
    m.validate_schedule(nominal, physical)
    return physical


def load_workload(spec):
    index, density, mix = spec
    nominal = workload(index, density, mix, json.loads(PHYSICS.read_text()))
    nominal['downlink_guard_seconds'] = 10
    return nominal


def uncapped_seconds(spec):
    plans = capped_schedule(load_workload(spec), reserve('q95', LEVELS[PRIMARY]))
    return sum(map(booked_seconds, plans))


def run_workload(job):
    split, spec, cap, methods, levels = job
    index, density, mix = spec
    nominal = load_workload(spec)
    schedules, rows = {}, []
    for level in levels:
        trials = Trials((SEED, split, index, level), DRAWS, None, 'independent')
        for name, allowance in methods[level]:
            if allowance not in schedules:
                schedules[allowance] = capped_schedule(nominal, allowance, cap)
            row = evaluate(nominal, schedules[allowance], trials, LEVELS[level])
            if row['reserved_seconds'] > cap:
                raise RuntimeError('Booking cap exceeded')
            rows.append(dict(split=split, case=index, density=density, contact_mix=mix,
                             level=level, method=name, budget_seconds=cap, **asdict(allowance),
                             **row, on_time_fraction=row['delivered']/row['offered']))
    return rows


def select_fixed(rows, names):
    stats = []
    for name in names:
        items = [r for r in rows if r['method'] == name]
        stats.append(dict(method=name,
                          **{k: items[0][k] for k in asdict(Headroom())},
                          on_time_fraction=float(np.mean([r['on_time_fraction'] for r in items])),
                          reserved_seconds=float(np.mean([r['reserved_seconds'] for r in items]))))
    # Prefer higher coverage, then smaller booked time, then the declared grid order.
    chosen = max(stats, key=lambda r: (r['on_time_fraction'], -r['reserved_seconds']))
    return chosen, stats


def held_out_summary(rows):
    cases = sorted({(r['case'], r['density'], r['contact_mix']) for r in rows})
    lookup = {(r['level'], r['method'], r['case']): r for r in rows}
    rng = np.random.default_rng(SEED)
    sample_groups = []
    for d, mix in STRATA:
        ids = [i for i, (_, density, contact_mix) in enumerate(cases) if (density, contact_mix) == (d, mix)]
        sample_groups.append(rng.choice(ids, (BOOTSTRAPS, len(ids))))
    sample = np.concatenate(sample_groups, axis=1)
    summary, pair_rows = [], []
    for level in LEVELS:
        arrays = {name: np.array([[lookup[level, name, i][key] for key in METRICS]
                                 for i, _, _ in cases]) for name in METHODS}
        for i, (case, density, mix) in enumerate(cases):
            delta = arrays['racs_u'][i] - arrays['tuned_fixed'][i]
            pair_rows.append(dict(level=level, case=case, density=density, contact_mix=mix,
                                  outcome=outcome(delta[0]),
                                  **{k: float(v) for k, v in zip(METRICS, delta)}))
        for comparator in ('tuned_fixed', 'old_fixed'):
            delta = arrays['racs_u']-arrays[comparator]
            counts = [outcome(x) for x in delta[:, 0]]
            ci = np.quantile(delta[sample].mean(axis=1), (.025, .975), axis=0)
            for j, metric in enumerate(METRICS):
                summary.append(dict(level=level, comparator=comparator, metric=metric,
                                    racs_u=float(arrays['racs_u'][:, j].mean()),
                                    fixed=float(arrays[comparator][:, j].mean()),
                                    difference=float(delta[:, j].mean()),
                                    lower95=float(ci[0, j]), upper95=float(ci[1, j]),
                                    wins=counts.count('win'), ties=counts.count('tie'),
                                    losses=counts.count('loss')))
    return summary, pair_rows


def outcome(delta):
    # Workload scores are draw counts divided by draws and offered requests;
    # the tolerance is below the smallest possible nonzero score difference.
    return 'tie' if abs(delta) < 1e-9 else ('win' if delta > 0 else 'loss')


def write_csv(path, rows):
    with path.open('x', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def source_hashes():
    files = [Path(__file__), PHYSICS, Path(m.__file__), Path(batch.__file__),
             CODE/'scripts/run_full_track_regime_sweep.py', CODE/'scripts/parameter_registry.py',
             *(Path(module.__file__) for module in (
                 run_reserve_sensitivity, run_uacg_experiment,
                 run_matched_generator, run_reliability_pilot))]
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in files}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', required=True, type=Path)
    parser.add_argument('--workers', type=int, default=1)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    development = design(500, 4)
    test = design(600, 6)
    names = [f'fixed_{i:03}' for i in range(len(fixed_grid()))]
    grid = list(zip(names, fixed_grid()))
    assert reserve('q95', LEVELS[PRIMARY]) in fixed_grid()
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        raw = list(pool.map(uncapped_seconds, development))
        caps = {stratum: round(float(np.mean([s for spec, s in zip(development, raw)
                                             if spec[1:] == stratum]))) for stratum in STRATA}
        print(f'Frozen booking caps from development workloads: {caps}', flush=True)
        jobs = [( 'development', spec, caps[spec[1:]], {PRIMARY: grid}, (PRIMARY,))
                for spec in development]
        dev_rows = []
        for spec, rows in zip(development, pool.map(run_workload, jobs)):
            dev_rows.extend(rows)
            print(f'Development {spec[0]} complete', flush=True)
        chosen, scores = select_fixed(dev_rows, names)
        fixed = Headroom(**{k: chosen[k] for k in asdict(Headroom())})
        manifest = dict(seed=SEED, draws=DRAWS, bootstraps=BOOTSTRAPS, primary_stress=PRIMARY,
                        selector=SELECTOR, booking='shared', development=development, test=test,
                        stress={name: asdict(u) for name, u in LEVELS.items()},
                        development_uncapped_q95_seconds=dict(zip((r[0] for r in development), raw)),
                        common_caps_seconds={f'{d}_{mix}': caps[d, mix] for d, mix in STRATA},
                        fixed_selected=chosen, racs_u={k: asdict(reserve('q95', v)) for k, v in LEVELS.items()},
                        source_sha256=source_hashes(),
                        versions=dict(python=platform.python_version(), numpy=np.__version__, scipy=scipy.__version__))
        # Persist the decision before any test workload is constructed.
        (args.out/'frozen_protocol.json').write_text(json.dumps(manifest, indent=2)+'\n')
        write_csv(args.out/'development_grid_summary.csv', scores)
        write_csv(args.out/'development_workloads.csv', dev_rows)
        print(f'Frozen fixed reserve: {chosen}', flush=True)
        methods = {level: (('racs_u', reserve('q95', u)), ('tuned_fixed', fixed),
                           ('old_fixed', reserve('fixed', u))) for level, u in LEVELS.items()}
        jobs = [('test', spec, caps[spec[1:]], methods, tuple(LEVELS)) for spec in test]
        held_out = [row for rows in pool.map(run_workload, jobs) for row in rows]
    summary, pairs = held_out_summary(held_out)
    write_csv(args.out/'held_out_workloads.csv', held_out)
    write_csv(args.out/'held_out_summary.csv', summary)
    write_csv(args.out/'held_out_pairs.csv', pairs)


if __name__ == '__main__':
    main()
