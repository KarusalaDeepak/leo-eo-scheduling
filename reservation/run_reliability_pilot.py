"""Pilot reliability screening on fixed nominal capture and transmission schedules."""
import argparse
import csv
from dataclasses import asdict, dataclass
from functools import lru_cache
import hashlib
import json
import math
from pathlib import Path
import platform
import sys
import tempfile
from time import perf_counter

import numpy as np
import scipy
from scipy.stats import binomtest

ROOT = Path(__file__).resolve().parents[1]
CODE = ROOT
sys.path.insert(0, str(CODE / 'scripts'))
from run_full_track_regime_sweep import batch, m, transformed

POLICIES = ('earliest', 'margin', 'fewest_relays', 'racs', 'reliability', 'reliability_tail')


@dataclass(frozen=True)
class Stress:
    rate_loss: float
    end_loss: float
    extra_setup_s: float


STRESSES = {'nominal': Stress(0., 0., 0.), 'moderate': Stress(.10, .05, 2.)}


class Trials:
    """Keyed independent replications with common draws for matched policies."""

    def __init__(self, seed, size, stress, model):
        self.seed, self.size, self.stress, self.model = seed, size, stress, model
        self.cache = {}

    def draw(self, key):
        if key not in self.cache:
            digest = hashlib.blake2b(repr((self.seed, key)).encode(), digest_size=16).digest()
            self.cache[key] = np.random.default_rng(int.from_bytes(digest, 'little')).random(self.size)
        return self.cache[key]

    def severity(self, contact, endpoint, quantity):
        local = self.draw((quantity, contact))
        if self.model == 'shared-endpoint':
            # A mixture preserves uniform marginals while introducing
            # dependence between contacts sharing the same endpoint.
            share = self.draw((quantity, contact, 'use-endpoint')) < .5
            return np.where(share, self.draw((quantity, endpoint)), local)
        return local


def plan_losses(instance, plan, trials):
    """Return total transmission service shortfall, in seconds, for each draw.

    All operations must fit their existing slots. We do not shift a booking,
    retry a transfer or credit partial images. A failed relay invalidates the
    end-to-end plan even if its final downlink has enough capacity.
    """
    loss = np.zeros(trials.size)
    for link, legs, windows in (('isl', plan.relays, instance['isl']),
                                ('s2g', plan.deliveries, instance['downlinks'])):
        for src, dst, begin, end, rate, gb in legs:
            # If the contact data contains overlapping equivalent windows, use
            # the containing window ending latest, with a stable tie-break.
            wb, we = max(((b, e) for d, b, e, r in windows[src]
                          if d == dst and b <= begin and end <= e and r == rate),
                         key=lambda be: (be[1], -be[0]))
            key = link, src, dst, wb, we
            endpoint = (link, dst) if link == 's2g' else (link, src)
            stress = trials.stress
            eff = rate * m.link_factor(instance, link) * (
                1 - stress.rate_loss * trials.severity(key, endpoint, 'rate'))
            usable_end = we - (we - wb) * stress.end_loss * trials.severity(key, endpoint, 'end')
            setup = (instance.get('downlink_guard_seconds', 0) +
                     stress.extra_setup_s * trials.severity(key, endpoint, 'setup')) if link == 's2g' else 0.
            available = np.maximum(0., np.minimum(end, usable_end) - begin)
            loss += np.maximum(0., setup + 8 * gb / eff - available)
    return loss


def success(loss):
    return loss <= 1e-7


@lru_cache(maxsize=None)
def lower_bound(k, n):
    return binomtest(k, n, alternative='greater').proportion_ci(
        confidence_level=.95, method='exact').low


def tail_mean(loss, beta=.95):
    # The fractional boundary observation is included when the tail is not
    # exactly a whole number of simulation draws.
    tail = (1 - beta) * len(loss)
    full = int(tail)
    ordered = np.sort(loss)[::-1]
    return float((ordered[:full].sum() + (tail - full) * ordered[full]) / tail)


