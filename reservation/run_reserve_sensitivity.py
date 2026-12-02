"""Quantile reserve sensitivity with independent development and test workloads."""
import argparse
from dataclasses import asdict
import csv
import hashlib
import json
import math
from pathlib import Path

import numpy as np

from run_matched_generator import HEADROOM, Headroom, execution_plan, planning_view, synthetic_case
from run_reliability_pilot import CODE, Trials, m
from run_uacg_experiment import LEVELS, candidates, contact_draws

RUN_ID = 'reserve_sensitivity_v1'
SEED = 20261204
METHODS = ('none','fixed','q90','q95','q99')
QUANTILES = {'q90':.90,'q95':.95,'q99':.99}
MODES = ('whole','shared')
SELECTORS = ('fewest_relays','racs')
DRAWS = 500
REPLICATES = {'development':3,'test':6}
DENSITIES = (40,80)
CONTACTS = ('regular','sparse')
STATS = ('on_time_fraction','accepted_reliability','reserved_seconds',
         'reserved_nominal_gb','usable_gb','utilized_gb','unused_gb','reserved_s_per_delivery')


def reserve(method,u):
    if method=='none':
        return Headroom()
    if method=='fixed':
        return HEADROOM['padded']
    q = QUANTILES[method]
    return Headroom((2*q-1)*u.rate_fraction,q*u.end_loss,
                    math.ceil((2*q-1)*u.setup_seconds))


def workload(index, density, contact_mix, physics):
    """New randomized inputs; thinning changes the contact distribution."""
    case = synthetic_case(index,physics)
    rng = np.random.default_rng(np.random.SeedSequence([SEED,index]))
    if contact_mix=='sparse':
        for sat, windows in case['downlinks'].items():
            case['downlinks'][sat] = [w for w in windows if rng.random() >= .35]
        kept = {}
        for sat, links in case['isl'].items():
            selected = []
            for other,b,e,rate in links:
                key = tuple(sorted((sat,other))),b,e
                if key not in kept:
                    kept[key] = rng.random() >= .35
                if kept[key]:
                    selected.append((other,b,e,rate))
            case['isl'][sat] = selected
    if density==80:
        extra = synthetic_case(index+10000,physics)
        old_sats = {sat:i for i,sat in enumerate(extra['storage'])}
        available = tuple(case['storage'])
        for task in extra['tasks']:
            new_id = 'extra_'+task['id']
            atom, = task['atoms']
            case['obs'][new_id] = [(available[old_sats[sat]%len(available)],b,e)
                                   for sat,b,e in extra['obs'][atom['id']]]
            case['tasks'].append(dict(task,id=new_id,atoms=[dict(atom,id=new_id)]))
    assert len(case['tasks']) == density
    return case


def plan_schedule(nominal, allowance, selector):
    view,originals = planning_view(nominal,allowance)
    ledger,plans = m.Ledger(),[]
    for task in m.ordered_tasks(view):
        feasible = candidates(view,task,ledger)
        if feasible:
            plan = m.select(feasible,selector,None,weights=m.REFERENCE_WEIGHTS)
            m.commit(plan,ledger)
            plans.append(plan)
    m.validate_schedule(view,plans)
    physical = [execution_plan(p,originals) for p in plans]
    m.validate_schedule(nominal,physical)
    return physical


