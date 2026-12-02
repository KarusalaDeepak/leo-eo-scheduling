"""Rebuild all contact types, validate captures, and pair ISL-off/on schedules."""
import argparse
import csv
from datetime import datetime, timedelta
import hashlib
import json
import math
from pathlib import Path
import tempfile

import numpy as np
from build_geometry_replication import generate, positions, intervals, RADIUS, STEP, SITES, iso
from run_full_track_regime_sweep import transformed, m, batch
from run_delivery_sweep import imageable

ROOT = Path(__file__).resolve().parents[1]


def normal_at(start, seconds, target):
    days = (start.timestamp()+seconds)/86400 + 2440587.5 - 2451545.
    lat, lon = np.deg2rad([target['latitude'], target['longitude']])
    phase = np.deg2rad((280.46061837+360.98564736629*days) % 360) + lon
    return np.column_stack((np.cos(lat)*np.cos(phase), np.cos(lat)*np.sin(phase),
                            np.full(len(seconds), np.sin(lat))))


def visible(xyz, normal, altitude, half_angle, min_elev):
    # Target-to-satellite ray. Its angle to outward radial at the satellite
    # equals the angle from spacecraft nadir to the target.
    ray = xyz - (RADIUS+altitude)*normal
    length = np.linalg.norm(ray, axis=1)
    elev_sin = (ray*normal).sum(axis=1)/length
    off_cos = (ray*xyz).sum(axis=1)/(length*np.linalg.norm(xyz, axis=1))
    return (elev_sin >= np.sin(np.deg2rad(min_elev))) & (off_cos >= np.cos(np.deg2rad(half_angle)))


def rebuild(source, tmp, step=STEP, full_fov_deg=None):
    """Rebuild contacts; an optional full cone width overrides the sensor field."""
    if full_fov_deg is not None and not 0 < full_fov_deg < 180:
        raise ValueError('Full field of view must be in (0, 180) degrees')
    path = tmp/'geometry.json'
    generate(source, path, step=step)
    scenario = json.loads(path.read_bytes())
    raw = json.loads(source.read_bytes())
    start = datetime.fromisoformat(scenario['config']['start_utc'].replace('Z','+00:00'))
    grid = np.arange(0, int(raw['metadata']['duration'])+1, step)
    satellites = {s['id']:s for s in raw['satellites']}
    targets = {t['id']+'_atom':t for t in raw['missions'][:100]}
    pos = {sat:positions(s['orbital_params'], start, grid) for sat,s in satellites.items()}
    obs = []
    def geometry(atom, sat):
        t = targets[atom]
        sensor = satellites[sat]['observation_capability']['sensors'][0]
        width = sensor['field_of_view_deg'] if full_fov_deg is None else full_fov_deg
        return (t['target_location'], width/2,
                max(0, sensor.get('min_elevation_angle_deg') or 0,
                    t['observation_requirement'].get('min_elevation_angle_deg') or 0))
    for atom,t in targets.items():
        norm = normal_at(start, grid, t['target_location'])
        for sat, xyz in pos.items():
            loc, half, elev = geometry(atom, sat)
            mask = visible(xyz, norm, loc.get('altitude_km') or 0, half, elev)
            for b,e in intervals(mask, grid):
                obs.append(dict(atomic_task_id=atom,sat_id=sat,start=iso(start+timedelta(seconds=b)),
                                end=iso(start+timedelta(seconds=e))))
    scenario['windows']['obs'] = obs
    scenario['config']['imaging_model'] = 'Earth-visible target; first sensor FOV as full nadir-centered cone'
    scenario['config']['contact_model_version'] = 'common-geometry-v2'
    if full_fov_deg is not None:
        scenario['config']['full_fov_override_deg'] = full_fov_deg
        scenario['config']['imaging_model'] = 'Earth-visible target; common full nadir-centered cone'
    # Validate executed intervals at every integer second including endpoints,
    # rather than merely checking that they appear in a ten-second contact table.
    checked = set()
    checked_links = set()
    def check(plan):
        for atom,sat,b,e,_ in plan.observations:
            key = atom,sat,b,e
            if key in checked:
                continue
            seconds = np.arange(b,e+1)
            xyz = positions(satellites[sat]['orbital_params'],start,seconds)
            loc,half,elev = geometry(atom,sat)
            assert visible(xyz,normal_at(start,seconds,loc),loc.get('altitude_km') or 0,half,elev).all(), key
            checked.add(key)
        for sat,gs,b,e,_,_ in plan.deliveries:
            key=('down',sat,gs,b,e)
            if key not in checked_links:
                seconds=np.arange(b,e+1)
                xyz=positions(satellites[sat]['orbital_params'],start,seconds)
                lat,lon=SITES[int(gs.removeprefix('gs'))-1]
                norm=normal_at(start,seconds,dict(latitude=lat,longitude=lon))
                ray=xyz-RADIUS*norm
                assert ((ray*norm).sum(axis=1)/np.linalg.norm(ray,axis=1) >= np.sin(np.deg2rad(10))).all(), key
                checked_links.add(key)
        for sat,other,b,e,_,_ in plan.relays:
            key=('relay',sat,other,b,e)
            if key not in checked_links:
                seconds=np.arange(b,e+1)
                a,z=[positions(satellites[s]['orbital_params'],start,seconds) for s in (sat,other)]
                v=z-a
                u=np.clip(-(a*v).sum(axis=1)/(v*v).sum(axis=1),0,1)
                assert (np.linalg.norm(a+u[:,None]*v,axis=1)>RADIUS).all(), key
                checked_links.add(key)
    return scenario, check, checked


