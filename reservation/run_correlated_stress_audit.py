"""Replay frozen reserve policies under shared-endpoint and misspecified stress.

This is a synthetic robustness audit, not a calibrated field reliability test.
All policies retain the same planned reservations across replay conditions.
"""
import argparse
import csv
from dataclasses import asdict
import json
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor

import numpy as np

import run_matched_booking_budget as base
from run_reserve_sensitivity import evaluate, reserve
from run_uacg_experiment import LEVELS, Uncertainty


MODELS = ('independent', 'shared-endpoint')
DECLARED = ('moderate', 'high')
ACTUAL_MULTIPLIERS = (1.0, 1.25)
BOOTSTRAPS = 10000


def scaled(u, factor):
    return Uncertainty(u.setup_seconds * factor, u.rate_fraction * factor,
                       u.end_loss * factor)


def run_case(job):
    spec, cap, options, choices = job
    index, density, mix = spec
    nominal = base.load_workload(spec)
    rows = []
    for level in DECLARED:
        margins = {
            'racs_u': reserve('q95', LEVELS[level]),
            'profile_fixed': options[choices[level]],
        }
        schedules = {name: base.capped_schedule(nominal, margin, cap)
                     for name, margin in margins.items()}
        for multiplier in ACTUAL_MULTIPLIERS:
            actual = scaled(LEVELS[level], multiplier)
            for model in MODELS:
                trials = base.Trials((base.SEED, 'test', index, level),
                                     base.DRAWS, None, model)
                for name, plans in schedules.items():
                    metrics = evaluate(nominal, plans, trials, actual)
                    rows.append(dict(case=index, density=density, contact_mix=mix,
                                     declared=level, actual_multiplier=multiplier,
                                     dependence=model, method=name, budget_seconds=cap,
                                     **metrics,
                                     on_time_fraction=metrics['delivered']/metrics['offered']))
    return rows


def summarize(rows):
    rng = np.random.default_rng(base.SEED + 19)
    cases = sorted({(r['case'], r['density'], r['contact_mix']) for r in rows})
    samples = []
    for density, mix in base.STRATA:
        ids = [i for i, (_, d, c) in enumerate(cases) if (d, c) == (density, mix)]
        samples.append(rng.choice(ids, (BOOTSTRAPS, len(ids))))
    sample = np.concatenate(samples, axis=1)
    lookup = {(r['case'], r['declared'], r['actual_multiplier'],
               r['dependence'], r['method']): r for r in rows}
    output = []
    for level in DECLARED:
        for multiplier in ACTUAL_MULTIPLIERS:
            for model in MODELS:
                x = np.array([lookup[i, level, multiplier, model, 'racs_u']['on_time_fraction']
                              for i, _, _ in cases])
                y = np.array([lookup[i, level, multiplier, model, 'profile_fixed']['on_time_fraction']
                              for i, _, _ in cases])
                d = x-y
                ci = np.quantile(d[sample].mean(axis=1), (.025, .975))
                output.append(dict(declared=level, actual_multiplier=multiplier,
                                   dependence=model, workloads=len(cases),
                                   racs_u=float(x.mean()), profile_fixed=float(y.mean()),
                                   delta=float(d.mean()), lower95=float(ci[0]),
                                   upper95=float(ci[1]), wins=int(np.sum(d > 1e-9)),
                                   ties=int(np.sum(np.abs(d) <= 1e-9)),
                                   losses=int(np.sum(d < -1e-9))))
    return output


def write_csv(path, rows):
    with path.open('x', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profile-protocol', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--workers', type=int, default=1)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    profile = json.loads(args.profile_protocol.read_text())
    options = tuple(base.Headroom(**r) for r in profile['fixed_grid'])
    choices = profile['selected']['1.0']
    test = [tuple(s) for s in profile['test']]
    caps = profile['base_caps']
    protocol = dict(seed=base.SEED, draws=base.DRAWS, bootstraps=BOOTSTRAPS,
                    test=test, caps=caps, declared=DECLARED,
                    actual_multipliers=ACTUAL_MULTIPLIERS, dependence=MODELS,
                    chosen_profile_fixed={level: asdict(options[choices[level]])
                                          for level in DECLARED},
                    note='Policies are frozen before replay; correlations preserve uniform marginals.')
    (args.out / 'protocol.json').write_text(json.dumps(protocol, indent=2) + '\n')
    jobs = [(spec, caps[f'{spec[1]}_{spec[2]}'], options, choices) for spec in test]
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        rows = []
        for i, batch in enumerate(pool.map(run_case, jobs), 1):
            rows.extend(batch)
            print(f'workload {i}/{len(jobs)}', flush=True)
    write_csv(args.out / 'workload_results.csv', rows)
    write_csv(args.out / 'paired_summary.csv', summarize(rows))


if __name__ == '__main__':
    main()
