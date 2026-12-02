"""Matched nominal vs padded generators; does not modify the original pilot."""
import argparse
from collections import defaultdict
from dataclasses import asdict, dataclass, replace
import hashlib
import json
import math
from pathlib import Path
import tempfile
from time import perf_counter

import numpy as np

from run_reliability_pilot import (
    CODE, STRESSES, Trials, batch, lower_bound, m, plan_losses, success, tail_mean, transformed,
)

RUN_ID = 'matched_generator_v1'
SEED = 20261202
POLICIES = ('fewest_relays', 'racs', 'reliability', 'reliability_tail')
SIZES = (100, 250, 500)
TARGET = .95
SYNTHETIC_CASES = 24
PLACEMENT = 'independent'
BOOTSTRAPS = 10000


@dataclass(frozen=True)
class Headroom:
    rate_loss: float = 0.
    end_loss: float = 0.
    setup_seconds: int = 0


HEADROOM = {'nominal': Headroom(), 'padded': Headroom(.10, .03, 2)}


def planning_view(nominal, headroom):
    """Create a conservative planning view without changing execution physics."""
    padded = dict(nominal)
    originals = {}
    for kind, key in (('s2g', 'downlinks'), ('isl', 'isl')):
        planned = defaultdict(list)
        for src, windows in nominal[key].items():
            for dst, begin, end, rate in windows:
                duration = end - begin
                usable = duration - math.ceil(duration * headroom.end_loss)
                if kind == 's2g' and 'downlink_guard_seconds' not in nominal:
                    # Keep an entire ground pass blocked, but size its payload
                    # for the reduced usable time after setup.
                    planned_end = end
                    planned_rate = rate * (1-headroom.rate_loss) * (
                        (usable-headroom.setup_seconds) / duration)
                else:
                    planned_end = begin + usable
                    planned_rate = rate * (1-headroom.rate_loss)
                if planned_end > begin and planned_rate > 0:
                    planned[src].append((dst, begin, planned_end, planned_rate))
                    originals.setdefault((key, src, dst, planned_rate), []).append(
                        (begin, planned_end, rate))
        padded[key] = planned
    if 'downlink_guard_seconds' in nominal:
        padded['downlink_guard_seconds'] += headroom.setup_seconds
    return padded, originals


def execution_plan(plan, originals):
    """Recover physical rates; planning padding must not count twice."""
    def restore(legs, key):
        result = []
        for src, dst, start, end, planned, amount in legs:
            rates = {r for b, e, r in originals[key, src, dst, planned] if b <= start < end <= e}
            rate, = rates
            result.append((src, dst, start, end, rate, amount))
        return result
    return replace(plan, deliveries=restore(plan.deliveries, 'downlinks'),
                   relays=restore(plan.relays, 'isl'))


def synthetic_case(index, physics):
    """Independent toy contact/workload draw, not an orbit propagation."""
    rng = np.random.default_rng(np.random.SeedSequence([SEED, 1, index]))
    satellites = [f's{i}' for i in range(int(rng.integers(4, 8)))]
    horizon = 5400
    downlinks, isl, obs = defaultdict(list), defaultdict(list), defaultdict(list)
    for sat in satellites:
        for gs in ('g0', 'g1'):
            for start in range(int(rng.integers(15, 390)), horizon-150, int(rng.integers(370, 700))):
                end = start + int(rng.integers(35, 135))
                downlinks[sat].append((gs, start, end, float(rng.choice([.4,.5,.65]))))
        downlinks[sat].sort(key=lambda w: (w[1],w[0]))
    for sat, other in zip(satellites, satellites[1:] + satellites[:1]):
        for start in range(int(rng.integers(40, 380)), horizon-180, int(rng.integers(430, 750))):
            end = start + int(rng.integers(35, 160))
            isl[sat].append((other, start, end, 1.0))
            isl[other].append((sat, start, end, 1.0))
    for links in isl.values():
        links.sort(key=lambda w: (w[1],w[0]))
    tasks = []
    for i in range(40):
        task_id = f'r{i}'
        arrival = int(rng.integers(0, horizon-1000))
        deadline = arrival + int(rng.integers(300, 1000))
        duration = int(rng.integers(8, 25))
        for _ in range(int(rng.integers(1, 4))):
            start = arrival + int(rng.integers(0, min(240, deadline-arrival-50)))
            obs[task_id].append((str(rng.choice(satellites)), start, start+duration+20))
        obs[task_id].sort(key=lambda w: (w[1],w[0]))
        tasks.append(dict(id=task_id, arrival=arrival, deadline=deadline,
                          priority=int(rng.integers(1, 11)),
                          atoms=[dict(id=task_id, duration=duration,
                                      volume=float(rng.choice([.01,1.,3.])))]))
    return dict(tasks=tasks, obs=obs, downlinks=downlinks, isl=isl,
                raw={'satellites':[{'id':s} for s in satellites], 'physics':physics},
                storage={s:12. for s in satellites})


