"""Compare uncertainty-aware reserves and selectors on fresh synthetic workloads."""
import argparse
import csv
from dataclasses import asdict, dataclass
import hashlib
import json
import math
from pathlib import Path
from time import perf_counter

import numpy as np
import scipy

from run_matched_generator import (
    HEADROOM, Headroom, SIZES, TARGET, execution_plan, planning_view, synthetic_case,
)
from run_reliability_pilot import CODE, Trials, batch, lower_bound, m, success, tail_mean

RUN_ID = 'uacg_v1'
SEED = 20261203
CASE_IDS = range(100, 124)
POLICIES = ('earliest', 'fewest_relays', 'racs', 'reliability', 'reliability_tail')
GENERATORS = ('nominal', 'fixed', 'quantile')
QUANTILE = .95


@dataclass(frozen=True)
class Uncertainty:
    setup_seconds: float
    rate_fraction: float
    end_loss: float


LEVELS = {'low': Uncertainty(1., .05, .01),
          'moderate': Uncertainty(2., .10, .03),
          'high': Uncertainty(4., .20, .05)}


def reserve(generator, u):
    if generator == 'nominal':
        return Headroom()
    if generator == 'fixed':
        return HEADROOM['padded']
    if generator != 'quantile':
        raise ValueError(generator)
    # Lower fifth percentile of the rate; upper 95th percentile of
    # setup and end loss. These marginal allowances are not a joint guarantee.
    return Headroom((2*QUANTILE-1)*u.rate_fraction, QUANTILE*u.end_loss,
                    math.ceil((2*QUANTILE-1)*u.setup_seconds))


def contact_draws(trials, contact, uncertainty):
    direction, source, destination, begin, end = contact
    endpoints = tuple(sorted((source,destination))) if direction == 'isl' else (source,destination)
    key = direction, endpoints, begin, end
    endpoint = (direction, destination) if direction == 's2g' else (direction, source)
    # Independent mode preserves the original keyed draws. The shared-endpoint
    # mode keeps uniform marginals but correlates contacts at one terminal.
    draw = lambda quantity: trials.severity(key, endpoint, quantity)
    return (
        1 + uncertainty.rate_fraction*(2*draw('rate')-1),
        end - (end-begin)*uncertainty.end_loss*draw('end'),
        uncertainty.setup_seconds*(2*draw('setup')-1),
    )


def losses(nominal, plan, trials, uncertainty):
    result = np.zeros(trials.size)
    for kind, key, legs in (('isl','isl',plan.relays), ('s2g','downlinks',plan.deliveries)):
        for source, dest, start, finish, rate, amount in legs:
            begin, end = max(((b,e) for d,b,e,r in nominal[key][source]
                              if d == dest and b <= start < finish <= e and r == rate),
                             key=lambda item:(item[1],-item[0]))
            factor, close, setup_delta = contact_draws(
                trials,(kind,source,dest,begin,end),uncertainty)
            setup = np.maximum(0.,nominal.get('downlink_guard_seconds',0) + setup_delta) if kind=='s2g' else 0.
            available = np.maximum(0.,np.minimum(finish,close)-start)
            required = setup + 8*amount/(rate*m.link_factor(nominal,kind)*factor)
            result += np.maximum(0.,required-available)
    return result


def candidates(instance, task, ledger):
    """Offer the same direct, fallback, and forced one-hop templates to all policies."""
    direct = dict(instance, isl={})
    force_relay = dict(instance, force_relay=True)
    unique = {}
    for view in (instance,direct,force_relay):
        for p in m.candidate_plans(view,task,ledger):
            signature = tuple(p.observations), tuple(p.deliveries), tuple(p.relays)
            if signature not in unique and batch.physics_feasible(instance,p):
                unique[signature] = p
    return list(unique.values())


