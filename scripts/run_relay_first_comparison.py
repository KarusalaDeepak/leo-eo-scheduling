"""Compare the fixed RACS score with a relay-first lexicographic selector."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import tempfile

from run_delivery_sweep import ROOT, m, batch, settings, transformed, write_csv


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--contacts', type=Path, default=ROOT/'data/consistent_contacts')
    parser.add_argument('--results', type=Path, default=ROOT/'results/consistent_contacts')
    args = parser.parse_args()
    sweep = args.results/'sweep'
    manifest = json.loads((sweep/'sweep_manifest.json').read_text())
    physics = json.loads((ROOT/'parameters/full_track_physics.json').read_text())
    with (sweep/'delivery_sweep.csv').open() as f:
        refs = [r for r in csv.DictReader(f) if r['policy']=='racs' and int(r['isl'])==1]
    def refkey(r):
        return (r['case'], float(r['profile']), float(r['payload_gb']),
                int(r['guard_s']) if r['guard_s'] else None, r['mode'])
    reference = {refkey(r):r for r in refs}
    assert len(reference)==len(refs)==96
    rows = []
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp)/'view.json'
        for case in ('three','twenty'):
            raw = json.loads((args.contacts/case/'geometry.json').read_text())
            digest = hashlib.sha256(json.dumps(raw['windows'],sort_keys=True).encode()).hexdigest()
            assert digest==manifest[case]['contacts_sha256']
            for profile in (0.,.1):
                path.write_text(json.dumps(transformed(raw,1,True,profile,physics)))
                instance = m.load_instance(path)
                for gb,guard,mode in settings(case,[.01,1.,3.,20.]):
                    ref = reference.pop((case,profile,gb,guard,mode))
                    for t in instance['tasks']:
                        atom, = t['atoms']
                        atom['volume'] = gb
                    view = dict(instance,one_per_pass=mode=='exclusive')
                    if guard is not None:
                        view['downlink_guard_seconds']=guard
                    _,plans = m.evaluate(view, policy='fewest_relays',plan_filter=batch.physics_feasible)
                    ids = {p.task_id for p in plans}
                    relayed = {p.task_id for p in plans if p.relays}
                    assert ids<=set(json.loads(ref['imageable_ids']))
                    row=dict(case=case,profile=profile,payload_gb=gb,guard_s=guard,mode=mode,isl=1)
                    for metric,value in [('completed',len(ids)),('priority',sum(t['priority'] for t in instance['tasks'] if t['id'] in ids)),
                                         ('relay_requests',len(relayed))]:
                        row['racs_'+metric]=int(ref[metric])
                        row['fewest_'+metric]=value
                        row['delta_'+metric]=int(ref[metric])-value
                    row.update(racs_ids=ref['completed_ids'],fewest_ids=json.dumps(sorted(ids)),
                               fewest_relayed_ids=json.dumps(sorted(relayed)))
                    rows.append(row)
                print(case,profile,'complete',flush=True)
    assert not reference
    write_csv(args.results/'relay_first_pairs.csv',rows)
    summary = []
    for case in ['three','twenty','all']:
        group = [r for r in rows if case=='all' or r['case']==case]
        for metric in ('completed','priority','relay_requests'):
            # A reduction in relay use is a win on that metric only.
            diff=[r['delta_'+metric]*(-1 if metric=='relay_requests' else 1) for r in group]
            summary.append(dict(case=case,metric=metric,pairs=len(group),racs_wins=sum(d>0 for d in diff),
                                ties=diff.count(0),racs_losses=sum(d<0 for d in diff)))
    write_csv(args.results/'relay_first_summary.csv',summary)


if __name__=='__main__':
    main()