def schedule(nominal, policy, headroom, pair_key):
    instance, originals = planning_view(nominal, headroom)
    ledger, selected, executed = m.Ledger(), [], []
    counts = dict(no_candidate=0, screen_rejected=0, certification_rejected=0)
    uses_gate = policy in ('reliability', 'reliability_tail')
    stress = STRESSES['moderate']
    start = perf_counter()
    for i, task in enumerate(m.ordered_tasks(instance)):
        plans = [p for p in m.candidate_plans(instance, task, ledger)
                 if batch.physics_feasible(instance, p)]
        if not plans:
            counts['no_candidate'] += 1
            continue
        if uses_gate:
            trials = Trials((SEED,pair_key,'selection',i), SIZES[0], stress, PLACEMENT)
            ranks = []
            for plan in plans:
                physical = execution_plan(plan, originals)
                losses = plan_losses(nominal, physical, trials)
                estimate = success(losses).mean()
                if estimate >= TARGET:
                    tail = tail_mean(losses) if policy == 'reliability_tail' else 0.
                    ranks.append(((-tail, estimate, -len(plan.relays), -plan.completion, plan.variant),
                                  plan, physical))
            if not ranks:
                counts['screen_rejected'] += 1
                continue
            _, chosen, physical = max(ranks, key=lambda item: item[0])
            trials = Trials((SEED,pair_key,'certification',i), SIZES[1], stress, PLACEMENT)
            k = int(success(plan_losses(nominal, physical, trials)).sum())
            if lower_bound(k, SIZES[1]) < TARGET:
                counts['certification_rejected'] += 1
                continue
        else:
            chosen = m.select(plans, policy, None, weights=m.REFERENCE_WEIGHTS)
            physical = execution_plan(chosen, originals)
        m.commit(chosen, ledger)
        selected.append(chosen)
        executed.append(physical)
    runtime = (perf_counter()-start)*1000
    m.validate_schedule(instance, selected)
    # The execution view has less restrictive nominal rates and setup. A
    # padded booking must still pass the original contact/ledger validator.
    m.validate_schedule(nominal, executed)
    holdout = Trials((SEED,pair_key,'test'), SIZES[2], stress, PLACEMENT)
    admitted = len(executed)
    priorities = {t['id']:t['priority'] for t in instance['tasks']}
    offered = len(priorities)
    assert offered == admitted + sum(counts.values())
    delivered = points = misses = failed_seconds = 0.
    for plan in executed:
        losses = plan_losses(nominal, plan, holdout)
        ok = success(losses)
        delivered += int(ok.sum())
        points += int(ok.sum())*priorities[plan.task_id]
        misses += int((~ok).sum())
        failed_seconds += float(losses[~ok].sum())
    return dict(offered=offered, admitted=admitted, admission_fraction=admitted/offered,
                admitted_without_gate=None if uses_gate else admitted,
                certified=admitted if uses_gate else None, **counts,
                on_time_of_offered=delivered/(SIZES[2]*offered),
                on_time_of_admitted=delivered/(SIZES[2]*admitted) if admitted else None,
                delivered_priority=points/SIZES[2],
                failed_examples=int(misses),
                mean_slot_shortfall_s_if_failed=failed_seconds/misses if misses else None,
                relayed_requests=sum(bool(p.relays) for p in executed), planning_ms=runtime)