def evaluate(nominal, generator, policy, uncertainty, workload_key):
    planned, original = planning_view(nominal,reserve(generator,uncertainty))
    gate = policy in ('reliability','reliability_tail')
    ledger, booked, physical_plans = m.Ledger(), [], []
    counts = dict(no_candidate=0,screen_rejected=0,certification_rejected=0)
    candidate_count = 0
    started = perf_counter()
    for idx, task in enumerate(m.ordered_tasks(planned)):
        plans = candidates(planned,task,ledger)
        candidate_count += len(plans)
        if not plans:
            counts['no_candidate'] += 1
            continue
        if gate:
            ranked = []
            pool = Trials((SEED,workload_key,'select',idx),SIZES[0],None,'independent')
            for plan in plans:
                physical = execution_plan(plan,original)
                shortfall = losses(nominal,physical,pool,uncertainty)
                p_hat = success(shortfall).mean()
                if p_hat >= TARGET:
                    risk = tail_mean(shortfall) if policy == 'reliability_tail' else 0.
                    ranked.append(((-risk,p_hat,-len(plan.relays),-plan.completion,plan.variant),
                                   plan,physical))
            if not ranked:
                counts['screen_rejected'] += 1
                continue
            _, chosen, physical = max(ranked,key=lambda row:row[0])
            cert = Trials((SEED,workload_key,'certify',idx),SIZES[1],None,'independent')
            complete = int(success(losses(nominal,physical,cert,uncertainty)).sum())
            if lower_bound(complete,SIZES[1]) < TARGET:
                counts['certification_rejected'] += 1
                continue
        else:
            chosen = m.select(plans,policy,None,weights=m.REFERENCE_WEIGHTS)
            physical = execution_plan(chosen,original)
        m.commit(chosen,ledger)
        booked.append(chosen)
        physical_plans.append(physical)
    planning_ms = (perf_counter()-started)*1000
    m.validate_schedule(planned,booked)
    m.validate_schedule(nominal,physical_plans)
    test = Trials((SEED,workload_key,'test'),SIZES[2],None,'independent')
    priority = {t['id']:t['priority'] for t in nominal['tasks']}
    admitted, offered = len(booked),len(priority)
    passed, points, failures = 0,0,[]
    for plan in physical_plans:
        loss = losses(nominal,plan,test,uncertainty)
        ok = success(loss)
        passed += int(ok.sum())
        points += int(ok.sum())*priority[plan.task_id]
        failures.extend(loss[~ok])
    assert offered == admitted+sum(counts.values())
    return dict(offered=offered,admitted=admitted,certified=admitted if gate else None,
                admission_share=admitted/offered,certified_coverage=admitted/offered if gate else None,
                on_time_of_offered=passed/(SIZES[2]*offered),
                on_time_of_admitted=passed/(SIZES[2]*admitted) if admitted else None,
                delivered_priority=points/SIZES[2],candidate_count=candidate_count,
                relayed_requests=sum(bool(p.relays) for p in booked),planning_ms=planning_ms,
                failures=len(failures),
                mean_shortfall_s=float(np.mean(failures)) if failures else None,
                p95_shortfall_s=float(np.quantile(failures,.95)) if failures else None,**counts)


def comparisons(results):
    rates = {(r['case'],r['mode'],r['level'],r['generator'],r['policy']):r['on_time_of_offered']
             for r in results}
    resample = np.random.default_rng(SEED).integers(0,len(CASE_IDS),(10000,len(CASE_IDS)))
    policy_pairs = [(p,g,q,g) for g in GENERATORS for p,q in (
        ('reliability','earliest'),('reliability','fewest_relays'),('reliability','racs'),
        ('reliability_tail','reliability'))]
    generator_pairs = [(p,'quantile',p,g) for p in POLICIES for g in ('nominal','fixed')]
    for mode in ('whole','shared'):
        for level in LEVELS:
            for policy,generator,ref,ref_generator in policy_pairs+generator_pairs:
                d = np.array([100*(rates[i,mode,level,generator,policy]-
                                   rates[i,mode,level,ref_generator,ref]) for i in CASE_IDS])
                lo,hi = np.quantile(d[resample].mean(axis=1),[.025,.975])
                yield dict(mode=mode,level=level,policy=policy,generator=generator,
                           comparator=ref,comparator_generator=ref_generator,workloads=len(d),
                           mean_delta_pp=d.mean(),median_delta_pp=np.median(d),lower95_pp=lo,
                           upper95_pp=hi,wins=int(sum(d>1e-9)),ties=int(sum(abs(d)<=1e-9)),
                           losses=int(sum(d < -1e-9)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path,required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True,exist_ok=False)
    physics_path = CODE/'parameters/full_track_physics.json'
    physics = json.loads(physics_path.read_text())
    rows = []
    for i in CASE_IDS:
        base = synthetic_case(i,physics)
        for mode in ('whole','shared'):
            nominal = dict(base)
            if mode == 'shared':
                nominal['downlink_guard_seconds'] = 10
            for level,u in LEVELS.items():
                for generator in GENERATORS:
                    for policy in POLICIES:
                        metrics = evaluate(nominal,generator,policy,u,(i,mode,level))
                        rows.append(dict(case=i,mode=mode,level=level,generator=generator,
                                         policy=policy,**metrics))
        print(f'Workload {i} complete',flush=True)

    def write(name, data):
        with (args.out/name).open('x',newline='') as f:
            writer = csv.DictWriter(f,fieldnames=list(data[0]))
            writer.writeheader()
            writer.writerows(data)

    write('policy_results.csv',rows)
    write('paired_workload_statistics.csv',list(comparisons(rows)))
    files = [Path(__file__),Path(__file__).with_name('run_matched_generator.py'),
             Path(__file__).with_name('run_reliability_pilot.py'),Path(m.__file__),
             Path(batch.__file__),physics_path]
    manifest = dict(run_id=RUN_ID,seed=SEED,case_ids=list(CASE_IDS),policies=POLICIES,
                    generator_reserves={k:{g:asdict(reserve(g,u)) for g in GENERATORS}
                                        for k,u in LEVELS.items()},
                    uncertainty={k:asdict(u) for k,u in LEVELS.items()},quantile=QUANTILE,
                    nominal_setup_s={'whole':0,'shared':10},
                    draws=dict(zip(('selection','certification','test'),SIZES)),
                    reliability_target=TARGET,certification_confidence=.95,
                    numpy=np.__version__,scipy=scipy.__version__,
                    source_sha256={f.name:hashlib.sha256(f.read_bytes()).hexdigest() for f in files})
    (args.out/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')


if __name__ == '__main__':
    main()
