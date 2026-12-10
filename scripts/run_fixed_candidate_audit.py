"""Compare sequential RACS, earliest, block MILP and whole-pool MILP on frozen plans.

This extends check_restricted_plan_optimum.py's historical fixed-pool design.
The optimum is for delivered priority on this pool, not for completion count,
the dynamic ledger-aware scheduler, or the unrestricted scheduling problem.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
from dataclasses import asdict
import hashlib
import json
import math
from pathlib import Path
import platform
from statistics import mean
import time

import numpy as np
import scipy
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import coo_matrix

import matched_scheduler as m


ROOT = Path(__file__).resolve().parents[1]
INPUT_MANIFEST = ROOT / 'results/reviewer_revision/data_audit.json'
STRESSES = ('base', 'combined')
POLICIES = ('racs', 'earliest', 'block_milp', 'milp')
BLOCK_SIZE = 20
BUFFER_TOL = 1e-7  # matched_scheduler.buffer_valid


def verified_inputs(dataset_dir: Path, manifest: Path = INPUT_MANIFEST) -> list:
    """Require every pinned input; never silently run on a partial cohort."""
    verified, errors = [], []
    for row in json.loads(manifest.read_text()):
        path = dataset_dir / row['file']
        if not path.is_file():
            errors.append(f'{path.name}: missing')
        elif hashlib.sha256(path.read_bytes()).hexdigest() != row['sha256']:
            errors.append(f'{path.name}: SHA-256 mismatch')
        else:
            verified.append((path, row['sha256']))
    if errors or not verified:
        raise ValueError(f'DataPort input verification failed in {dataset_dir}: '
                         + (', '.join(errors) or 'empty input manifest'))
    return verified


def canonical_json(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(',', ':'),
                      ensure_ascii=True, allow_nan=False).encode('ascii')


def build_pool(instance: dict, tasks: list) -> tuple[m.Plan, ...]:
    return tuple(plan for task in tasks
                 for plan in m.candidate_plans(instance, task, m.Ledger()))


def by_task(pool: tuple[m.Plan, ...]) -> dict:
    indices = defaultdict(list)
    for index, plan in enumerate(pool):
        indices[plan.task_id].append(index)
    return indices


def sequential(instance: dict, tasks: list, pool: tuple[m.Plan, ...],
               policy: str) -> list[int]:
    indices = by_task(pool)
    ledger = m.Ledger()
    selected = []
    rng = np.random.default_rng(0)
    weights = m.REFERENCE_WEIGHTS if policy == 'racs' else None
    for task in tasks:
        feasible = [i for i in indices.get(task['id'], ())
                    if all(m.available(ledger, (key,), b, e)
                           for key, b, e in pool[i].reservations)
                    and m.buffer_valid(instance, ledger, pool[i].events)]
        if feasible:
            chosen = m.select([pool[i] for i in feasible], policy, rng, weights)
            selected.append(next(i for i in feasible if pool[i] is chosen))
            m.commit(chosen, ledger)
    return selected


def pool_constraints(instance: dict, pool: tuple[m.Plan, ...]) -> tuple:
    """Retain the historical task/clique/event model, including signed buffer terms."""
    row_ids, col_ids, values, lower, upper = [], [], [], [], []
    counts = dict(task=0, resource=0, buffer=0)

    def add(kind, terms, lo, hi):
        for index, coefficient in terms:
            row_ids.append(len(lower))
            col_ids.append(index)
            values.append(coefficient)
        lower.append(lo)
        upper.append(hi)
        counts[kind] += 1

    resources = defaultdict(lambda: defaultdict(Counter))
    buffers = defaultdict(lambda: defaultdict(Counter))
    for index, plan in enumerate(pool):
        for key, begin, end in plan.reservations:
            resources[key][begin][index] += 1
            resources[key][end][index] -= 1
        for sat, epoch, volume in plan.events:
            buffers[sat][epoch][index] += volume

    for indices in by_task(pool).values():
        add('task', ((i, 1.) for i in indices), -np.inf, 1.)
    seen = set()
    for epochs in resources.values():
        active = Counter()
        for epoch in sorted(epochs):
            active.update(epochs[epoch])
            for index in epochs[epoch]:
                if active[index] == 0:
                    del active[index]
            clique = tuple(sorted(active))
            if len(clique) > 1 and clique not in seen:
                seen.add(clique)
                add('resource', ((i, 1.) for i in clique), -np.inf, 1.)

    for sat, epochs in buffers.items():
        level = Counter()
        capacity = instance['storage'][sat]
        for epoch in sorted(epochs):
            level.update(epochs[epoch])
            # Skip only rows that cannot bind for any binary selection.
            if (math.fsum(v for v in level.values() if v > 0) > capacity + BUFFER_TOL
                    or math.fsum(v for v in level.values() if v < 0) < -BUFFER_TOL):
                add('buffer', ((i, v) for i, v in level.items() if v),
                    -BUFFER_TOL, capacity + BUFFER_TOL)

    matrix = coo_matrix((values, (row_ids, col_ids)),
                        shape=(len(lower), len(pool))).tocsc()
    return LinearConstraint(matrix, lower, upper), counts


def solve_model(objective: np.ndarray, constraints: LinearConstraint,
                time_limit: float) -> tuple[list[int] | None, dict]:
    if not len(objective):
        return [], dict(milp_status=None, milp_message='Empty pool; solved trivially',
                        milp_optimal=True, mip_gap=0., reward_upper_bound=0.,
                        solver_seconds=0.)

    tick = time.perf_counter()
    result = milp(-objective, integrality=np.ones(len(objective)), bounds=Bounds(0, 1),
                  constraints=constraints,
                  options={'time_limit': time_limit, 'mip_rel_gap': 0.0})
    seconds = time.perf_counter() - tick
    selected = None
    if result.x is not None:
        rounded = np.rint(result.x)
        if (not np.allclose(result.x, rounded, atol=1e-5, rtol=0)
                or not np.isin(rounded, (0, 1)).all()):
            raise RuntimeError('MILP returned a non-binary incumbent')
        selected = np.flatnonzero(rounded).tolist()
        reward = objective[selected].sum()
        if not math.isclose(reward, -result.fun, abs_tol=1e-5):
            raise RuntimeError('Decoded priority reward does not match the solver objective')

    def finite(name):
        value = getattr(result, name, None)
        return float(value) if value is not None and math.isfinite(value) else None

    gap, bound = finite('mip_gap'), finite('mip_dual_bound')
    return selected, dict(milp_status=int(result.status), milp_message=result.message,
                          milp_optimal=bool(result.status == 0 and selected is not None),
                          mip_gap=gap, reward_upper_bound=None if bound is None else -bound,
                          solver_seconds=seconds)


def solve_blocks(tasks: list, pool: tuple[m.Plan, ...], objective: np.ndarray,
                 constraints: LinearConstraint, time_limit: float,
                 block_size: int = BLOCK_SIZE) -> tuple[list[int], list]:
    indices = by_task(pool)
    selected, diagnostics = [], []
    fixed = np.zeros_like(constraints.ub)
    for start in range(0, len(tasks), block_size):
        block = tasks[start:start + block_size]
        columns = [i for task in block for i in indices.get(task['id'], ())]
        # Fix previous selections to 1 and all other out-of-block columns to 0.
        # Subtract the committed load from both bounds of the same global rows.
        local = LinearConstraint(constraints.A[:, columns],
                                 constraints.lb - fixed, constraints.ub - fixed)
        incumbent, info = solve_model(objective[columns], local, time_limit)
        chosen = [] if incumbent is None else [columns[i] for i in incumbent]
        if chosen:
            fixed += np.asarray(constraints.A[:, chosen].sum(axis=1)).ravel()
        selected.extend(chosen)
        diagnostics.append(dict(info, start=start, requests=len(block), candidates=len(columns),
                                selected_indices=chosen, fallback_empty=incumbent is None,
                                reward=int(objective[chosen].sum())))
    return selected, diagnostics


def audit_case(instance: dict, time_limit: float) -> tuple[bytes, list, dict, list]:
    if not __debug__:
        raise RuntimeError('Audit requires assertions for independent schedule validation')
    tasks = m.ordered_tasks(instance)
    priorities = {t['id']: t['priority'] for t in tasks}
    tick = time.perf_counter()
    pool = build_pool(instance, tasks)
    generation_seconds = time.perf_counter() - tick
    pool_bytes = canonical_json([asdict(p) for p in pool])
    digest = hashlib.sha256(pool_bytes).hexdigest()
    tick = time.perf_counter()
    constraints, counts = pool_constraints(instance, pool)
    objective = np.array([priorities[p.task_id] for p in pool], dtype=float)
    model_seconds = time.perf_counter() - tick
    common = dict(instance=instance['name'], stress=instance['stress'],
                  satellites=instance['satellites'], tasks=len(tasks),
                  tasks_with_candidates=len(by_task(pool)), pool_size=len(pool),
                  pool_sha256=digest, total_priority=sum(priorities.values()),
                  pool_generation_seconds=generation_seconds,
                  shared_milp_model_seconds=model_seconds,
                  deadline_floor_clips=instance['deadline_floor_clips'],
                  **{f'{kind}_rows': count for kind, count in counts.items()})
    rows, selections = [], {}
    for policy in POLICIES:
        tick = time.perf_counter()
        if policy == 'milp':
            selected, solver = solve_model(objective, constraints, time_limit)
        elif policy == 'block_milp':
            selected, blocks = solve_blocks(tasks, pool, objective, constraints, time_limit)
            solver = dict(blocks=len(blocks), blocks_with_candidates=sum(b['candidates'] > 0 for b in blocks),
                          blocks_optimal=sum(b['milp_optimal'] for b in blocks),
                          blocks_without_incumbent=sum(b['fallback_empty'] for b in blocks),
                          solver_seconds=sum(b['solver_seconds'] for b in blocks))
        else:
            selected = sequential(instance, tasks, pool, policy)
            solver = {}
        elapsed = time.perf_counter() - tick
        completed = reward = completion = None
        if selected is not None:
            plans = [pool[i] for i in selected]
            m.validate_schedule(instance, plans)
            completed = len(plans)
            reward = sum(priorities[p.task_id] for p in plans)
            completion = completed / len(tasks) if tasks else 0.
        rows.append(dict(common, policy=policy, completed=completed, reward=reward,
                         completion=completion, validated=selected is not None,
                         selection_seconds=elapsed, **solver))
        selections[policy] = selected

    if rows[-1]['milp_optimal'] and rows[-1]['reward'] < max(r['reward'] for r in rows[:-1]):
        raise RuntimeError('MILP optimum is below a feasible comparison reward')
    if hashlib.sha256(canonical_json([asdict(p) for p in pool])).hexdigest() != digest:
        raise RuntimeError('A comparison method mutated the frozen pool')
    return pool_bytes, rows, selections, blocks


def write_csv(path: Path, rows: list) -> None:
    with path.open('w', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=list(dict.fromkeys(k for r in rows for k in r)))
        writer.writeheader()
        writer.writerows(rows)


def summarize(rows: list) -> list:
    result = []
    for stress in STRESSES:
        for policy in POLICIES:
            group = [r for r in rows if r['stress'] == stress and r['policy'] == policy]
            observed = [r for r in group if r['validated']]
            result.append(dict(stress=stress, policy=policy, cases=len(group),
                               validated=len(observed), total_tasks=sum(r['tasks'] for r in observed),
                               completed=sum(r['completed'] for r in observed),
                               reward=sum(r['reward'] for r in observed),
                               mean_completion=mean(r['completion'] for r in observed) if observed else None,
                               proven_optimal=sum(r.get('milp_optimal', False) for r in group)
                               if policy == 'milp' else None,
                               blocks=sum(r['blocks'] for r in group) if policy == 'block_milp' else None,
                               blocks_optimal=sum(r['blocks_optimal'] for r in group)
                               if policy == 'block_milp' else None))
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dataset-dir', required=True, type=Path,
                        help='Directory containing the nine original DataPort JSON files')
    parser.add_argument('--output-dir', type=Path, default=Path('/tmp/racs-fixed-pool-audit'),
                        help='New output directory under /tmp')
    parser.add_argument('--time-limit', type=float, default=20.,
                        help='MILP time limit per whole-pool or block solve (seconds)')
    args = parser.parse_args()
    if not math.isfinite(args.time_limit) or args.time_limit <= 0:
        parser.error('--time-limit must be positive and finite')
    out = args.output_dir.resolve()
    if Path('/tmp').resolve() not in out.parents:
        parser.error('--output-dir must be under /tmp')
    try:
        inputs = verified_inputs(args.dataset_dir.resolve())
        out.mkdir(parents=True)
    except (ValueError, FileExistsError) as exc:
        parser.error(str(exc))

    rows = []
    with (out / 'selections.jsonl').open('w') as handle:
        for stress in STRESSES:
            pool_dir = out / 'pools' / stress
            pool_dir.mkdir(parents=True)
            for path, input_hash in inputs:
                instance = m.load_instance(path, stress)
                pool_bytes, case_rows, selections, blocks = audit_case(instance, args.time_limit)
                pool_file = pool_dir / path.name
                pool_file.write_bytes(pool_bytes)
                record = dict(instance=instance['name'], stress=stress, input_sha256=input_hash,
                              pool=pool_file.relative_to(out).as_posix(),
                              pool_sha256=case_rows[0]['pool_sha256'], selected_indices=selections,
                              block_diagnostics=blocks)
                handle.write(json.dumps(record, sort_keys=True) + '\n')
                for row in case_rows:
                    row['input_sha256'] = input_hash
                rows.extend(case_rows)
                print(stress, instance['name'], f"pool={case_rows[0]['pool_size']}",
                      {r['policy']: (r['completed'], r['reward']) for r in case_rows}, flush=True)

    write_csv(out / 'cases.csv', rows)
    write_csv(out / 'summary.csv', summarize(rows))
    manifest = dict(
        python=platform.python_version(), numpy=np.__version__, scipy=scipy.__version__,
        source_sha256={p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                       for p in (Path(__file__), Path(m.__file__), ROOT / 'scripts/parameter_registry.py')},
        inputs=[dict(path=str(p), sha256=digest) for p, digest in inputs],
        stresses={s: asdict(m.STRESS_PROFILES[s]) for s in STRESSES},
        deadline_floor_seconds=m.LEGACY_DEADLINE_FLOOR_SECONDS,
        margin_config=asdict(m.LEGACY_MARGIN_CONFIG), reference_weights=m.REFERENCE_WEIGHTS,
        request_order='lifetime', seed=0, block_size=BLOCK_SIZE, milp_time_limit_seconds=args.time_limit,
        milp_requested_relative_gap=0., buffer_tolerance_gb=BUFFER_TOL,
        pool_encoding='SHA-256 of each saved JSON array; selections are zero-based indices',
        limits=[
            'Up to six empty-ledger greedy variants per task, deduplicated by route. No regeneration.',
            'Legacy integer-second DataPort model; whole-window downlinks and one-hop relay fallback.',
            'At most one plan per task; half-open resource reservations and event-epoch storage bounds.',
            'MILP maximizes summed delivered priority; completion is descriptive with no tie objective.',
            'Whole-pool MILP sees all requests; sequential methods commit in lifetime order.',
            'Disjoint blocks of 20 lifetime-ordered requests commit irreversibly, with no lookahead.',
            'A block without an incumbent commits nothing; its solver status is recorded.',
            'Block bounds and gaps apply only to that block conditional on earlier commitments.',
            'Restricted comparison only, not a bound on dynamic RACS or the unrestricted problem.',
            'Case stress variants share source workloads; this is a descriptive replay, not independent replication.',
        ],
    )
    (out / 'manifest.json').write_text(json.dumps(manifest, indent=2, allow_nan=False) + '\n')
    print(f'Results: {out}', flush=True)


if __name__ == '__main__':
    main()