def paired_statistics(rows):
    """Bootstrap over separately seeded workloads, not over their requests."""
    comparisons = [(p, ref) for p in POLICIES[1:] for ref in POLICIES[:2] if p != ref]
    comparisons.append(('reliability_tail', 'reliability'))
    for mode in ('whole','shared'):
        for gen in HEADROOM:
            lookup = {(r['case'],r['policy']):r['on_time_of_offered'] for r in rows
                      if r['family']=='synthetic' and r['mode']==mode and r['generator']==gen}
            for policy, ref in comparisons:
                delta = np.array([100*(lookup[f's{i:02}',policy]-lookup[f's{i:02}',ref])
                                  for i in range(SYNTHETIC_CASES)])
                draws = np.random.default_rng(SEED+5).choice(
                    delta, size=(BOOTSTRAPS,len(delta)), replace=True).mean(axis=1)
                lo, hi = np.quantile(draws,[.025,.975])
                yield dict(mode=mode,generator=gen,policy=policy,comparator=ref,
                           paired_workloads=len(delta),mean_delta_pp=delta.mean(),
                           lower95_pp=lo,upper95_pp=hi,median_delta_pp=np.median(delta),
                           wins=int(sum(delta>1e-9)),ties=int(sum(abs(delta)<=1e-9)),
                           losses=int(sum(delta < -1e-9)))


def main():
    import csv

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path,required=True,help='A new, nonexisting directory')
    args = parser.parse_args()
    args.out.mkdir(parents=True,exist_ok=False)
    physics = json.loads((CODE/'parameters/full_track_physics.json').read_text())
    rows, sources = [], {}

    def evaluate(nominal, family, case, payload=None):
        for mode in ('whole','shared'):
            view = dict(nominal)
            if mode == 'shared':
                view['downlink_guard_seconds'] = 10
            pair_key = family, case, payload, mode
            for gen, headroom in HEADROOM.items():
                for policy in POLICIES:
                    result = schedule(view, policy, headroom, pair_key)
                    rows.append(dict(family=family, case=case, payload_gb=payload,
                                     mode=mode, generator=gen, policy=policy, **result))
        print(f'{family} {case} {payload or "mixed"} complete',flush=True)

    for i in range(SYNTHETIC_CASES):
        evaluate(synthetic_case(i,physics), 'synthetic', f's{i:02}')
    with tempfile.TemporaryDirectory() as tmp:
        view = Path(tmp)/'view.json'
        for case in ('three','twenty'):
            raw = (CODE/f'data/consistent_contacts/{case}/geometry.json').read_bytes()
            sources[case] = hashlib.sha256(raw).hexdigest()
            view.write_text(json.dumps(transformed(json.loads(raw),1,True,.1,physics)))
            for payload in (.01,3.):
                nominal = m.load_instance(view)
                for task in nominal['tasks']:
                    task['atoms'][0]['volume'] = payload
                evaluate(nominal, 'existing_geometry',case,payload)

    def write(name, records):
        with (args.out/name).open('x',newline='') as f:
            writer = csv.DictWriter(f, fieldnames=list(records[0]))
            writer.writeheader()
            writer.writerows(records)

    write('policy_results.csv', rows)
    write('paired_synthetic_intervals.csv',list(paired_statistics(rows)))
    manifest = dict(run_id=RUN_ID, seed=SEED, headroom={k:asdict(v) for k,v in HEADROOM.items()},
                    earliest_ordering='lifetime', policies=POLICIES,
                    stress=asdict(STRESSES['moderate']), simulation_model=PLACEMENT,
                    synthetic_workloads=SYNTHETIC_CASES, resamples=BOOTSTRAPS,
                    sizes=dict(zip(('selection','certification','test'),SIZES)),
                    target=TARGET, confidence=.95, tail_level=.95, nominal_shared_setup_s=10,
                    physics=physics, existing_geometry_sha256=sources,
                    source_sha256={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in (
                        Path(__file__), Path(__file__).with_name('run_reliability_pilot.py'),
                        Path(m.__file__), Path(batch.__file__))})
    (args.out/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')


if __name__ == '__main__':
    main()
