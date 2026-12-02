"""Matched single-site delivery experiments; named cases and grid fixed in code."""
import argparse
import hashlib
import json
import math
import platform
import sys
import tempfile
from pathlib import Path

import numpy
import pandas
import scipy

from run_reservation_audit import ROOT, write_csv
from run_full_track_regime_sweep import m, batch, transformed


def imageable(instance):
    # Ignoring conflicts only relaxes feasibility. Any accepted request not
    # in this set would violate capture duration, release or deadline.
    return {t['id'] for t in instance['tasks'] if all(
        any(min(end,t['deadline']) - max(begin,t['arrival']) >= a['duration']
            for _,begin,end in instance['obs'].get(a['id'], [])) for a in t['atoms'])}


def settings(case, volumes):
    # Primary sweep varies both factors; replication repeats the 10-s slice.
    for gb in volumes:
        for guard in ((0,10,60,120) if case=='three' else (10,)):
            for mode in ('exclusive','shared'):
                yield gb, guard, mode
        yield gb, None, 'whole'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path,default=ROOT/'results/journal_validation')
    parser.add_argument('--contacts',type=Path,help='Directory containing regenerated three/ and twenty/ scenarios')
    parser.add_argument('--volumes',type=float,nargs='+',default=[.01,1.,3.,20.])
    args = parser.parse_args()
    args.out.mkdir(parents=True,exist_ok=True)
    physics = json.loads((ROOT/'parameters/full_track_physics.json').read_text())
    rows, manifest = [], {}
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp)/'view.json'
        for case,folder in [('three','geometry_replication'),('twenty','geometry_replication_20')]:
            datafile = ROOT/'data'/folder/'geometry.json'
            if args.contacts:
                datafile=args.contacts/case/'geometry.json'
            raw = json.loads(datafile.read_bytes())
            manifest[case] = dict(source_sha256=raw['config']['input_sha256'],
                contacts_sha256=hashlib.sha256(json.dumps(raw['windows'],sort_keys=True).encode()).hexdigest())
            for profile in (0.,.1):
                for isl in (False, True):
                    path.write_text(json.dumps(transformed(raw,1,isl,profile,physics)))
                    instance = m.load_instance(path)
                    bound = imageable(instance)
                    for gb,guard,mode in settings(case,args.volumes):
                        for t in instance['tasks']:
                            assert len(t['atoms']) == 1
                            t['atoms'][0]['volume'] = gb
                        view = dict(instance,one_per_pass=mode=='exclusive')
                        if guard is not None:
                            view['downlink_guard_seconds'] = guard
                        labels = ['racs','earliest','batch']
                        if mode=='shared' and guard==10:
                            labels += ['expanded']
                        for policy in labels:
                            diag = {}
                            if policy in ('batch','expanded'):
                                step = (guard or 0)+math.ceil(8*gb/(.5*physics['s2g_capacity_factor']))
                                result, plans = batch.evaluate(dict(view,expand_pool=policy=='expanded',
                                    alternate_offset=step),20,'batch_racs',1.)
                                ds=result['batch_diagnostics']
                                diag = {k:sum(d[k] for d in ds) for k in
                                        ('relay_generated','relay_screened','relay_selected','plans','runtime_ms')}
                                diag['nonoptimal_blocks']=sum(d['status']!=0 for d in ds)
                            else:
                                _,plans = m.evaluate(view,policy=policy,
                                    weights=m.REFERENCE_WEIGHTS if policy=='racs' else None,
                                    plan_filter=batch.physics_feasible)
                            ids={p.task_id for p in plans}
                            assert ids<=bound
                            rows.append(dict(case=case,profile=profile,isl=int(isl),payload_gb=gb,
                                guard_s=guard,mode=mode,policy=policy,bound=len(bound),completed=len(ids),
                                priority=sum(t['priority'] for t in instance['tasks'] if t['id'] in ids),
                                urgent=sum(t['priority']>=10 for t in instance['tasks'] if t['id'] in ids),
                                relay_requests=sum(bool(p.relays) for p in plans),
                                **{k:diag.get(k) for k in ('relay_generated','relay_screened','relay_selected',
                                                           'plans','runtime_ms','nonoptimal_blocks')},
                                completed_ids=json.dumps(sorted(ids)),imageable_ids=json.dumps(sorted(bound))))
                print(case,profile,'finished',flush=True)
    write_csv(args.out/'delivery_sweep.csv',rows)
    manifest.update(python=sys.version,platform=platform.platform(),numpy=numpy.__version__,
                    scipy=scipy.__version__,pandas=pandas.__version__,runs=len(rows))
    (args.out/'sweep_manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')


if __name__=='__main__':
    main()
