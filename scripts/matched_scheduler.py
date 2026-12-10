"""Auditable revision of RACS with a common candidate pool for every selector.

Time is integer seconds, volume is decimal GB, and rate is Gbit/s. Supplied
contact endpoints are hard bounds. This is a batch planning model: all requests
are known in advance; their release times constrain execution, not knowledge.
The original experiment scripts remain a record of the submitted version.
"""
from __future__ import annotations

from collections import defaultdict
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
import json
import math
from pathlib import Path
import time

import numpy as np

from parameter_registry import (
    LEGACY_DEADLINE_FLOOR_SECONDS,
    LEGACY_MARGIN_CONFIG,
    LEGACY_REFERENCE_WEIGHTS,
    REPORTING_PRIORITY_BANDS,
    STRESS_PROFILES,
    MarginConfig,
    StressProfile,
)

# Exact reproduction settings for the earlier fixed-score experiment.  New RACS
# evaluations must pass weights selected without access to their evaluation
# group.  There is intentionally no silent algorithmic default.
REFERENCE_WEIGHTS = dict(LEGACY_REFERENCE_WEIGHTS)
SELECTORS = ('earliest', 'margin', 'congestion', 'random', 'racs')


def timestamp(value):
    return datetime.fromisoformat(value.replace('Z', '+00:00')).timestamp()


@dataclass
class Ledger:
    busy: dict = field(default_factory=dict)
    storage: dict = field(default_factory=dict)

    def clone(self):
        return Ledger({k: list(v) for k, v in self.busy.items()},
                      {k: list(v) for k, v in self.storage.items()})


@dataclass
class Plan:
    task_id: str
    observations: list
    deliveries: list
    relays: list
    reservations: list
    events: list
    completion: int
    volume: float
    capacity: float
    margin: float
    congestion: float
    risk: float
    spread: float
    delay: float
    variant: str

    def features(self):
        return [self.margin, self.congestion, self.risk, self.spread,
                len(self.relays), self.delay, self.volume,
                sum(e-b for _, b, e in self.reservations) / 3600,
                len(self.deliveries)]


def load_instance(path, stress='base', *, stress_profile=None,
                  deadline_floor_seconds=LEGACY_DEADLINE_FLOOR_SECONDS,
                  margin_config=LEGACY_MARGIN_CONFIG):
    """Load one benchmark instance under an explicit controlled transformation.

    ``deadline_floor_seconds=60`` reproduces the earlier experiment.  Robustness
    runs must pass the floor explicitly and report ``deadline_floor_clips``.
    ``stress_profile`` may replace a named profile but is never inferred from
    evaluation outcomes.
    """
    data = json.loads(Path(path).read_text())
    start = timestamp(data['config']['start_utc'])
    if stress_profile is None:
        if stress not in STRESS_PROFILES:
            raise ValueError(f'Unknown stress profile: {stress}')
        profile = STRESS_PROFILES[stress]
    elif isinstance(stress_profile, StressProfile):
        profile = stress_profile.validate()
    else:
        profile = StressProfile(**stress_profile).validate()
    if deadline_floor_seconds < 1:
        raise ValueError('deadline_floor_seconds must be at least one second')
    if not isinstance(margin_config, MarginConfig):
        margin_config = MarginConfig(**margin_config)
    margin_config.validate()
    deadline_factor = profile.deadline_factor
    bandwidth_factor = profile.bandwidth_factor
    volume_factor = profile.volume_factor
    tasks = []
    atoms = {}
    deadline_floor_clips = 0
    for raw in data['tasks']:
        arrival = int(timestamp(raw['arrival_time']) - start)
        deadline = int(timestamp(raw['deadline']) - start)
        transformed_lifetime = int((deadline-arrival)*deadline_factor)
        deadline_floor_clips += transformed_lifetime < deadline_floor_seconds
        task = dict(id=raw['id'], priority=int(raw['priority']), arrival=arrival,
                    deadline=arrival + max(deadline_floor_seconds, transformed_lifetime),
                    atoms=[dict(id=a['id'], duration=int(a['duration']),
                                volume=float(a['vol_gb'])*volume_factor)
                           for a in raw['atomic_tasks']])
        tasks.append(task)
        atoms.update({a['id']: a for a in task['atoms']})
    obs, downlinks, isl = defaultdict(list), defaultdict(list), defaultdict(list)
    discarded = 0
    for w in data['windows']['obs']:
        b, e = int(timestamp(w['start'])-start), int(timestamp(w['end'])-start)
        if e-b < atoms[w['atomic_task_id']]['duration']:
            discarded += 1
            continue
        obs[w['atomic_task_id']].append((w['sat_id'], b, e))
    for w in data['windows']['s2g']:
        b, e = int(timestamp(w['start'])-start), int(timestamp(w['end'])-start)
        rate = float(w['bandwidth_gbps'])*bandwidth_factor
        if e > b and rate > 0:
            downlinks[w['sat_id']].append((str(w['gs_id']), b, e, rate))
    for w in data['windows']['isl']:
        b, e = int(timestamp(w['start'])-start), int(timestamp(w['end'])-start)
        rate = float(w.get('capacity_gbps', 0))
        if e > b and rate > 0:
            isl[w['s1']].append((w['s2'], b, e, rate))
            isl[w['s2']].append((w['s1'], b, e, rate))
    for rows in obs.values(): rows.sort(key=lambda x: (x[1], x[0], x[2]))
    for rows in downlinks.values(): rows.sort(key=lambda x: (x[1], x[0]))
    for rows in isl.values(): rows.sort(key=lambda x: (x[1], x[0]))
    return dict(name=data['instance_name'], stress=stress, tasks=tasks, obs=obs,
                downlinks=downlinks, isl=isl, raw=data,
                storage={s['id']:float(s['storage_gb']) for s in data['satellites']},
                satellites=len(data['satellites']), discarded_obs=discarded,
                stress_profile=profile, margin_config=margin_config,
                deadline_floor_seconds=deadline_floor_seconds,
                deadline_floor_clips=deadline_floor_clips)