def execute_plan(nominal,plan,trials,u):
    """Account for partial transmissions and data availability in fixed slots."""
    queue = []
    for _,sat,_,end,amount in plan.observations:
        queue.append((end,0,'capture',sat,None,None,None,amount))
    for kind,legs in (('isl',plan.relays),('s2g',plan.deliveries)):
        for sat,dst,b,e,rate,amount in legs:
            queue.append((b,1,kind,sat,dst,e,rate,amount))
    # Credit completions before sends starting at the same time. Credits
    # generated at runtime are processed as soon as another send can use them.
    inventory = {}
    pending = []
    delivered = np.zeros(trials.size)
    usable = np.zeros(trials.size)
    utilized = np.zeros(trials.size)
    reserved_seconds = reserved_gb = 0.
    for start,_,kind,sat,dst,end,rate,amount in sorted(queue,key=lambda row:row[:2]):
        for j in range(len(pending)-1,-1,-1):
            finish,receiver,data = pending[j]
            if finish <= start:
                inventory.setdefault(receiver,np.zeros(trials.size))[:] += data
                pending.pop(j)
        source = inventory.setdefault(sat,np.zeros(trials.size))
        if kind=='capture':
            source += amount
            continue
        windows = nominal['isl' if kind=='isl' else 'downlinks'][sat]
        b,e = max(((b,e) for d,b,e,r in windows
                   if d==dst and b<=start<end<=e and r==rate),
                  key=lambda item:(item[1],-item[0]))
        variation,close,setup_delta = contact_draws(trials,(kind,sat,dst,b,e),u)
        nominal_setup = nominal.get('downlink_guard_seconds',0) if kind=='s2g' else 0
        setup = np.maximum(0.,nominal_setup+setup_delta) if kind=='s2g' else 0.
        bit_rate = rate*m.link_factor(nominal,kind)
        capacity = np.maximum(0.,np.minimum(end,close)-start-setup)*bit_rate*variation/8
        sent = np.minimum(np.minimum(capacity,amount),source)
        source -= sent
        reserved_seconds += end-start
        reserved_gb += max(0,end-start-nominal_setup)*bit_rate/8
        usable += capacity
        utilized += sent
        if kind=='isl':
            pending.append((end,dst,sent))
        else:
            delivered += sent
    total = sum(row[4] for row in plan.observations)
    return delivered>=total-1e-7,reserved_seconds,reserved_gb,usable,utilized


def evaluate(nominal,plans,trials,u):
    passed = np.zeros(trials.size)
    usable = np.zeros(trials.size)
    used = np.zeros(trials.size)
    seconds = nominal_gb = 0.
    for p in plans:
        ok,s,g,a,t = execute_plan(nominal,p,trials,u)
        passed += ok
        seconds += s
        nominal_gb += g
        usable += a
        used += t
    assert np.all(usable>=used-1e-7)
    return dict(offered=len(nominal['tasks']),admitted=len(plans),
                delivered=float(passed.mean()),reserved_seconds=seconds,
                reserved_nominal_gb=nominal_gb,usable_gb=float(usable.mean()),
                utilized_gb=float(used.mean()),unused_gb=float((usable-used).mean()))


def measures(data):
    """Return workload-average coverage, pooled admitted reliability and resource use."""
    offered,admitted,delivered,seconds,nominal,usable,used,unused = np.moveaxis(data,-1,0)
    with np.errstate(divide='ignore',invalid='ignore'):
        return np.stack([(delivered/offered).mean(axis=-1),
                         delivered.sum(axis=-1)/admitted.sum(axis=-1),
                         seconds.mean(axis=-1),nominal.mean(axis=-1),
                         usable.mean(axis=-1),used.mean(axis=-1),unused.mean(axis=-1),
                         seconds.sum(axis=-1)/delivered.sum(axis=-1)],axis=-1)