def direct_possible(instance, shared):
    # Exact uncongested opportunity test for the reference payload only:
    # one second at the usable rate suffices. No positive transfer can fit
    # where setup plus one integer transmission second cannot fit.
    ids = set()
    for t in instance['tasks']:
        atom, = t['atoms']
        assert atom['volume']==.01
        for sat, b,e in instance['obs'].get(atom['id'],[]):
            ready = max(b,t['arrival']) + atom['duration']
            if ready > min(e,t['deadline']):
                continue
            for _,begin,end,rate in instance['downlinks'].get(sat,[]):
                assert math.ceil(8*.01/(rate*m.link_factor(instance,'s2g'))) == 1
                if ((max(begin,ready)+11 <= min(end,t['deadline'])) if shared else
                    (ready<=begin and end<=t['deadline'] and end-begin>=1)):
                    ids.add(t['id'])
                    break
    return ids


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('three',type=Path)
    p.add_argument('twenty',type=Path)
    p.add_argument('--step-seconds', type=int, choices=(1,10), default=STEP)
    p.add_argument('--out', type=Path)
    p.add_argument('--contacts', type=Path, help='Optional private directory for the regenerated scenario inputs')
    args=p.parse_args()
    if args.out is None:
        args.out = ROOT/'results/consistent_contacts'
        if args.step_seconds == 1:
            args.out = args.out/'one_second_grid'
    args.out.mkdir(parents=True,exist_ok=True)
    physics=json.loads((ROOT/'parameters/full_track_physics.json').read_bytes())
    rows=[]
    detail=[]
    routes=[]
    manifest={}
    for name,source in [('three',args.three),('twenty',args.twenty)]:
        with tempfile.TemporaryDirectory() as d:
            tmp=Path(d)
            data,check,checked=rebuild(source,tmp,args.step_seconds)
            if args.contacts:
                folder=args.contacts/name
                folder.mkdir(parents=True,exist_ok=True)
                (folder/'geometry.json').write_text(json.dumps(data))
            windows=data['windows']
            meta=manifest[name]=dict(step_seconds=args.step_seconds,source=source.name,source_sha256=data['config']['input_sha256'],
                window_sha256=hashlib.sha256(json.dumps(windows,sort_keys=True).encode()).hexdigest(),
                windows={k:len(v) for k,v in windows.items()})
            for profile in (0.,.1):
                for mode in ('whole','shared'):
                    for isl in (False,True):
                        path=tmp/'view.json'
                        path.write_text(json.dumps(transformed(data,1,isl,profile,physics)))
                        inst=m.load_instance(path)
                        for t in inst['tasks']:
                            t['atoms'][0]['volume']=.01
                        if mode=='shared':
                            inst['downlink_guard_seconds']=10
                        possible=direct_possible(inst,mode=='shared')
                        bound=imageable(inst)
                        for policy in ('racs','earliest','batch'):
                            if policy=='batch':
                                _,plans=batch.evaluate(inst,20,'batch_racs',1.)
                            else:
                                _,plans=m.evaluate(inst,policy=policy,weights=m.REFERENCE_WEIGHTS if policy=='racs' else None,
                                                    plan_filter=batch.physics_feasible)
                            ids={p.task_id for p in plans}
                            relays={p.task_id for p in plans if p.relays}
                            assert ids<=bound and ids-possible<=relays and (isl or not relays)
                            for plan in plans:
                                check(plan)
                            common=dict(case=name,profile=profile,mode=mode,policy=policy,isl=int(isl))
                            deadlines={t['id']:t['deadline'] for t in inst['tasks']}
                            for plan in plans:
                                if plan.relays:
                                    routes.append(dict(**common,request=plan.task_id,
                                        no_direct_opportunity=plan.task_id not in possible,
                                        deadline_s=deadlines[plan.task_id],captures=plan.observations,
                                        relay_transfers=plan.relays,ground_transfers=plan.deliveries))
                            rows.append(dict(**common,imageable=len(bound),direct_ceiling=len(possible),
                                             completed=len(ids),relayed=len(relays),necessary=len(ids-possible),
                                             priority=sum(t['priority'] for t in inst['tasks'] if t['id'] in ids)))
                            for t in inst['tasks']:
                                i=t['id']
                                detail.append(dict(**common,request=i,imageable=int(i in bound),
                                                direct_possible=int(i in possible),completed=int(i in ids),
                                                used_relay=int(i in relays),needed_and_used=int(i in ids-possible)))
            meta['distinct_captures_verified']=len(checked)
            print(name,meta,flush=True)
    for filename, records in [('summary.csv',rows),('request_audit.csv',detail)]:
        with (args.out/filename).open('w',newline='') as f:
            w=csv.DictWriter(f,fieldnames=records[0].keys());w.writeheader();w.writerows(records)
    (args.out/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
    with (args.out/'executed_relays.jsonl').open('w') as f:
        for route in routes:
            f.write(json.dumps(route)+'\n')


if __name__=='__main__':
    main()