def available(ledger, keys, b, e):
    return all(not (b < y and x < e) for k in keys for x,y in ledger.busy.get(k, []))


def first_slot(ledger, keys, b, e, duration):
    """Find an uninterrupted interval without extending a contact endpoint."""
    for x,y in sorted(pair for k in keys for pair in ledger.busy.get(k, [])):
        if b+duration <= x: break
        if b < y and x < b+duration: b = y
    return (b, b+duration) if b+duration <= e else None


def reserve(ledger, keys, b, e, records):
    for k in keys:
        ledger.busy.setdefault(k, []).append((b,e))
        records.append((k,b,e))


def buffer_valid(instance, ledger, events):
    merged = {k:list(v) for k,v in ledger.storage.items()}
    for sat,t,amount in events: merged.setdefault(sat, []).append((t,amount))
    for sat, rows in merged.items():
        # All simultaneous events are aggregated; intervals use [start,end).
        at_time = defaultdict(float)
        for t,amount in rows: at_time[t] += amount
        level = 0.
        for t in sorted(at_time):
            level += at_time[t]
            if level < -1e-7 or level > instance['storage'][sat]+1e-7: return False
    return True


def free_segments(ledger, keys, begin, end):
    """Joint idle intervals of the transmitting satellite and ground antenna."""
    for x, y in sorted(pair for k in keys for pair in ledger.busy.get(k, [])):
        if x >= end:
            break
        if x > begin:
            yield begin, x
        begin = max(begin, y)
        if begin >= end:
            return
    if begin < end:
        yield begin, end


def link_factor(instance, link):
    factor = float(instance.get('raw', {}).get('physics', {}).get(link+'_capacity_factor', 1.))
    if not 0 < factor <= 1:
        raise ValueError('Capacity factor outside (0,1]')
    return factor


