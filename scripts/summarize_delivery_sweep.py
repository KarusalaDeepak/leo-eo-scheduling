"""Render journal tables from measured rows, retaining every condition in the CSV."""
import argparse
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--results',type=Path,default=ROOT/'results/journal_validation/delivery_sweep.csv')
    parser.add_argument('--out',type=Path,default=ROOT/'full_track')
    args = parser.parse_args()
    df = pd.read_csv(args.results)
    keys=['case','profile','isl','payload_gb','guard_s','mode','policy']
    assert len(df)==608 and not df.duplicated(keys).any() and (df.completed<=df.bound).all()
    rows=[]
    for case in ('three','twenty'):
        for gb in sorted(df.payload_gb.unique()):
            d=df[(df['case']==case)&(df.payload_gb==gb)&(df.guard_s==10)]
            def pair(mode,policy):
                v=d[(d['mode']==mode)&(d.policy==policy)].groupby('isl').completed.mean()
                return f'{v[0]:g}/{v[1]:g}'
            rows.append(' & '.join([{'three':'3','twenty':'20'}[case], f'{gb:g}',
                 pair('exclusive','racs'),pair('shared','racs'),pair('shared','batch'),
                 pair('shared','expanded')])+r'\\')
    (args.out/'sweep_rows.tex').write_text(r'\newcommand{\sweepRows}{%'+'\n'+'\n'.join(rows)+'}%\n')
    p=df[(df['case']=='three')&(df['mode']=='shared')&(df.policy=='racs')]
    guard=p.groupby(['payload_gb','guard_s','isl']).completed.mean().unstack()
    rows=[]
    for gb in sorted(p.payload_gb.unique()):
        vals=[f'{v[0]:g}/{v[1]:g}' for _,v in guard.loc[gb].iterrows()]
        rows.append(' & '.join([f'{gb:g}',*vals])+r'\\')
    (args.out/'guard_rows.tex').write_text(r'\newcommand{\guardRows}{%'+'\n'+'\n'.join(rows)+'}%\n')


if __name__=='__main__':
    main()
