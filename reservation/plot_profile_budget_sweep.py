"""Make readable booking-budget and paired-difference figures from held-out CSVs."""
import argparse
import csv
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt


LEVELS = ('low', 'moderate', 'high')


def load(path):
    return {(float(row['cap_level']), row['level']): row for row in csv.DictReader(path.open())
            if row['comparator'] == 'profile_fixed' and row['metric'] == 'on_time_fraction'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--summary', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    data = load(args.summary)
    caps = sorted({x for x, _ in data})
    fig, axes = plt.subplots(1, 2, figsize=(10.3, 3.6), constrained_layout=True)
    colors = dict(low='#1e6582', moderate='#bd6e26', high='#456f45')
    for level in LEVELS:
        rows = [data[c, level] for c in caps]
        color = colors[level]
        axes[0].plot(caps, [100*float(r['racs_u']) for r in rows], marker='o',
                     color=color, label=f'{level}: RACS-U')
        axes[0].plot(caps, [100*float(r['fixed']) for r in rows], marker='s',
                     linestyle='--', color=color, label=f'{level}: tuned fixed')
        delta = [100*float(r['difference']) for r in rows]
        low = [100*(float(r['difference'])-float(r['lower95'])) for r in rows]
        high = [100*(float(r['upper95'])-float(r['difference'])) for r in rows]
        axes[1].errorbar(caps, delta, yerr=[low, high], marker='o', capsize=3,
                         color=color, label=level)
    axes[0].set(xlabel='Booking cap / reference cap', ylabel='On-time delivery (% of offered requests)',
                title='Held-out delivery versus booking limit')
    axes[1].axhline(0, color='#5b5b5b', lw=0.9, linestyle=':')
    axes[1].set(xlabel='Booking cap / reference cap',
                ylabel='RACS-U minus tuned fixed (percentage points)',
                title='Paired difference with 95% bootstrap interval')
    for ax in axes:
        ax.set_xticks(caps, [f'{cap:.2f}x' for cap in caps])
        ax.grid(alpha=.2)
    axes[0].legend(loc='upper center', bbox_to_anchor=(.5, -.25), ncol=3,
                   frameon=False, fontsize=8)
    axes[1].legend(loc='upper center', bbox_to_anchor=(.5, -.25), ncol=3,
                   frameon=False, fontsize=8)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(args.out, dpi=220, bbox_inches='tight', pad_inches=.15)
    plt.close(fig)


if __name__ == '__main__':
    main()