def direct_delivery(instance, sat, volume, ready, deadline, ledger, mode, single):
    local = ledger.clone()
    chosen, records, events = [], [], []
    remaining = volume
    windows = instance['downlinks'].get(sat, [])
    if mode == 'capacity': windows = sorted(windows, key=lambda w: (-w[3]*(w[2]-w[1]),w[1]))
    for gs,b,e,rate in windows:
        # Whole-window reservation is conservative and identical across policies.
        keys = ('sat:'+sat, 'gs:'+gs)
        guard = instance.get('downlink_guard_seconds')
        if instance.get('whole_pass_with_setup', False):
            # Reserve the entire pass while charging setup before transmission.
            # This separates whole-pass granularity from the no-setup control.
            factor = link_factor(instance, 's2g')
            if b < ready or e > deadline or not available(local, keys, b, e):
                continue
            tx_seconds = max(0, int(e - b - guard))
            usable = tx_seconds * rate * factor / 8
            if usable <= 0 or (single and usable + 1e-9 < remaining):
                continue
            amount = min(remaining, usable)
            finish = b + guard + max(1, math.ceil(8 * amount / (rate * factor) - 1e-12))
            if finish > e:
                continue
            reserve(local, keys, b, e, records)
            # Keep the reservation start in the delivery record so downstream
            # capacity accounting subtracts setup exactly once.
            chosen.append((sat, gs, b, finish, rate, amount))
            events.append((sat, finish, -amount))
            remaining -= amount
            if remaining <= 1e-9:
                return local, chosen, records, events
            continue
        if guard is not None:
            factor = link_factor(instance, 's2g')
            token = (f'pass:{sat}:{gs}:{b}:{e}',)
            exclusive = instance.get('one_per_pass', False)
            if exclusive and not available(local, token, b, e):
                continue
            for start, stop in free_segments(local, keys, max(b,ready), min(e,deadline)):
                start += instance.get('slot_offset', 0)
                usable = (stop-start-guard)*rate*factor/8
                if usable <= 0 or (single and usable < remaining):
                    continue
                amount = min(remaining, usable)
                finish = start + guard + max(1, math.ceil(8*amount/(rate*factor)-1e-12))
                reserve(local, keys, start, finish, records)
                if exclusive:
                    reserve(local, token, b, e, records)
                chosen.append((sat,gs,start,finish,rate,amount))
                events.append((sat,finish,-amount))
                remaining -= amount
                if remaining <= 1e-9:
                    return local,chosen,records,events
                if exclusive:
                    break
            continue
        if b < ready or e > deadline or not available(local,keys,b,e): continue
        capacity = link_factor(instance, 's2g')*rate*(e-b)/8
        if single and capacity+1e-9 < remaining: continue
        amount = min(remaining,capacity)
        reserve(local,keys,b,e,records)
        chosen.append((sat,gs,b,e,rate,amount))
        events.append((sat,e,-amount))
        remaining -= amount
        if remaining <= 1e-9: return local,chosen,records,events
    return None


def delivery(instance, sat, volume, ready, deadline, ledger, mode, single):
    direct = direct_delivery(instance,sat,volume,ready,deadline,ledger,mode,single)
    if direct is not None and not instance.get('force_relay'): return (*direct, [])
    if single: return None
    # Store-and-forward one-hop fallback consumes both satellites during ISL.
    for relay,b,e,rate in instance['isl'].get(sat, []):
        keys = ('sat:'+sat, 'sat:'+relay, 'isl:'+':'.join(sorted((sat,relay))))
        interval = first_slot(ledger, keys, max(ready,b), min(deadline,e),
                              math.ceil(8*volume/(rate*link_factor(instance,'isl'))-1e-12))
        if interval is None: continue
        rb,re = interval
        local, records = ledger.clone(), []
        reserve(local,keys,rb,re,records)
        relayed = direct_delivery(instance,relay,volume,re,deadline,local,mode,False)
        if relayed is not None:
            next_ledger,chosen,dlrecords,events = relayed
            events = [(sat,re,-volume),(relay,re,volume)] + events
            return next_ledger,chosen,records+dlrecords,events,[(sat,relay,rb,re,rate,volume)]
    return None


