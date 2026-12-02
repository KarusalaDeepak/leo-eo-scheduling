"""Turn held-out calibration evidence into manuscript assets and a plain report."""
import json
import os
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
os.environ.setdefault('MPLCONFIGDIR',str(ROOT/'.mpl-cache'))
os.environ.setdefault('MPLBACKEND','Agg')
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd


def camera_ready_comparison_rows(legacy_summary, joint_summary):
    """Keep the fixed-scale equal reference separate from joint selection.

    Completion can coincide across these profiles while capacity occupancy
    differs. Read every joint-row metric from the joint experiment, including
    its machine-dependent runtime; never splice it into the earlier row.
    """
    rows = []
    for label, selection, summary, policy_column, policy in [
        ('RACS equal', 'Equal score', legacy_summary, 'policy', 'equal'),
        ('RACS joint', 'Tuned score', joint_summary, 'method', 'selected_racs'),
    ]:
        def one(stress):
            selected = summary[(summary.stress == stress) & (summary[policy_column] == policy)]
            if len(selected) != 1:
                raise ValueError(f'Expected one {policy}/{stress} summary row, found {len(selected)}.')
            return selected.iloc[0]
        base, joint = one('base'), one('combined')
        def value(row, metric):
            column = metric if policy_column == 'policy' else metric + '_mean'
            return float(row[column])
        rows.append(
            f'{label} & {selection} & {value(base,"completion"):.3f} & '
            f'{value(joint,"completion"):.3f} & {value(joint,"reward"):.3f} & '
            f'{value(joint,"congestion"):.3f} & {value(joint,"fairness"):.3f} & '
            f'{value(joint,"runtime_ms"):.1f} ' + r'\\'
        )
    return '\\newcommand{\\CalibratedComparisonRows}{%\n' + '\n'.join(rows) + '%\n}\n'


def main():
    out=ROOT/'results/weight_calibration'
    frame=pd.read_csv(out/'heldout_results.csv')
    folds=json.loads((out/'fold_weights.json').read_text())
    stats=pd.read_csv(out/'paired_group_statistics.csv')
    summary=pd.read_csv(out/'summary.csv')
    ablation=pd.read_csv(out/'term_ablations.csv')
    keys=list(folds[0]['weights'])
    lines=[]
    # Combine identical displayed vectors, not the independently held-out folds.
    displayed={}
    for fold in folds:
        vector=tuple(f"{fold['weights'][k]:.3f}" for k in keys)
        displayed.setdefault(vector, []).append(str(fold['heldout_satellites']))
    for vector,sizes in displayed.items():
        label=', '.join(sizes)
        if len(sizes)>1:
            label=r'\mbox{'+label+'}'  # Keep grouped fleet sizes on one line.
        lines.append(label+' & '+' & '.join(vector)+r' \\')
    (ROOT/'revision/calibration_rows.tex').write_text('\\newcommand{\\CalibrationRows}{%\n'+'\n'.join(lines)+'%\n}\n')
    joint_summary = pd.read_csv(
        ROOT/'results/parameter_robustness_complete_2026-11-02/outer_method_summary.csv'
    )
    (ROOT/'revision/calibrated_comparison_rows.tex').write_text(
        camera_ready_comparison_rows(summary, joint_summary)
    )
    # Group bootstrap reflects the split unit, not 45 independent deployments.
    fig,axes=plt.subplots(1,2,figsize=(7.1,2.8),layout='constrained')
    reference='reference' if 'reference' in set(frame.policy) else 'default'
    order=[reference,'equal','calibrated','earliest','margin']
    for ax,metric,title in zip(axes,['reward','completion'],['Completed priority','Completed fraction']):
        groups=frame.groupby(['satellites','policy'])[metric].mean().unstack()
        means=[];lower=[];upper=[]
        for name in order:
            values=groups[name].to_numpy();mean=values.mean()
            boot=np.random.default_rng(20261003).choice(values,(10000,len(values)),replace=True).mean(axis=1)
            lo,hi=np.quantile(boot,[.025,.975]);means.append(mean);lower.append(mean-lo);upper.append(hi-mean)
        ax.bar(range(len(order)),means,color=['#8b8b8b','#dc9d39','#197c80','#4e6ca0','#806da5'])
        ax.errorbar(range(len(order)),means,yerr=[lower,upper],fmt='none',ecolor='black',capsize=3)
        ax.set_xticks(range(len(order)),['Legacy ref.','Equal','Calibrated','Earliest','Margin'],rotation=25,ha='right')
        ax.set_ylabel(title);ax.set_ylim(0,1);ax.grid(axis='y',alpha=.2)
    fig.savefig(out/'heldout_calibration.pdf');fig.savefig(out/'heldout_calibration.png',dpi=220);plt.close(fig)
    baseline=frame.groupby('policy')[['completion','reward']].mean()
    removed=ablation.groupby('removed_term')[['completion','reward']].mean()
    for metric in ['completion','reward']:
        removed['delta_'+metric]=removed[metric]-baseline.loc['calibrated',metric]
    removed.to_csv(out/'ablation_summary.csv')
    # Check deterministic metrics against the prior version. Timing is not invariant.
    historical=pd.read_csv(ROOT/'results/reviewer_revision/instance_results.csv')
    checks=[]
    for new,old in [('default','full_racs'),('earliest','full_earliest'),('margin','full_margin')]:
        a=frame[frame.policy==new].set_index(['instance','stress'])
        b=historical[(historical.policy==old)&(historical.seed==0)].set_index(['instance','stress'])
        for metric in ['completion','reward','congestion','fairness']:
            assert np.allclose(a[metric].sort_index(),b[metric].sort_index(),equal_nan=True)
        checks.append(new+': unchanged non-timing metrics')
    report='''WEIGHT CALIBRATION: POST-REVIEW EVIDENCE

Protocol: 33 candidates (normalized inherited weights, equal weights, 31
Dirichlet(1) draws with seed 20261003). Four leave-one-fleet-size-out groups.
All normal/congested/stress variants of the held-out size are excluded from
selection. Optimize mean completed-priority fraction with equal development
group weighting. Exact ties prefer the earlier candidate, with the legacy
reference first. The fixed vector is not an implicit algorithmic default.
No held-out performance feedback changes the search budget or selection rule.

This is a reanalysis of a previously inspected benchmark, not an untouched
external test. Folds share development data and are not independent replications.
Group-bootstrap intervals and signed-rank tests are exploratory, with only four
groups. Holm covers eight comparisons (two metrics, four comparators).
Internal margin mixture/scales are fixed, not calibrated by this experiment.

1980 schedules evaluated: 1485 search, 225 held-out/comparator, 270 drop-one.
All undergo independent constraint validation. Search scores for each group are
cached for computation, but selection explicitly excludes the outer test group.

SELECTED WEIGHTS\n'''+json.dumps(folds,indent=2)
    report+='\n\nCOMBINED STRESS (instance means)\n'+summary[summary.stress=='combined'].to_string(index=False)
    report+='\n\nPAIRED GROUP EVIDENCE (all stress conditions averaged within fleet group)\n'+stats.to_string(index=False)
    report+='\n\nDROP-ONE DIAGNOSTICS (not additional tuning)\n'+removed.to_string()
    report+='\n\nREGRESSION CHECKS\n'+'\n'.join(checks)+'\n'
    (out/'calibration_report.txt').write_text(report)
    print(report)


if __name__=='__main__':main()
