"""Plot legacy completion means and saved paired intervals without refitting."""
import argparse
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd


POLICIES = dict(single_margin='Single margin', full_earliest='Full earliest',
                full_margin='Full margin', full_congestion='Full congestion',
                full_random='Full random', full_learned='Full learned',
                full_racs='RACS reference')
STRESS = dict(base='Base', tight_deadline='Tight deadline',
              reduced_bandwidth='Reduced rate', high_volume='High volume', combined='Combined')


def plot_matched_results(frame, evidence, output):
    if 'instance' in frame:
        # Average seeds within instance first, then give every instance equal weight.
        means = frame.groupby(['stress', 'instance', 'policy']).completion.mean()
        means = means.groupby(['stress', 'policy']).mean()
    else:
        means = frame.set_index(['stress', 'policy']).completion
    joint = evidence[evidence.stress == 'combined'].set_index('comparison')
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    with plt.rc_context({'font.size': 9, 'pdf.fonttype': 42, 'ps.fonttype': 42}):
        fig = plt.figure(figsize=(7.4, 3.2), layout='constrained')
        outer = fig.add_gridspec(1, 2, width_ratios=(1.05, 1), wspace=.16)
        legend = outer[0].subgridspec(2, 1, height_ratios=(1, 4), hspace=.05)
        leg = fig.add_subplot(legend[0])
        leg.axis('off')
        a = fig.add_subplot(legend[1])
        forest = outer[1].subgridspec(2, 1, height_ratios=(1, 3), hspace=.12)
        restricted = fig.add_subplot(forest[0])
        b = fig.add_subplot(forest[1])
        colors = ['#141414', '#0072B2', '#007F64', '#B24800', '#783E86', '#595959', '#A5202C']
        marks = ['x', 's', '^', 'v', 'P', 'D', 'o']
        for j, ((p, label), col, marker) in enumerate(zip(POLICIES.items(), colors, marks)):
            y = np.arange(len(STRESS)) + (j-3)*.12
            a.scatter([100*means.loc[s, p] for s in STRESS], y, s=22, c=col,
                      marker=marker, label=label, linewidths=.8, zorder=3)
        handles, labels = a.get_legend_handles_labels()
        leg.legend(handles, labels, ncol=3, loc='center', frameon=False, fontsize=7.4,
                   handletextpad=.25, columnspacing=.65, borderaxespad=0)
        leg.set_title('(a) Completion across stress conditions', loc='left', weight='bold', fontsize=9)
        a.set(yticks=range(len(STRESS)), yticklabels=list(STRESS.values()), ylim=(4.55, -.55),
              xlabel='Mean completion (%)', xlim=(48, 70), xticks=[50, 55, 60, 65, 70])
        for y in np.arange(.5, 4.5):
            a.axhline(y, color='#e0e0e0', lw=.65)
        comparators = list(POLICIES)[:-1]
        for k, p in enumerate(comparators):
            axis, y = (restricted, 0) if k == 0 else (b, k-1)
            row = joint.loc['full_racs vs ' + p]
            lo, mid, hi = (100*row[c] for c in ('ci_low', 'delta', 'ci_high'))
            axis.errorbar(mid, y, xerr=[[mid-lo], [hi-mid]], fmt='o',
                          color='#202020', capsize=4, markersize=5, lw=1.35)
        restricted.set_title('(b) Combined-stress differences',
                             loc='left', weight='bold', fontsize=9)
        restricted.set(yticks=[0], yticklabels=['Single margin'], ylim=(-.50, .50),
                       xticks=[0, 5, 10, 15], xlim=(-1.2, 17.3))
        b.set(yticks=range(5), yticklabels=[POLICIES[p] for p in comparators[1:]],
              ylim=(4.5, -.5), xticks=[-1, 0, 1, 2, 3], xlim=(-1.2, 3.2),
              xlabel='RACS reference minus comparator (pp)')
        for axis in (a, b, restricted):
            axis.set_axisbelow(True)
            axis.grid(axis='x', color='#dfdfdf', lw=.55)
            axis.tick_params(axis='y', length=0, labelsize=8)
            for side in ('top', 'right', 'left'):
                axis.spines[side].set_visible(False)
        for axis in (b, restricted):
            axis.axvline(0, ls='--', color='#4a4a4a', lw=1)
        for ext in ('pdf', 'png'):
            fig.savefig(output / f'matched_results.{ext}', dpi=300)
        plt.close(fig)


if __name__ == '__main__':
    root = Path(__file__).resolve().parents[1]
    src = root / 'results/reviewer_revision'
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--means', type=Path, default=src/'comparison_summary.csv')
    parser.add_argument('--paired', type=Path, default=src/'paired_statistics.csv')
    parser.add_argument('--output', type=Path, default=root/'revision/figures')
    args = parser.parse_args()
    plot_matched_results(pd.read_csv(args.means), pd.read_csv(args.paired), args.output)
