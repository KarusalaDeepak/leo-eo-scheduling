"""Generate the manuscript comparison table directly from the paired schedules."""
import argparse
import csv
import json
from collections import Counter
from pathlib import Path


def render(directory, out):
    with (directory/'relay_first_pairs.csv').open() as f:
        rows=list(csv.DictReader(f))
    assert len(rows)==96 and len({tuple(r[k] for k in ('case','profile','mode','guard_s','payload_gb')) for r in rows})==96
    metrics=['completed','priority','relay_requests']
    labels=['Completions','Priority points','Relayed requests']
    def counts(group,metric):
        diffs=[int(r['delta_'+metric])*(-1 if metric=='relay_requests' else 1) for r in group]
        return (sum(d>0 for d in diffs),diffs.count(0),sum(d<0 for d in diffs))
    for row in rows:
        assert all(int(row['delta_'+m])==int(row['racs_'+m])-int(row['fewest_'+m]) for m in metrics)
        for p in ('racs','fewest'):
            assert int(row[p+'_completed'])==len(set(json.loads(row[p+'_ids'])))
        assert int(row['fewest_relay_requests'])==len(set(json.loads(row['fewest_relayed_ids'])))
    lines=[]
    for case,lab in [('three','3'),('twenty','20'),('all','Both')]:
        group=[r for r in rows if case=='all' or r['case']==case]
        fields=['/'.join(map(str,counts(group,m))) for m in metrics]
        lines.append(' & '.join([lab,str(len(group)),*fields])+r'\\')
    out.write_text(r'\newcommand{\relayFirstRows}{%'+'\n'+'\n'.join(lines)+'}%\n')
    for m,lab in zip(metrics,labels):
        print(lab,counts(rows,m))
        for case in ['three','twenty']:
            for mode in ['whole','exclusive','shared']:
                group=[r for r in rows if r['case']==case and r['mode']==mode]
                print(' ',case,mode,counts(group,m))
        print('Raw signed delta frequencies:',dict(sorted(Counter(int(r['delta_'+m]) for r in rows).items())))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('results',type=Path)
    p.add_argument('tex',type=Path)
    a=p.parse_args()
    render(a.results,a.tex)