def summary(rows,chosen):
    lookup = {(r['case'],r['mode'],r['level'],r['selector'],r['method']):r for r in rows}
    cases = sorted({r['case'] for r in rows})
    by_stratum = {(density,mix):[i for i,k in enumerate(cases)
                               if lookup[k,'whole','low','racs','none']['density']==density
                               and lookup[k,'whole','low','racs','none']['contact_mix']==mix]
                  for density in DENSITIES for mix in CONTACTS}
    random = np.random.default_rng(SEED+1)
    sample = np.concatenate([random.choice(ids,(10000,len(ids))) for ids in by_stratum.values()],axis=1)
    keys = ('offered','admitted','delivered','reserved_seconds',
            'reserved_nominal_gb','usable_gb','utilized_gb','unused_gb')
    estimates, contrasts = [],[]
    for mode in MODES:
        for level in LEVELS:
            for selector in SELECTORS:
                stats = {}
                for method in METHODS:
                    data = np.array([[lookup[i,mode,level,selector,method][k] for k in keys] for i in cases])
                    values = measures(data)
                    boot = measures(data[sample])
                    stats[method] = values,boot,data
                    for j,metric in enumerate(STATS):
                        lo,hi = np.nanquantile(boot[:,j],[.025,.975])
                        estimates.append(dict(mode=mode,level=level,selector=selector,method=method,
                                              metric=metric,estimate=values[j],lower95=lo,upper95=hi))
                for method in ('fixed',*QUANTILES):
                    for ref in (('none',) if method=='fixed' else ('fixed',)):
                        v,b,d = stats[method]
                        vr,br,dr = stats[ref]
                        delta = d[:,2]/d[:,0]-dr[:,2]/dr[:,0]
                        for j,metric in enumerate(STATS):
                            lo,hi = np.nanquantile(b[:,j]-br[:,j],[.025,.975])
                            contrasts.append(dict(mode=mode,level=level,selector=selector,
                                method=method,comparator=ref,chosen_on_development=method==chosen,
                                metric=metric,estimate=v[j]-vr[j],lower95=lo,upper95=hi,
                                wins=int(sum(delta>1e-9)),ties=int(sum(abs(delta)<=1e-9)),
                                losses=int(sum(delta < -1e-9))))
    return estimates,contrasts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path,required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True,exist_ok=False)
    physics_path = CODE/'parameters/full_track_physics.json'
    physics = json.loads(physics_path.read_text())
    cases,rows = {},[]
    for split,offset in (('development',300),('test',400)):
        for si,(density,mix) in enumerate((d,c) for d in DENSITIES for c in CONTACTS):
            for rep in range(REPLICATES[split]):
                index = offset+10*si+rep
                cases[index] = (split,density,mix)
                base = workload(index,density,mix,physics)
                for mode in MODES:
                    nominal = dict(base)
                    if mode=='shared':
                        nominal['downlink_guard_seconds'] = 10
                    cached = {}
                    for level,u in LEVELS.items():
                        trials = Trials((SEED,split,index,mode,level),DRAWS,None,'independent')
                        for selector in SELECTORS:
                            for method in METHODS:
                                allowance = reserve(method,u)
                                if (selector,allowance) not in cached:
                                    cached[selector,allowance] = plan_schedule(nominal,allowance,selector)
                                metrics = evaluate(nominal,cached[selector,allowance],trials,u)
                                rows.append(dict(split=split,case=index,density=density,contact_mix=mix,
                                                 mode=mode,level=level,selector=selector,method=method,
                                                 **metrics))
                print(f'{split} {index} complete',flush=True)
        if split=='development':
            dev = {m:[r for r in rows if r['method']==m and r['selector']=='fewest_relays'
                      and r['mode']=='shared'] for m in QUANTILES}
            # Primary target is shared-pass coverage. Break ties on less booked time.
            scores = {k:(float(np.mean([r['delivered']/r['offered'] for r in v])),
                         -float(np.mean([r['reserved_seconds'] for r in v]))) for k,v in dev.items()}
            chosen = max(scores,key=scores.get)
            print(f'Development froze {chosen} before test',flush=True)
    estimates,contrasts = summary([r for r in rows if r['split']=='test'],chosen)

    def write(name,data):
        with (args.out/name).open('x',newline='') as f:
            w = csv.DictWriter(f,fieldnames=list(data[0]))
            w.writeheader()
            w.writerows(data)

    write('workload_results.csv',rows)
    write('test_estimates.csv',estimates)
    write('paired_test_differences.csv',contrasts)
    files = (Path(__file__),Path(__file__).with_name('run_uacg_experiment.py'),
             Path(__file__).with_name('run_matched_generator.py'),
             Path(__file__).with_name('run_reliability_pilot.py'),Path(m.__file__),physics_path)
    manifest = dict(run_id=RUN_ID,seed=SEED,cases=cases,chosen=chosen,development_scores=scores,
                    selectors=SELECTORS,methods=METHODS,draws=DRAWS,
                    uncertainty={k:asdict(v) for k,v in LEVELS.items()},
                    reserves={k:{m:asdict(reserve(m,u)) for m in METHODS} for k,u in LEVELS.items()},
                    source_sha256={f.name:hashlib.sha256(f.read_bytes()).hexdigest() for f in files})
    (args.out/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')


if __name__=='__main__':
    main()
