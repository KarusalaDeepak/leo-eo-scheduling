"""Derive delivery passes independently of EOS-Bench's supplied imaging windows.

Protocol: first numbered three-satellite, 100-city, seven-day case. Synthetic
receivers are listed in nested inclusion order (latitude, east longitude).
No receiver is assigned to a satellite: all pairs are evaluated.
"""
import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from adapt_eos_bench_scenario import convert, iso

RADIUS = 6371.0  # spherical Earth, km
STEP = 10
SITES = [(13, 77), (64, -147), (-23, -46), (-31, 116),
         (69, 19), (-34, 20), (35, 140), (20, -156)]


def positions(elements, start, seconds):
    """Two-body elliptical propagation in an equatorial inertial frame, km."""
    epoch = datetime.strptime(elements['epoch'], '%d %b %Y %H:%M:%S.%f').replace(tzinfo=timezone.utc)
    a, e = elements['semi_major_axis_km'], elements['eccentricity']
    inc, node, arg, m0 = np.deg2rad([elements[k] for k in (
        'inclination_deg', 'right_ascension_of_ascending_node_deg',
        'argument_of_perigee_deg', 'mean_anomaly_deg')])
    m = (m0 + np.sqrt(398600.4418/a**3)*((start-epoch).total_seconds()+seconds)) % (2*np.pi)
    E = m.copy()
    for _ in range(10):
        E -= (E-e*np.sin(E)-m)/(1-e*np.cos(E))
    if np.max(abs(E-e*np.sin(E)-m)) > 1e-9:
        raise ValueError('Kepler solve did not converge')
    x, y = a*(np.cos(E)-e), a*np.sqrt(1-e**2)*np.sin(E)
    u = np.cos(arg)*x-np.sin(arg)*y
    v = np.sin(arg)*x+np.cos(arg)*y
    return np.column_stack([np.cos(node)*u-np.sin(node)*np.cos(inc)*v,
                            np.sin(node)*u+np.cos(node)*np.cos(inc)*v, np.sin(inc)*v])


def intervals(mask, seconds):
    # Conservative endpoints: retain first through last visible sample, not
    # the unsampled interval that follows the last visible instant.
    edges = np.diff(np.r_[False, mask, False].astype(int))
    for i, j in zip(np.flatnonzero(edges == 1), np.flatnonzero(edges == -1)-1):
        if i < j:
            yield int(seconds[i]), int(seconds[j])


def generate(source, output, step=STEP):
    raw = json.loads(source.read_bytes())
    with TemporaryDirectory() as temp:
        adapted = Path(temp)/'mapped.json'
        convert(source, adapted, task_limit=100)
        scenario = json.loads(adapted.read_text())
    start = datetime.fromisoformat(scenario['config']['start_utc'].replace('Z','+00:00'))
    seconds = np.arange(0, int(raw['metadata']['duration'])+1, step)
    pos = {s['id']:positions(s['orbital_params'],start,seconds) for s in raw['satellites']}
    if (len(pos),int(seconds[-1])) not in {(3,604800),(20,43200)} or len(scenario['tasks']) != 100:
        raise ValueError('Expected a three-satellite week or a twenty-satellite half-day')
    # Mean sidereal rotation, UTC approximating UT1; no J2 or polar motion.
    days = (start.timestamp()+seconds)/86400 + 2440587.5-2451545.0
    theta = np.deg2rad((280.46061837+360.98564736629*days) % 360)
    def times(b,e):
        return dict(start=iso(start+timedelta(seconds=b)), end=iso(start+timedelta(seconds=e)))
    down, cross = [], []
    for idx, (lat, lon) in enumerate(np.deg2rad(SITES), 1):
        normal = np.column_stack([np.cos(lat)*np.cos(theta+lon), np.cos(lat)*np.sin(theta+lon),
                                  np.full_like(theta,np.sin(lat))])
        for sat, xyz in pos.items():
            ray = xyz-RADIUS*normal
            sine = (ray*normal).sum(axis=1)/np.linalg.norm(ray,axis=1)
            for b,e in intervals(sine >= np.sin(np.deg2rad(10)), seconds):
                down.append(dict(sat_id=sat, gs_id=f'gs{idx}', bandwidth_gbps=0.5, **times(b,e)))
    for a,b in zip(pos,list(pos)[1:]):
        delta = pos[b]-pos[a]
        t = np.clip(-(pos[a]*delta).sum(axis=1)/(delta**2).sum(axis=1),0,1)
        clear = np.linalg.norm(pos[a]+t[:,None]*delta, axis=1)>RADIUS
        for i,j in intervals(clear,seconds):
            cross.append(dict(s1=a,s2=b,capacity_gbps=1.0,**times(i,j)))
    scenario['windows'].update(s2g=down,isl=cross)
    scenario['instance_name'] += '-geometric-contacts'
    scenario['config'].update(delivery_overlay='two-body geometry; hypothetical receivers',
                              sites_lat_lon_deg=SITES, step_seconds=step,
                              input_sha256=hashlib.sha256(source.read_bytes()).hexdigest())
    output.parent.mkdir(parents=True,exist_ok=True)
    output.write_text(json.dumps(scenario))
    print(f'{len(down)} ground passes; {len(cross)} adjacent-pair relay passes; {len(pos)} satellites')


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source',type=Path)
    parser.add_argument('output',type=Path)
    args=parser.parse_args()
    generate(args.source,args.output)