def build_plan(instance, task, ledger, variant, force_sat=None):
    """One bounded greedy construction; alternatives share the same generator."""
    obs_mode, dl_mode = variant
    local = ledger.clone()
    records, observations, events, relays, deliveries = [], [], [], [], []
    volumes, ready = defaultdict(float), defaultdict(int)
    for atom in sorted(task['atoms'], key=lambda a: (-a['duration'],a['id'])):
        choices = []
        # Scan all supplied contacts for this atom: no top-k or fleet-size cap.
        # Batch planning includes future windows, not just visibility at arrival.
        for sat,b,e in instance['obs'].get(atom['id'], []):
            if force_sat is not None and sat != force_sat: continue
            interval = first_slot(local, ('sat:'+sat,), max(b,task['arrival']),
                                  min(e,task['deadline']), atom['duration'])
            if interval is None: continue
            x,y = interval
            load = sum(v-u for u,v in local.busy.get('sat:'+sat, []))
            if obs_mode == 'earliest': key = (y,load,sat)
            elif obs_mode == 'load': key = (load,y,sat)
            elif instance.get('downlink_guard_seconds') is not None:
                # Rank by the actual direct construction for accumulated data
                # on this observer. A pass can straddle readiness or deadline.
                direct = direct_delivery(instance, sat, volumes.get(sat, 0.)+atom['volume'],
                                         max(ready.get(sat, 0), y), task['deadline'],
                                         local, dl_mode, force_sat is not None)
                finish = max(d[3] for d in direct[1]) if direct else math.inf
                key = (finish,y,load,sat)
            else:
                next_dl = min((de for _,db,de,_ in instance['downlinks'].get(sat, [])
                               if db >= y and de <= task['deadline']), default=10**12)
                key = (next_dl,y,load,sat)
            choices.append((key,sat,x,y))
        if not choices: return None
        _,sat,b,e = min(choices)
        reserve(local,('sat:'+sat,),b,e,records)
        observations.append((atom['id'],sat,b,e,atom['volume']))
        events.append((sat,e,atom['volume']))
        volumes[sat] += atom['volume']; ready[sat] = max(ready[sat],e)
    for sat in sorted(volumes):
        found = delivery(instance,sat,volumes[sat],ready[sat],task['deadline'],
                         local,dl_mode,force_sat is not None)
        if found is None: return None
        local,ds,rs,es,rels = found
        records.extend(rs); events.extend(es); relays.extend(rels); deliveries.extend(ds)
    if not deliveries or not buffer_valid(instance,ledger,events): return None
    completion = max(d[3] for d in deliveries)
    volume = sum(volumes.values())
    capacity = sum((d[3]-d[2]-instance.get('downlink_guard_seconds',0))*d[4]/8 for d in deliveries)
    sigmoid = lambda x: 1/(1+math.exp(-min(60,max(-60,x))))
    # Margin hyperparameters affect ranking only, never feasibility.  The old
    # ``margin_scales`` key remains accepted for exact archive reproduction.
    config = instance.get('margin_config', LEGACY_MARGIN_CONFIG)
    if 'margin_scales' in instance:
        config = MarginConfig(*instance['margin_scales'], time_mix=config.time_mix)
    if not isinstance(config, MarginConfig):
        config = MarginConfig(**config)
    config.validate()
    time_term = sigmoid((task['deadline']-completion)/config.time_scale_seconds)
    capacity_term = sigmoid((capacity-volume)/config.capacity_scale_gb)
    # The computed complement is one ULP below 0.45 and can break legacy ties.
    capacity_mix = 0.45 if config == LEGACY_MARGIN_CONFIG else 1 - config.time_mix
    margin = config.time_mix*time_term + capacity_mix*capacity_term
    congestion = volume/max(capacity,1e-9)
    return Plan(task['id'],observations,deliveries,relays,records,events,completion,
                volume,capacity,margin,congestion,min(1,congestion)*(1-margin),
                len(volumes)/len(task['atoms']), (completion-task['arrival'])/3600,
                '-'.join(variant)+(('-'+force_sat) if force_sat else ''))


def candidate_plans(instance, task, ledger, single=False):
    plans, seen = [], set()
    variants = [('earliest','early'),('load','early'),('delivery','early'),
                ('earliest','capacity'),('load','capacity'),('delivery','capacity')]
    if single:
        satellites = sorted(set(s for s,_,_ in instance['obs'].get(task['atoms'][0]['id'],[])))
        specs = [(('earliest','early'),s) for s in satellites]
    else: specs = [(v,None) for v in variants]
    for variant,sat in specs:
        plan = build_plan(instance,task,ledger,variant,sat)
        if plan is None: continue
        key = (tuple(plan.observations),tuple(plan.deliveries),tuple(plan.relays))
        if key not in seen: plans.append(plan); seen.add(key)
    return plans


def score(plan, weights):
    if weights is None:
        raise ValueError('RACS weights must be supplied from a declared development-only selection.')
    if set(weights) != set(REFERENCE_WEIGHTS):
        raise ValueError(f'RACS weights must contain exactly {tuple(REFERENCE_WEIGHTS)}')
    if not all(np.isfinite(v) and v >= 0 for v in weights.values()):
        raise ValueError('RACS weights must be finite and nonnegative.')
    if not any(weights.values()):
        raise ValueError('At least one RACS weight must be positive.')
    w = weights
    # Priority and urgency are constant across plans of one task, so they cancel.
    return (w['margin']*plan.margin + w['spread']*plan.spread
            -w['congestion']*plan.congestion -w['risk']*plan.risk
            -w['relay']*len(plan.relays) -w['delay']*plan.delay)


