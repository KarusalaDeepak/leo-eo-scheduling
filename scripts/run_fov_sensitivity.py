"""Vary only the nadir camera cone; audit paired ISL outcomes on both grids."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import platform
import tempfile

import numpy as np
import scipy

from run_consistent_contacts import ROOT, batch, direct_possible, imageable, m, rebuild, transformed


ANGLES = (30, 45, 60)
POLICIES = ('racs', 'earliest', 'fewest_relays', 'batch')
PROFILES = (0., .1)
MODES = ('shared', 'whole')


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def id_json(ids):
    return json.dumps(sorted(ids))


def outcome_sets(direct, relay, possible):
    """Separate a net completion change from substitutions and relay necessity."""
    gained = relay - direct
    lost = direct - relay
    necessary = relay - possible
    return gained, lost, necessary


def write_csv(path, rows):
    with path.open('x', newline='', encoding='utf-8') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('three', type=Path)
    parser.add_argument('twenty', type=Path)
    parser.add_argument('--step-seconds', required=True, type=int, choices=(1, 10))
    parser.add_argument('--reference', required=True, type=Path)
    parser.add_argument('--out', required=True, type=Path)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    reference = json.loads((args.reference/'manifest.json').read_text())
    with (args.reference/'request_audit.csv').open(newline='') as stream:
        baseline = {(r['case'], float(r['profile']), r['mode'], r['policy'], int(r['isl']), r['request']):
                    tuple(int(r[k]) for k in ('imageable', 'direct_possible', 'completed',
                                              'used_relay', 'needed_and_used'))
                    for r in csv.DictReader(stream)}
    physics_path = ROOT/'parameters/full_track_physics.json'
    physics = json.loads(physics_path.read_text())
    cases, summaries, audit = {}, [], []
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        view_path = tmp/'view.json'
        for name, source in (('three', args.three), ('twenty', args.twenty)):
            if hashlib.sha256(source.read_bytes()).hexdigest() != reference[name]['source_sha256']:
                raise ValueError(f'{name}: source does not match archived geometry')
            communication = None
            prior_sets = {}
            for angle in ANGLES:
                data, check, captures = rebuild(source, tmp, args.step_seconds, full_fov_deg=angle)
                windows = data['windows']
                actual = digest({k: windows[k] for k in ('s2g', 'isl')})
                if communication is not None and actual != communication:
                    raise ValueError(f'{name}: communication windows changed with camera cone')
                communication = actual
                complete_hash = digest(windows)
                if angle == 45 and complete_hash != reference[name]['window_sha256']:
                    raise ValueError(f'{name}: 45 degree cone does not reproduce archived windows')
                for profile in PROFILES:
                    for mode in MODES:
                        outputs = {}
                        for isl in (0, 1):
                            view_path.write_text(json.dumps(transformed(data, 1, bool(isl), profile, physics)))
                            view = m.load_instance(view_path)
                            for task in view['tasks']:
                                atom, = task['atoms']
                                atom['volume'] = .01
                            if mode == 'shared':
                                view['downlink_guard_seconds'] = 10
                            possible = direct_possible(view, mode == 'shared')
                            bound = imageable(view)
                            key = (profile, mode, isl)
                            if not possible <= bound:
                                raise ValueError('Direct delivery without an imageable request')
                            if key in prior_sets:
                                old_bound, old_possible = prior_sets[key]
                                if not old_bound <= bound or not old_possible <= possible:
                                    raise ValueError('A wider cone removed an isolated opportunity')
                            prior_sets[key] = (bound, possible)
                            if isl and (bound, possible) != (off_bound, off_possible):
                                raise ValueError('Enabling relay changed isolated direct opportunities')
                            if not isl:
                                off_bound, off_possible = bound, possible
                            for policy in POLICIES:
                                if policy == 'batch':
                                    result, plans = batch.evaluate(view, 20, 'batch_racs', 1.)
                                    if any(b['status'] != 0 for b in result['batch_diagnostics']):
                                        raise RuntimeError(f'Unexpected block solver status: {name, angle, profile, mode, isl}')
                                else:
                                    _, plans = m.evaluate(
                                        view, policy=policy, weights=m.REFERENCE_WEIGHTS if policy == 'racs' else None,
                                        plan_filter=batch.physics_feasible)
                                ids = {p.task_id for p in plans}
                                relays = {p.task_id for p in plans if p.relays}
                                if not ids <= bound or not ids-possible <= relays or (not isl and relays):
                                    raise ValueError('Delivered requests inconsistent with opportunity audit')
                                for plan in plans:
                                    check(plan)
                                outputs[policy, isl] = (ids, relays)
                                for task in view['tasks']:
                                    i = task['id']
                                    values = tuple(int(x) for x in
                                                   (i in bound, i in possible, i in ids,
                                                    i in relays, i in ids-possible))
                                    if angle == 45 and policy != 'fewest_relays':
                                        if baseline.pop((name, profile, mode, policy, isl, i)) != values:
                                            raise ValueError(f'{name}: 45 degree request outcome changed: {i}')
                                    audit.append(dict(case=name, full_fov_deg=angle, profile=profile, mode=mode,
                                                      policy=policy, isl=isl, request=i,
                                                      **dict(zip(('imageable', 'direct_possible', 'completed',
                                                                  'used_relay', 'needed_and_used'), values))))
                        for policy in POLICIES:
                            off, _ = outputs[policy, 0]
                            on, relayed = outputs[policy, 1]
                            gained, lost, needed = outcome_sets(off, on, possible)
                            summaries.append(dict(case=name, full_fov_deg=angle, profile=profile, mode=mode,
                                                  policy=policy, imageable=len(bound), direct_ceiling=len(possible),
                                                  direct_only=len(off), relay_enabled=len(on), net=len(on)-len(off),
                                                  relayed=len(relayed), needed=len(needed), gained=len(gained),
                                                  lost=len(lost), gained_ids=id_json(gained), lost_ids=id_json(lost),
                                                  needed_ids=id_json(needed)))
                cases[f'{name}_{angle}'] = dict(source=source.name, source_sha256=reference[name]['source_sha256'],
                                               windows_sha256=complete_hash, communication_sha256=actual,
                                               windows={k: len(v) for k,v in windows.items()},
                                               distinct_captures_verified=len(captures))
                print(f'{args.step_seconds}s grid: {name}, full cone {angle} degrees verified', flush=True)
    if baseline:
        raise ValueError('Not all archived 45 degree outcomes were checked')
    write_csv(args.out/'paired_schedules.csv', summaries)
    write_csv(args.out/'request_audit.csv', audit)
    manifest = dict(step_seconds=args.step_seconds, full_fov_deg=ANGLES, modes=MODES,
                    policies=POLICIES, profiles=PROFILES, payload_gb=.01, shared_setup_s=10,
                    scenarios=cases, paired_schedules=len(summaries), request_rows=len(audit),
                    scipy=scipy.__version__, numpy=np.__version__, python=platform.python_version(),
                    hashes={p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (
                        physics_path, args.reference/'manifest.json', args.reference/'request_audit.csv',
                        Path(__file__), Path(__file__).with_name('run_consistent_contacts.py'))})
    (args.out/'manifest.json').write_text(json.dumps(manifest, indent=2)+'\n')


if __name__ == '__main__':
    main()
