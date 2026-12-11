# Four-factor scheduling decomposition

`scripts/run_factorial_decomposition.py` implements a matched factorial audit
of candidate generation, plan selection, commitment, and reservation. It is an
**exploratory synthetic experiment**, not a new operational scheduling result.
Each of 30 separately seeded workloads is one statistical unit. A workload
contains 24 of the 40 requests made by the existing toy generator, 4-8
satellites, two ground stations, and generated contact windows. These are not
independent EOS-Bench geometries or measured orbital traces.

## Factor definitions

| Factor | Levels | What changes |
| --- | --- | --- |
| Generator | `six_templates`, `expanded`, `satellite_enumeration` | The second adds a delayed slot and forced-relay variants; the third also forces each capture satellite through the direct builder. None is globally exhaustive or an external scheduler. |
| Selector | `earliest`, `fewest_relays`, `racs` | Sequential mode uses these rules directly. MILP modes maximize priority, then completions; the selector only breaks remaining ties. |
| Commitment | `sequential`, `block`, `full_pool` | One-by-one booking, 20-request block MILP, or full 24-request frozen-pool MILP. The latter is optimal only over its generated pool when the solver reports optimal. |
| Reservation | `none`, `fixed`, `quantile` | No padding, an **untuned** fixed allowance, or the existing 95th-percentile allowance computed from the declared high-stress range. These levels are not equally informed; do not use their difference as evidence that quantile padding beats a tuned, equally informed fixed baseline. |

Within each generator/reservation cell, the candidate pool is frozen before
any selector runs. Pool fingerprints are stored on every row and checked
unchanged after each schedule. This isolates selector and commitment effects
*conditional on that pool*. The output `expected_priority` is expected
on-time delivered priority under 64 common synthetic uncertainty draws; it
is not the priority merely admitted by the planner. The same draws are used
for every method on a workload. Every selected schedule is independently
validated against resource and storage constraints before uncertainty is
applied.

The prespecified main-effects model is

`expected_priority ~ generator + selector + commitment + reservation + (1 | workload)`.

`mixed_effects.csv` records its coefficients. The primary uncertainty summary
is `paired_effects.csv`: for each workload, average over the other factor
levels, subtract the reference level, then bootstrap the 30 workload-level
differences. Interactions are not estimated by the main-effects model, and
neither analysis warrants generalization to untested orbital datasets.

## Reproduce

Run from the repository root after installing `requirements.txt`:

```sh
python scripts/run_factorial_decomposition.py \
  --output replay/factorial --instances 30 --start-index 1000 \
  --requests 24 --draws 64 --block-size 20 --time-limit 1
python -m pytest -q tests/test_factorial_decomposition.py
```

The script refuses to overwrite an existing output directory. The 30 new
indices start at 1000; earlier synthetic development runs used indices near
zero. Inspect `protocol.json`, `factorial_runs.csv`, `paired_effects.csv`, and
`mixed_effects.csv` together. Report all factor levels, including ties and
losses. A solver timeout or no incumbent is an error rather than a zero-score
result. A separate confirmatory benchmark with independently generated orbital
contacts is still needed before revising the manuscript's claims.
