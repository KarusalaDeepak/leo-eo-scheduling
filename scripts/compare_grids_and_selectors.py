"""Summarize reference-grid sensitivity and matched ten-second sweep policies."""
import argparse
import csv
import json
from pathlib import Path


def rows(path):
    with path.open(newline='') as stream:
        return list(csv.DictReader(stream))


def write(path, records):
    with path.open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(records[0]))
        writer.writeheader()
        writer.writerows(records)


def compare(root):
    keys = ('case', 'profile', 'mode', 'guard_s', 'payload_gb', 'isl')
    paired = {}
    for row in rows(root/'sweep/delivery_sweep.csv'):
        if row['policy'] in ('racs', 'earliest'):
            policies = paired.setdefault(tuple(row[k] for k in keys), {})
            assert row['policy'] not in policies
            policies[row['policy']] = row
    assert len(paired) == 192
    results = []
    for key, policies in sorted(paired.items()):
        a, b = policies['racs'], policies['earliest']
        values = dict(zip(keys, key))
        for metric in ('completed','relay_requests','priority'):
            values['racs_'+metric] = int(a[metric])
            values['earliest_'+metric] = int(b[metric])
            values['delta_'+metric] = int(a[metric])-int(b[metric])
        results.append(values)
    write(root/'selector_pairs.csv', results)
    for label, subset, metric in [('completion', results, 'delta_completed'),
                                  ('relay use', [r for r in results if r['isl']=='1'], 'delta_relay_requests')]:
        print(label, 'RACS lower/equal/higher:', [sum((r[metric]>0)-(r[metric]<0)==v for r in subset) for v in (-1,0,1)])
    print('Fewer relayed requests with equal completion:', sum(r['isl']=='1' and r['delta_relay_requests']<0 and r['delta_completed']==0 for r in results))
    print('Completion losses:', [(tuple(r[k] for k in keys), r['racs_completed'], r['earliest_completed']) for r in results if r['delta_completed']<0])

    reference = []
    for step, directory in [(10,root), (1,root/'one_second_grid')]:
        recs = rows(directory/'request_audit.csv')
        assert len(recs)==4800
        for case in ('three','twenty'):
            for profile in ('0.0','0.1'):
                for policy in ('racs','earliest','batch'):
                    group = [r for r in recs if r['case']==case and r['profile']==profile and r['policy']==policy and r['mode']=='shared']
                    off,on = [{r['request']:r for r in group if r['isl']==v} for v in ('0','1')]
                    assert len(group)==200 and len(off)==100 and off.keys()==on.keys()
                    ids=lambda g,k: {i for i in g if int(g[i][k])}
                    direct,relay=ids(off,'completed'),ids(on,'completed')
                    necessary=ids(on,'needed_and_used')
                    assert necessary==relay-ids(on,'direct_possible')
                    reference.append(dict(step_s=step,case=case,profile=profile,policy=policy,
                                          direct=len(direct),relay_enabled=len(relay),
                                          direct_ids=json.dumps(sorted(direct)),necessary_ids=json.dumps(sorted(necessary))))
    write(root/'grid_comparison.csv',reference)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('results',type=Path)
    compare(parser.parse_args().results)