def select(plans, policy, rng, weights=None, model=None):
    if policy == 'random': return plans[int(rng.integers(len(plans)))]
    if policy == 'learned': values = model.predict([p.features() for p in plans])
    else:
        # The common tie-break below prefers earlier completion, then variant.
        fn = {'fewest_relays':lambda p:-len(p.relays),
              'earliest':lambda p:-p.completion, 'margin':lambda p:p.margin,
              'congestion':lambda p:-p.congestion, 'racs':lambda p:score(p,weights)}[policy]
        values = [fn(p) for p in plans]
    return max(zip(values,plans),key=lambda vp:(vp[0],-vp[1].completion,vp[1].variant))[1]


def commit(plan, ledger):
    for key,b,e in plan.reservations: ledger.busy.setdefault(key, []).append((b,e))
    for sat,t,amount in plan.events: ledger.storage.setdefault(sat, []).append((t,amount))


def ordered_tasks(instance, order='lifetime'):
    """Return a deterministic request order for the ordering ablation.

    ``lifetime`` is the primary protocol used by the paper. The alternatives
    intentionally change only request order; candidate generation, feasibility
    checks, and plan selection remain unchanged.
    """
    if order == 'lifetime':
        key = lambda t: (t['deadline'] - t['arrival'], -t['priority'],
                         sum(a['volume'] for a in t['atoms']), t['id'])
    elif order == 'priority':
        key = lambda t: (-t['priority'], t['deadline'] - t['arrival'],
                         sum(a['volume'] for a in t['atoms']), t['id'])
    elif order == 'deadline':
        key = lambda t: (t['deadline'], -t['priority'], t['arrival'], t['id'])
    elif order == 'volume':
        key = lambda t: (sum(a['volume'] for a in t['atoms']),
                         t['deadline'] - t['arrival'], -t['priority'], t['id'])
    else:
        raise ValueError(f'Unknown request order: {order}')
    return sorted(instance['tasks'], key=key)


def validate_schedule(instance, plans):
    """Independent post-run checks of contacts, payload, buffers and resources."""
    ledger = Ledger()
    tasks = {t['id']:t for t in instance['tasks']}
    assert len({p.task_id for p in plans}) == len(plans)
    for p in plans:
        t = tasks[p.task_id]; atoms = {a['id']:a for a in t['atoms']}
        assert {o[0] for o in p.observations} == set(atoms)
        assert len(p.observations) == len(atoms)
        expected_events,expected_reservations,ready_events = [],[],[]
        for aid,sat,b,e,amount in p.observations:
            assert e-b == atoms[aid]['duration'] and b >= t['arrival']
            assert abs(amount-atoms[aid]['volume']) < 1e-9
            assert any(s==sat and wb<=b and e<=we for s,wb,we in instance['obs'][aid])
            expected_events.append((sat,e,amount));expected_reservations.append(('sat:'+sat,b,e))
            ready_events.append((sat,e,amount))
        assert abs(p.volume-sum(a['volume'] for a in atoms.values())) < 1e-7
        assert abs(sum(d[5] for d in p.deliveries)-p.volume) < 1e-7
        for sat,relay,b,e,rate,volume in p.relays:
            assert any(r==relay and wb<=b and e<=we and rate==wr
                       for r,wb,we,wr in instance['isl'][sat])
            assert volume <= (e-b)*rate*link_factor(instance,'isl')/8+1e-9
            expected_events.extend([(sat,e,-volume),(relay,e,volume)])
            ready_events.extend([(sat,b,-volume),(relay,e,volume)])
            for key in ('sat:'+sat,'sat:'+relay,'isl:'+':'.join(sorted((sat,relay)))):
                expected_reservations.append((key,b,e))
        for sat,gs,b,e,rate,amount in p.deliveries:
            if instance.get('whole_pass_with_setup', False):
                windows = [(wb,we) for g,wb,we,r in instance['downlinks'][sat]
                           if g==gs and wb==b and b<e<=we and r==rate]
                assert len(windows)==1, 'Whole-pass setup requires an unambiguous source pass'
                wb,we = windows[0]
                usable = e-b-instance['downlink_guard_seconds']
                assert amount <= usable*rate*instance['raw']['physics']['s2g_capacity_factor']/8+1e-9
                expected_reservations.extend([('sat:'+sat,wb,we),('gs:'+gs,wb,we)])
            elif 'downlink_guard_seconds' in instance:
                assert any(g==gs and wb<=b<e<=we and r==rate
                           for g,wb,we,r in instance['downlinks'][sat])
                usable = e-b-instance['downlink_guard_seconds']
                assert amount <= usable*rate*instance['raw']['physics']['s2g_capacity_factor']/8+1e-9
                if instance.get('one_per_pass'):
                    windows = [(wb,we) for g,wb,we,r in instance['downlinks'][sat]
                               if g==gs and wb<=b<e<=we and r==rate]
                    assert len(windows)==1, 'Exclusive control needs unambiguous source passes'
                    wb,we = windows[0]
                    expected_reservations.append((f'pass:{sat}:{gs}:{wb}:{we}',wb,we))
            else:
                assert (gs,b,e,rate) in instance['downlinks'][sat]
                assert amount <= (e-b)*rate*link_factor(instance,'s2g')/8+1e-9
            assert amount > 0 and amount <= (e-b)*rate/8+1e-9 and e <= t['deadline']
            actual_start = b + instance.get('downlink_guard_seconds', 0)
            ready_events.append((sat,actual_start,-amount))
            expected_events.append((sat,e,-amount))
            if not instance.get('whole_pass_with_setup', False):
                expected_reservations.extend([('sat:'+sat,b,e),('gs:'+gs,b,e)])
        assert p.completion == max(d[3] for d in p.deliveries)
        assert Counter(p.events)==Counter(expected_events)
        assert Counter(p.reservations)==Counter(expected_reservations)
        # Debit payload at transmission START to reject sending unavailable data.
        # A satellite may send its own tile before receiving a different tile.
        assert buffer_valid(instance,Ledger(),ready_events)
        # Storage balance rejects delivery before observation and double delivery.
        assert buffer_valid(instance,Ledger(),p.events)
        for key,b,e in p.reservations:
            assert b < e and available(ledger,(key,),b,e), (p.task_id,key,b,e)
            ledger.busy.setdefault(key, []).append((b,e))
        assert buffer_valid(instance,ledger,p.events)
        for sat,tm,v in p.events: ledger.storage.setdefault(sat, []).append((tm,v))
    for events in ledger.storage.values(): assert abs(sum(v for _,v in events)) < 1e-7


