"""Held-out comparison of quantile and equally informed fixed contact reserves.

The fixed policies are selected on development workloads only. All methods
share a candidate generator, selector, booking cap, workloads, and keyed draws.
The cap is an upper bound, not a requirement to book the same number of seconds.
"""
import argparse
import csv
from dataclasses import asdict
import json
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor

import numpy as np

import run_matched_booking_budget as base
from run_reserve_sensitivity import reserve
from run_uacg_experiment import LEVELS


CAP_MULTIPLIERS = (0.75, 1.0, 1.25)
BOOTSTRAPS = 10000
METRICS = ('on_time_fraction', 'reserved_seconds', 'unused_gb')
LEVEL_NAMES = tuple(LEVELS)


def candidate_reserves():
    """Predeclare a compact grid spanning all three declared stress profiles."""
    options = [reserve('none', LEVELS['low']), reserve('fixed', LEVELS['low'])]
    options += [reserve(q, LEVELS[level]) for level in LEVEL_NAMES
                for q in ('q90', 'q95', 'q99')]
    # Include the winner of the earlier high-stress development grid, not its
    # held-out performance. This makes the high-stress comparator competitive.
    prior = json.loads((Path(__file__).parent / 'results/matched_booking_budget_v1/'
                        'frozen_protocol.json').read_text())['fixed_selected']
    options.append(base.Headroom(**{k: prior[k] for k in asdict(base.Headroom())}))
    return tuple(dict.fromkeys(options))


def run_development(job):
    spec, cap_label, cap, options = job
    grid = [(f'fixed_{i:02}', option) for i, option in enumerate(options)]
    rows = base.run_workload(('development', spec, cap,
                              {level: grid for level in LEVEL_NAMES}, LEVEL_NAMES))
    for row in rows:
        row['cap_level'] = cap_label
    return rows


def choose(rows, options, cap_label):
    """Tune a fixed margin per stress and one pooled across all stresses."""
    slice_rows = [r for r in rows if r['cap_level'] == cap_label]
    decisions = {}
    for target in (*LEVEL_NAMES, 'pooled'):
        selected = [r for r in slice_rows if target == 'pooled' or r['level'] == target]
        candidates = []
        for i, option in enumerate(options):
            subset = [r for r in selected if r['method'] == f'fixed_{i:02}']
            candidates.append((float(np.mean([r['on_time_fraction'] for r in subset])),
                               -float(np.mean([r['reserved_seconds'] for r in subset])),
                               -i, i))
        winner = max(candidates)[3]
        decisions[target] = winner
    return decisions


def run_test(job):
    spec, cap_label, cap, options, selected = job
    methods = {}
    for level in LEVEL_NAMES:
        methods[level] = (
            ('racs_u', reserve('q95', LEVELS[level])),
            ('profile_fixed', options[selected[cap_label][level]]),
            ('pooled_fixed', options[selected[cap_label]['pooled']]),
        )
    rows = base.run_workload(('test', spec, cap, methods, LEVEL_NAMES))
    for row in rows:
        row['cap_level'] = cap_label
    return rows


def bootstrap_summary(rows):
    rng = np.random.default_rng(base.SEED + 7)
    output = []
    for cap_level in CAP_MULTIPLIERS:
        for level in LEVEL_NAMES:
            subset = [r for r in rows if r['cap_level'] == cap_level and r['level'] == level]
            lookup = {(r['case'], r['method']): r for r in subset}
            cases = sorted({(r['case'], r['density'], r['contact_mix']) for r in subset})
            # Resample workloads, preserving the four predeclared density/contact strata.
            samples = []
            for density, mix in base.STRATA:
                ids = [i for i, (_, d, c) in enumerate(cases) if (d, c) == (density, mix)]
                samples.append(rng.choice(ids, (BOOTSTRAPS, len(ids))))
            indices = np.concatenate(samples, axis=1)
            for comparator in ('profile_fixed', 'pooled_fixed'):
                for metric in METRICS:
                    proposed = np.array([lookup[case, 'racs_u'][metric] for case, _, _ in cases])
                    reference = np.array([lookup[case, comparator][metric] for case, _, _ in cases])
                    delta = proposed - reference
                    ci = np.quantile(delta[indices].mean(axis=1), (.025, .975))
                    output.append(dict(cap_level=cap_level, level=level, comparator=comparator,
                                       metric=metric, workloads=len(cases),
                                       racs_u=float(proposed.mean()), fixed=float(reference.mean()),
                                       difference=float(delta.mean()), lower95=float(ci[0]),
                                       upper95=float(ci[1]), wins=int(np.sum(delta > 1e-9)),
                                       ties=int(np.sum(np.abs(delta) <= 1e-9)),
                                       losses=int(np.sum(delta < -1e-9))))
    return output


def write_csv(path, rows):
    with path.open('x', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--workers', type=int, default=1)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    options = candidate_reserves()
    prior = json.loads((Path(__file__).parent / 'results/matched_booking_budget_v1/'
                        'frozen_protocol.json').read_text())
    development = base.design(500, 4)
    test = base.design(600, 6)
    assert [list(s) for s in development] == prior['development']
    assert [list(s) for s in test] == prior['test']
    caps = {(density, mix): prior['common_caps_seconds'][f'{density}_{mix}']
            for density, mix in base.STRATA}
    jobs = [(spec, multiplier, round(caps[spec[1:]] * multiplier), options)
            for multiplier in CAP_MULTIPLIERS for spec in development]
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        dev_rows = []
        for i, batch in enumerate(pool.map(run_development, jobs), 1):
            dev_rows.extend(batch)
            print(f'development {i}/{len(jobs)}', flush=True)
        selected = {multiplier: choose(dev_rows, options, multiplier)
                    for multiplier in CAP_MULTIPLIERS}
        # Freeze all choices before constructing or evaluating any held-out case.
        protocol = dict(seed=base.SEED, draws=base.DRAWS, bootstraps=BOOTSTRAPS,
                        cap_multipliers=CAP_MULTIPLIERS, base_caps=caps_to_json(caps),
                        development=development, test=test,
                        stress={k: asdict(v) for k, v in LEVELS.items()},
                        fixed_grid=[asdict(x) for x in options], selected=selected,
                        selector=base.SELECTOR, booking='shared', guard_seconds=10,
                        note='Same maximum cap, not equal realized booking.')
        (args.out / 'frozen_protocol.json').write_text(json.dumps(protocol, indent=2) + '\n')
        write_csv(args.out / 'development_grid.csv', dev_rows)
        jobs = [(spec, multiplier, round(caps[spec[1:]] * multiplier), options, selected)
                for multiplier in CAP_MULTIPLIERS for spec in test]
        test_rows = []
        for i, batch in enumerate(pool.map(run_test, jobs), 1):
            test_rows.extend(batch)
            print(f'held-out {i}/{len(jobs)}', flush=True)
    write_csv(args.out / 'held_out_workloads.csv', test_rows)
    write_csv(args.out / 'paired_summary.csv', bootstrap_summary(test_rows))
    print('Completed profile-informed fixed reserve and booking-budget sweep.', flush=True)


def caps_to_json(caps):
    return {f'{density}_{mix}': value for (density, mix), value in caps.items()}


if __name__ == '__main__':
    main()
