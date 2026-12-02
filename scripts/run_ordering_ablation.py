"""Measure request-order sensitivity without changing RACS plan selection.

The ablation holds the candidate generator, RACS weights, physical feasibility
filter, and random seed fixed. Only the order in which requests reserve shared
resources changes. Results should not be pooled with the nine-scenario paper
results unless the original raw scenario files are rerun with this script.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

import pandas as pd

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import matched_scheduler as m
import rolling_horizon_batch_scheduler as batch


ORDERS = ('lifetime', 'priority', 'deadline', 'volume')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--dataset-dir', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path,
                        default=Path('results/ordering_ablation'))
    parser.add_argument('--physics', action='store_true',
                        help='Apply the deterministic physics feasibility filter.')
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    for path in sorted(args.dataset_dir.glob('*.json')):
        instance = m.load_instance(path)
        for order in ORDERS:
            row, _ = m.evaluate(
                instance,
                policy='racs',
                weights=m.REFERENCE_WEIGHTS,
                plan_filter=batch.physics_feasible if args.physics else None,
                order=order,
            )
            row['source'] = path.name
            rows.append(row)
    if not rows:
        raise SystemExit(f'No JSON scenarios found in {args.dataset_dir}')
    frame = pd.DataFrame(rows)
    frame.to_csv(args.output_dir / 'request_order_results.csv', index=False)
    summary = (frame.groupby('request_order', as_index=False)
               [['completion', 'reward', 'miss', 'fairness', 'runtime_ms']]
               .mean())
    summary.to_csv(args.output_dir / 'request_order_summary.csv', index=False)
    print(summary.to_string(index=False))


if __name__ == '__main__':
    main()