def run(instance, policy, stress, model, seed, sizes, target):
    selected = []
    counts = {'nominal_infeasible': 0, 'screen_rejected': 0, 'cert_rejected': 0}
    ledger = m.Ledger()
    tick = perf_counter()
    for i, task in enumerate(m.ordered_tasks(instance)):
        plans = [p for p in m.candidate_plans(instance, task, ledger)
                 if batch.physics_feasible(instance, p)]
        if not plans:
            counts['nominal_infeasible'] += 1
            continue
        if policy in ('reliability', 'reliability_tail'):
            selection = Trials((seed, 'selection', i), sizes[0], stress, model)
            ranked = []
            for p in plans:
                losses = plan_losses(instance, p, selection)
                p_hat = success(losses).mean()
                if p_hat >= target:
                    preference = -tail_mean(losses) if policy == 'reliability_tail' else 0.
                    ranked.append(((preference, p_hat, -len(p.relays), -p.completion, p.variant), p))
            if not ranked:
                counts['screen_rejected'] += 1
                continue
            _, chosen = max(ranked, key=lambda pair: pair[0])
            # Certify only this provisional plan on fresh draws. No fallback
            # plan is tried if the test fails, and these draws do not rank plans.
            check = Trials((seed, 'certification', i), sizes[1], stress, model)
            k = int(success(plan_losses(instance, chosen, check)).sum())
            if lower_bound(k, sizes[1]) < target:
                counts['cert_rejected'] += 1
                continue
        else:
            chosen = m.select(plans, policy, None, weights=m.REFERENCE_WEIGHTS)
        m.commit(chosen, ledger)
        selected.append(chosen)
    m.validate_schedule(instance, selected)
    runtime = (perf_counter() - tick) * 1000
    # One shared operating state per trial across the complete frozen schedule;
    # held-out outcomes are never read during planning or certification.
    holdout = Trials((seed, 'final'), sizes[2], stress, model)
    priorities = {t['id']: t['priority'] for t in instance['tasks']}
    delivered = np.zeros(sizes[2])
    points = np.zeros(sizes[2])
    on_time_urgent = np.zeros(sizes[2])
    accepted = len(selected)
    for p in selected:
        valid = success(plan_losses(instance, p, holdout))
        delivered += valid
        points += valid * priorities[p.task_id]
        if priorities[p.task_id] >= 10:
            on_time_urgent += valid
    offered = len(priorities)
    urgent = sum(v >= 10 for v in priorities.values())
    assert offered == accepted + sum(counts.values())
    return dict(policy=policy, offered=offered, accepted=accepted, accepted_share=accepted/offered,
                certified=(accepted if policy.startswith('reliability') else 0),
                heldout_on_time_given_accepted=(float(delivered.mean()/accepted) if accepted else None),
                heldout_on_time_of_offered=float(delivered.mean()/offered),
                heldout_priority_points=float(points.mean()),
                heldout_urgent_on_time_of_offered=(float(on_time_urgent.mean()/urgent) if urgent else None),
                relayed_requests=sum(bool(p.relays) for p in selected),
                planning_ms=runtime, **counts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--seed', type=int, default=20261201)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    physics = json.loads((CODE/'parameters/full_track_physics.json').read_text())
    sizes, target = (100, 250, 500), .95
    parameters = dict(seed=args.seed, selection_trials=sizes[0], certification_trials=sizes[1],
                      evaluation_trials=sizes[2], target=target, per_attempt_confidence=.95,
                      tail_beta=.95, rate_distribution='uniform losses, see README',
                      python=platform.python_version(), numpy=np.__version__, scipy=scipy.__version__,
                      stations=1, relays=True, modified_fraction=.1, payload_gb=[.01, 3.],
                      modes=['shared', 'whole'], shared_setup_s=10, physics=physics,
                      stresses={key: asdict(value) for key, value in STRESSES.items()}, input_sha256={})
    rows = []
    with tempfile.TemporaryDirectory() as tmp:
        view = Path(tmp)/'view.json'
        for case in ('three', 'twenty'):
            source = CODE/f'data/consistent_contacts/{case}/geometry.json'
            raw = source.read_bytes()
            parameters['input_sha256'][case] = hashlib.sha256(raw).hexdigest()
            view.write_text(json.dumps(transformed(json.loads(raw), 1, True, .1, physics)))
            for payload in (.01, 3.):
                for mode in ('whole', 'shared'):
                    instance = m.load_instance(view)
                    if mode == 'shared':
                        instance['downlink_guard_seconds'] = 10
                    for task in instance['tasks']:
                        task['atoms'][0]['volume'] = payload
                    for stress_name, model in (('nominal', 'independent'),
                                               ('moderate', 'independent'),
                                               ('moderate', 'shared-endpoint')):
                        for policy in POLICIES:
                            row = run(instance, policy, STRESSES[stress_name], model, args.seed, sizes, target)
                            rows.append(dict(case=case, payload_gb=payload, mode=mode,
                                             stress=stress_name, model=model, **row))
                        print(case, payload, mode, stress_name, model, flush=True)
    with (args.out/'pilot_results.csv').open('w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    (args.out/'pilot_manifest.json').write_text(json.dumps(parameters, indent=2)+'\n')


if __name__ == '__main__':
    main()
