"""Generic capture-first + bounded earliest-arrival contact routing, not CGS/CGR.

Only aggregate results and fingerprints are exported. Restricted geometry and
request-level schedules are read/validated in memory, never redistributed.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from dataclasses import asdict, replace
import csv
import hashlib
import json
import math
from pathlib import Path
import platform
import tempfile
import time

import matched_scheduler as m
import rolling_horizon_batch_scheduler as batch
from run_full_track_regime_sweep import transformed


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_GEOMETRY = ROOT.parent / 'Code_and_Manuscript/data/consistent_contacts/twenty/geometry.json'
GEOMETRY_SHA256 = '9e5858111430b631f86c3282c604d7551c4b4cce4a44a5a7054f8d91b050a6c6'
POLICIES = ('racs', 'earliest', 'capture_first')
EPS = 1e-7


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def empty_plan(task: dict, observation: tuple) -> m.Plan:
    _, sat, begin, end, volume = observation
    return m.Plan(task['id'], [observation], [], [], [('sat:'+sat, begin, end)],
                  [(sat, end, volume)], end, volume, 0., 0., 0., 0., 1.,
                  (end-task['arrival'])/3600, 'capture-first')


def capture(instance: dict, task: dict, ledger: m.Ledger) -> tuple[m.Plan | None, str]:
    """Earliest free observation per window; never inspect delivery contacts."""
    if len(task['atoms']) != 1:
        raise ValueError('This bounded comparison requires one atom per task')
    atom, = task['atoms']
    candidates = []
    for sat, begin, end in instance['obs'].get(atom['id'], []):
        slot = m.first_slot(ledger, ('sat:'+sat,), max(begin, task['arrival']),
                            min(end, task['deadline']), atom['duration'])
        if slot:
            b, e = slot
            load = sum(y-x for x, y in ledger.busy.get('sat:'+sat, []))
            candidates.append(((e, load, sat, b), empty_plan(
                task, (atom['id'], sat, b, e, atom['volume']))))
    buffer_blocked = False
    for _, plan in sorted(candidates, key=lambda row: row[0]):
        if not batch.physics_feasible(instance, plan):
            continue
        if not m.buffer_valid(instance, ledger, plan.events):
            buffer_blocked = True
            continue
        return plan, 'captured'
    return None, 'buffer_blocked' if buffer_blocked else 'capture_unavailable'


def route_key(plan: m.Plan) -> tuple:
    return (plan.completion, len(plan.relays), tuple(plan.relays), tuple(plan.deliveries))


def earliest_event_boundary_starts(ledger: m.Ledger, source: str, relay: str,
                                  begin: int, end: int, duration: int) -> list[int]:
    """Return exact earliest integer starts at which buffer feasibility can change.

    Between storage-event epochs, both satellites' buffered volumes are
    constant. Therefore, after the first resource-free start, only a transfer
    finishing at a storage-event epoch can change feasibility. This preserves
    the exhaustive integer-second result without iterating through every second.
    """
    latest = end - duration
    if begin > latest:
        return []
    starts = {begin}
    for sat in (source, relay):
        for epoch, _ in ledger.storage.get(sat, []):
            start = epoch - duration
            if begin <= start <= latest:
                starts.add(start)
    return sorted(starts)


def route(instance: dict, task: dict, captured: m.Plan, ledger: m.Ledger) -> m.Plan | None:
    """Find the earliest feasible direct or one-hop route from a capture.

    The capture is ALREADY committed. Trials add only routing reservations and
    events. Ground contacts must be uniform-rate and nonoverlapping per satellite;
    on this domain greedy earliest free segments minimize downstream arrival.
    Relay starts are checked at resource-free starts and storage-event boundaries,
    which are the only times the integer-second feasibility state can change.
    """
    _, source, _, ready, volume = captured.observations[0]
    deadline = task['deadline']
    best = None

    def consider(sat, at, trial, relay_records, relay_events, relays):
        nonlocal best
        found = m.direct_delivery(instance, sat, volume, at, deadline, trial, 'early', False)
        if found is None:
            return
        _, deliveries, records, events = found
        extra_events = relay_events + events
        if not m.buffer_valid(instance, ledger, extra_events):
            return
        plan = replace(captured, deliveries=deliveries, relays=relays,
                       reservations=captured.reservations + relay_records + records,
                       events=captured.events + extra_events,
                       completion=max(d[3] for d in deliveries), variant='capture-first-routed')
        if batch.physics_feasible(instance, plan) and (best is None or route_key(plan) < route_key(best)):
            best = plan

    consider(source, ready, ledger, [], [], [])
    for relay, begin, end, rate in instance['isl'].get(source, []):
        if relay == source:
            continue
        duration = max(1, math.ceil(8*volume/(rate*m.link_factor(instance, 'isl'))-1e-12))
        keys = ('sat:'+source, 'sat:'+relay, 'isl:'+':'.join(sorted((source, relay))))
        for b, e in m.free_segments(ledger, keys, max(ready, begin), min(deadline, end)):
            # Any finish >= current best cannot beat it: ground setup/payload
            # still takes positive time. This is a dominance bound, not a cap.
            last = min(e-duration, best.completion-duration-1 if best else e-duration)
            for start in earliest_event_boundary_starts(
                    ledger, source, relay, b, last+duration, duration):
                finish = start+duration
                local, records = ledger.clone(), []
                m.reserve(local, keys, start, finish, records)
                events = [(source, finish, -volume), (relay, finish, volume)]
                consider(relay, finish, local, records, events,
                         [(source, relay, start, finish, rate, volume)])
    return best


def routing_domain(instance: dict) -> None:
    """Reject cases outside the exact bounded downstream-search assumptions."""
    if instance.get('downlink_guard_seconds') != 10 or instance.get('one_per_pass', False):
        raise ValueError('Expected shared passes and exactly 10 seconds setup')
    for links in instance['downlinks'].values():
        if len({rate for _, _, _, rate in links}) > 1:
            raise ValueError('Earliest downstream routing requires uniform rates per satellite')
        rows = sorted(links, key=lambda w: w[1])
        if any(a[2] > b[1] for a, b in zip(rows, rows[1:])):
            raise ValueError('Overlapping downlink contacts are outside the bounded domain')
    if any(len(t['atoms']) != 1 for t in instance['tasks']):
        raise ValueError('Expected one atom per task')


def validate_state(instance: dict, states: list[m.Plan], ledger: m.Ledger) -> dict:
    """Reconstruct ALL retained work, including orphan captures and their tails."""
    tasks = {t['id']: t for t in instance['tasks']}
    if len({p.task_id for p in states}) != len(states):
        raise ValueError('Duplicate retained task')
    complete = [p for p in states if p.deliveries]
    m.validate_schedule(instance, complete)
    rebuilt = m.Ledger()
    orphan_volume = defaultdict(float)
    for plan in states:
        task = tasks[plan.task_id]
        if len(plan.observations) != 1 or len(task['atoms']) != 1:
            raise ValueError('Expected single-atom retained capture')
        atom, = task['atoms']
        aid, sat, b, e, volume = plan.observations[0]
        if not (aid == atom['id'] and e-b == atom['duration']
                and task['arrival'] <= b < e <= task['deadline']
                and math.isclose(volume, atom['volume'], abs_tol=1e-9, rel_tol=0)
                and math.isclose(plan.volume, volume, abs_tol=1e-9, rel_tol=0)
                and any(s == sat and wb <= b and e <= we
                        for s, wb, we in instance['obs'].get(aid, []))):
            raise ValueError('Invalid retained capture')
        if not batch.physics_feasible(instance, plan):
            raise ValueError('Retained physics violation')
        if not plan.deliveries:
            if (plan.relays or Counter(plan.reservations) != Counter([('sat:'+sat, b, e)])
                    or Counter(plan.events) != Counter([(sat, e, volume)])
                    or plan.completion != e):
                raise ValueError('Invalid capture-only state')
            orphan_volume[sat] += volume
        for key, b, e in plan.reservations:
            if not b < e or not m.available(rebuilt, (key,), b, e):
                raise ValueError('Retained resource conflict')
            rebuilt.busy.setdefault(key, []).append((b, e))
        for sat, epoch, amount in plan.events:
            rebuilt.storage.setdefault(sat, []).append((epoch, amount))
    for attr in ('busy', 'storage'):
        observed = {k: Counter(v) for k, v in getattr(ledger, attr).items() if v}
        expected = {k: Counter(v) for k, v in getattr(rebuilt, attr).items() if v}
        if observed != expected:
            raise ValueError('Ledger differs from retained state: '+attr)
    peak, tail = 0., 0.
    for sat in instance['storage']:
        epochs = defaultdict(float)
        for epoch, amount in rebuilt.storage.get(sat, []):
            epochs[epoch] += amount
        level = 0.
        for epoch in sorted(epochs):
            level += epochs[epoch]
            if not -EPS <= level <= instance['storage'][sat]+EPS:
                raise ValueError('Retained buffer violation')
            peak = max(peak, level)
        if not math.isclose(level, orphan_volume[sat], abs_tol=EPS, rel_tol=0):
            raise ValueError('Orphan buffer tail not conserved')
        tail += level
    return dict(validated=True, completed_validated=len(complete),
                capture_only_validated=len(states)-len(complete),
                peak_satellite_buffer_gb=peak, final_buffer_gb=tail)


def schedule(instance: dict, policy: str) -> tuple[list[m.Plan], dict]:
    if not __debug__:
        raise RuntimeError('Validation requires Python without -O')
    if policy not in POLICIES:
        raise ValueError('Unknown policy: '+policy)
    routing_domain(instance)
    ledger, states = m.Ledger(), []
    counts = Counter()
    for task in m.ordered_tasks(instance):
        if policy != 'capture_first':
            candidates = [p for p in m.candidate_plans(instance, task, ledger)
                          if batch.physics_feasible(instance, p)]
            if candidates:
                chosen = m.select(candidates, policy, None,
                                  m.REFERENCE_WEIGHTS if policy == 'racs' else None)
                m.commit(chosen, ledger)
                states.append(chosen)
            continue
        chosen, reason = capture(instance, task, ledger)
        counts[reason] += 1
        if chosen is None:
            continue
        m.commit(chosen, ledger)
        routed = route(instance, task, chosen, ledger)
        if routed is not None:
            # Never commit the capture twice. Routing failure retains it intact.
            m.commit(replace(routed, observations=[],
                             reservations=routed.reservations[len(chosen.reservations):],
                             events=routed.events[len(chosen.events):]), ledger)
            chosen = routed
        states.append(chosen)
    validation = validate_state(instance, states, ledger)
    priorities = {t['id']: t['priority'] for t in instance['tasks']}
    complete = [p for p in states if p.deliveries]
    return states, dict(tasks=len(instance['tasks']), captured=len(states), completed=len(complete),
                        orphan_captures=len(states)-len(complete),
                        delivered_priority=sum(priorities[p.task_id] for p in complete),
                        relay_requests=sum(bool(p.relays) for p in complete),
                        buffer_blocked=counts['buffer_blocked'],
                        capture_unavailable=counts['capture_unavailable'], **validation)


def verified_geometry(path: Path) -> tuple[dict, dict]:
    data = path.read_bytes()
    raw = json.loads(data)
    expected = json.loads((ROOT/'results/consistent_contacts/manifest.json').read_text())['twenty']
    windows_hash = digest(json.dumps(raw['windows'], sort_keys=True).encode())
    if (digest(data) != GEOMETRY_SHA256 or windows_hash != expected['window_sha256']
            or raw['config']['input_sha256'] != expected['source_sha256']
            or raw['config'].get('contact_model_version') != 'common-geometry-v2'
            or raw['config']['step_seconds'] != 10
            or len(raw['satellites']) != 20 or len(raw['tasks']) != 100):
        raise ValueError('Not the pinned archived 20-satellite common-geometry instance')
    return raw, dict(filename='geometry.json', schema='common-geometry-v2',
                     provider='EOS-Bench-derived archived common-geometry contacts', sha256=digest(data),
                     window_sha256=windows_hash, source_sha256=expected['source_sha256'],
                     windows={k: len(v) for k, v in raw['windows'].items()})


def run(geometry: Path, volumes: list[float], out: Path) -> None:
    raw, provenance = verified_geometry(geometry)
    physics_path = ROOT/'parameters/full_track_physics.json'
    physics = json.loads(physics_path.read_text())
    out.mkdir(parents=True, exist_ok=False)
    rows, cases = [], []
    with tempfile.TemporaryDirectory(prefix='racs-capture-first-') as tmp:
        path = Path(tmp)/'view.json'
        for profile, fraction in (('original', 0.), ('modified', .1)):
            view = transformed(raw, 1, True, fraction, physics)
            path.write_text(json.dumps(view))
            for volume in volumes:
                instance = m.load_instance(path)
                for task in instance['tasks']:
                    task['atoms'][0]['volume'] = volume
                instance['downlink_guard_seconds'] = 10
                instance['one_per_pass'] = False
                common = dict(profile=profile, payload_gb=volume, setup_s=10,
                              satellites=20, station=sorted({w['gs_id'] for w in view['windows']['s2g']})[0])
                cases.append(dict(common, urgent_fraction=fraction,
                                  task_order_sha256=digest(canonical([t['id'] for t in m.ordered_tasks(instance)])),
                                  effective_tasks_sha256=digest(canonical(instance['tasks'])),
                                  effective_contacts_sha256=digest(canonical(view['windows'])),
                                  deadline_floor_clips=instance['deadline_floor_clips']))
                for policy in POLICIES:
                    tick = time.perf_counter()
                    states, stats = schedule(instance, policy)
                    rows.append(dict(common, policy=policy, **stats,
                                     state_sha256=digest(canonical([asdict(p) for p in states])),
                                     runtime_s=time.perf_counter()-tick))
                    print(profile, volume, policy, stats, flush=True)
    csv_path = out/'summary.csv'
    with csv_path.open('x', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    sources = [Path(__file__), ROOT/'tests/test_capture_first_routing_comparison.py',
               Path(m.__file__), Path(batch.__file__),
               ROOT/'scripts/run_full_track_regime_sweep.py', ROOT/'scripts/parameter_registry.py',
               ROOT/'results/consistent_contacts/manifest.json', physics_path]
    manifest = dict(python=platform.python_version(), input=provenance, cases=cases,
                    physics=physics, reference_weights=m.REFERENCE_WEIGHTS,
                    request_order='lifetime (not FIFO)', seed=None, policies=list(POLICIES),
                    algorithm='per-request irreversible capture, then bounded earliest-arrival contact routing',
                    route_scope='direct or one complete-payload ISL, then possibly fragmented downlink',
                    relay_search='all feasible integer-second first-hop starts; strictly dominated late starts pruned',
                    capture_search='earliest resource-free interval per observation window, buffer and physics screened',
                    buffer_policy='orphans retained indefinitely; no deletion, expiry, retry or capture rollback',
                    physics_scope='existing plan-wise screen; no new cumulative battery or cross-task slew guard',
                    source_sha256={str(p.relative_to(ROOT)): digest(p.read_bytes()) for p in sources},
                    outputs_sha256={'summary.csv': digest(csv_path.read_bytes())},
                    restricted_data_policy='aggregate counts and hashes only; no task IDs, contact rows or schedules',
                    limitations=['Not a reproduction of Lowe CGS or exact CGR/SABR.',
                                 'Offline lifetime order, not a causal distributed DTN simulation.',
                                 'Same route depth/resources, different route search from existing RACS generator.',
                                 'Greedy capture uses earliest slot per window, not all delayed capture times.',
                                 'Single archived workload and deterministic stress views; no statistical generalization.'])
    (out/'manifest.json').write_text(json.dumps(manifest, indent=2, allow_nan=False)+'\n')


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--geometry', type=Path, default=DEFAULT_GEOMETRY)
    parser.add_argument('--volumes', type=float, nargs='+', default=[.01, 1., 3.])
    parser.add_argument('--out', type=Path, default=ROOT/'results/literature_routing/run')
    args = parser.parse_args()
    if len(set(args.volumes)) != len(args.volumes) or any(not math.isfinite(v) or v <= 0 for v in args.volumes):
        parser.error('--volumes must contain unique finite positive GB values')
    if args.out.exists():
        parser.error('--out must not already exist')
    run(args.geometry, args.volumes, args.out)


if __name__ == '__main__':
    main()
