"""Cross-check paired results and summarize differences by named request."""
import argparse
import json
from pathlib import Path

import pandas as pd


def verify(path):
    reference=pd.read_csv(path/'summary.csv')
    facts=pd.read_csv(path/'request_audit.csv')
    keys=['case','profile','mode','policy','isl']
    assert len(reference)==48 and not reference.duplicated(keys).any()
    assert len(facts)==4800 and not facts.duplicated(keys+['request']).any()
    a=facts.groupby(keys)
    assert (a.size()==100).all()
    ref=reference.set_index(keys).sort_index()
    for col,count in [('completed','completed'),('needed_and_used','necessary'),
                      ('direct_possible','direct_ceiling'),('imageable','imageable'),('used_relay','relayed')]:
        assert (a[col].sum().sort_index()==ref[count]).all()
    sweep=pd.read_csv(path/'sweep/delivery_sweep.csv')
    mask=(sweep.payload_gb==.01)&((sweep['mode']=='whole')|
                                   ((sweep['mode']=='shared')&(sweep.guard_s==10)))
    check=sweep[mask & sweep.policy.isin(['racs','earliest','batch'])].set_index(keys).sort_index()
    assert check.index.equals(ref.index) and (ref.completed==check.completed).all()
    assert (ref.priority==check.priority).all()
    rows=[]
    for k,d in facts.groupby(keys[:-1]):
        off,on=[d[d.isl==i].set_index('request') for i in (0,1)]
        assert off.index.equals(on.index)
        assert (off.direct_possible==on.direct_possible).all()
        assert set(on.index[on.completed==1])==set(json.loads(check.loc[k+(1,), 'completed_ids']))
        assert set(off.index[off.completed==1])==set(json.loads(check.loc[k+(0,), 'completed_ids']))
        rows.append(dict(zip(keys,k),gained=json.dumps(sorted(on.index[on.completed>off.completed])),
                         lost=json.dumps(sorted(on.index[on.completed<off.completed])),
                         necessary=json.dumps(sorted(on.index[on.needed_and_used==1])),
                         imageable_no_direct_unserved=json.dumps(sorted(on.index[
                             (on.imageable==1)&(on.direct_possible==0)&(on.completed==0)]))))
    pd.DataFrame(rows).to_csv(path/'paired_request_changes.csv', index=False)
    print('Validated 48 reference schedules against 4,800 request decisions and the separate 608-run sweep.')


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('results',type=Path)
    verify(p.parse_args().results)