def evaluate(instance, policy='racs', single=False, seed=0, weights=None, model=None,
             priority_bands=REPORTING_PRIORITY_BANDS, plan_filter=None,
             order='lifetime'):
    ledger, accepted = Ledger(), []
    rng = np.random.default_rng(seed)
    candidate_count = 0
    tick = time.perf_counter()
    for task in ordered_tasks(instance, order=order):
        plans = candidate_plans(instance,task,ledger,single)
        if plan_filter is not None:
            plans = [plan for plan in plans if plan_filter(instance, plan)]
        candidate_count += len(plans)
        if plans:
            chosen = select(plans,policy,rng,weights,model)
            commit(chosen,ledger); accepted.append(chosen)
    elapsed = 1000*(time.perf_counter()-tick)
    validate_schedule(instance,accepted)
    tasks = instance['tasks']; accepted_ids = {p.task_id for p in accepted}
    class_rates = []
    for lo,hi in priority_bands:
        group = [t for t in tasks if lo<=t['priority']<=hi]
        if group: class_rates.append(sum(t['id'] in accepted_ids for t in group)/len(group))
    fairness = sum(class_rates)**2/(len(class_rates)*sum(r*r for r in class_rates)) if any(class_rates) else 0.
    row = dict(instance=instance['name'], stress=instance['stress'], satellites=instance['satellites'],
               policy=('single_' if single else 'full_')+policy, seed=seed,
               tasks=len(tasks), completed=len(accepted), missed=len(tasks)-len(accepted),
               completion=len(accepted)/len(tasks), miss=1-len(accepted)/len(tasks),
               reward=sum(t['priority'] for t in tasks if t['id'] in accepted_ids)/sum(t['priority'] for t in tasks),
               congestion=float(np.mean([p.congestion for p in accepted])) if accepted else np.nan,
               fairness=fairness,runtime_ms=elapsed,candidates=candidate_count,
               request_order=order,
               relay_uses=sum(len(p.relays) for p in accepted),
               deadline_floor_seconds=instance.get('deadline_floor_seconds'),
               deadline_floor_clips=instance.get('deadline_floor_clips', 0),
               priority_completion=json.dumps({
                   str(priority): sum(t['id'] in accepted_ids for t in tasks if t['priority']==priority)
                   / sum(t['priority']==priority for t in tasks)
                   for priority in sorted({t['priority'] for t in tasks})
               }, sort_keys=True))
    return row,accepted
