# Earth-observation scheduling diagnostics

Research code for decomposing delivery flexibility, plan ranking, and reservation margins in low-Earth-orbit Earth-observation scheduling. A request counts as complete only if all of its image data reach a ground station by its deadline.

**RACS** builds feasible plans that can deliver data directly, split delivery across ground contacts, or use a one-hop satellite relay. It ranks the plans with a fixed score in the relay experiments. **RACS-U** changes how much contact time and capacity a plan reserves when setup time, link rate, or contact end time is uncertain. The main RACS-U comparison holds the plan selector fixed so it measures the effect of the reserve, not of a different ranking rule.

The package also provides a quantitative, isolated direct-route opportunity
count used in the manuscript's delivery-flexibility analysis. See
docs/direct_route_flexibility.md for its definition, limits, archived results,
and reproduction commands. It is not a count of jointly schedulable plans.

The [relay-necessity audit](docs/relay_necessity_audit.md) separately labels
requests that cannot reach ground directly and checks whether a scheduler
used a relay when a generated direct candidate was available. Its isolated
route labels and schedule-level reasons must not be conflated.

The [four-factor decomposition](docs/factorial_decomposition.md) provides a
separate, exploratory comparison of plan generation, ranking, commitment, and
reservation on 30 seeded synthetic workloads with frozen candidate pools.

## Contents

| Location | Purpose |
| --- | --- |
| `scripts/` | Scheduler, baseline policies, contact generation, experiments and reporting |
| `parameters/` | Benchmark and physical model settings |
| `tests/` | Tests for scheduling, geometry, and evidence checks |
| `results/` | Selected aggregate results and input fingerprints |
| `reservation/` | RACS-U experiments and saved results on synthetic workloads |

## Install

Use Python 3.11 and run the commands below from a terminal:

```sh
git clone https://github.com/KarusalaDeepak/leo-eo-scheduling.git
cd leo-eo-scheduling
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

## Run RACS on a small example

```sh
python examples/run_racs.py
python examples/run_racs.py --no-relay
python examples/run_racs.py --policy fewest_relays
```

No dataset is needed. Satellite A captures one 1-GB image and has no ground contact. With the relay enabled, satellite B receives the image and sends it over two ground contacts, finishing at 44 seconds. Without the relay, no request is delivered. This is a demonstration, not a paper benchmark.

## Run the RACS-U experiments

```sh
python reservation/run_reserve_sensitivity.py --out replay/reserve_sensitivity
python reservation/run_matched_booking_budget.py --workers 4 --out replay/matched_booking_budget
```

Both runs generate their own synthetic workloads and require no third-party data. The first compares several quantiles with no reserve and untuned fixed padding. The second tunes a fixed reserve on separate development workloads and compares it with RACS-U on 24 held-out workloads under matching booking caps. Use `--workers 1` if preferred. The output directories must not exist yet. See the [RACS-U guide](reservation/README.md) for output files and expected results.

## Verify the installation

```sh
python -m unittest discover -s tests -q
python -m unittest discover -s reservation -q
python scripts/build_scientific_evidence_manifest.py --verify
```

The tests and manifest check do not need external data.

## Reproduce the paper results

The current IEEE Access manuscript has 12 tables and four figures. Use the
saved summaries to inspect results or redraw data-driven figures without
rerunning the scheduler. For a fresh run, use the indicated inputs and compare
the new outputs with the archived evidence. Historical archive filenames may
refer to earlier manuscript numbering.

| Current paper result | How to reproduce it | Inputs for a fresh run |
| --- | --- | --- |
| Table 4; Figs. 1-2: delivery-overlay parameters, completion and priority | [Station and batch experiments](docs/benchmark_reproduction.md#ground-station-and-batch-solver-overlay) | The 20-satellite EOS-Bench JSON identified in the guide |
| Table 5: restricted contact-option MILP | [Independent option-generation comparison](docs/contact_option_milp.md) | The 20-satellite EOS-Bench JSON identified in the guide |
| Tables 6, 9; Fig. 3: reference geometry and camera-cone sweep | [Contact geometry and relay experiments](docs/contact_geometry.md) | The 3- and 20-satellite EOS-Bench JSONs identified in the guide |
| Tables 7-8: seeded relay and receiver/pairing sensitivity | [Relay-necessity audit](docs/relay_necessity_audit.md#separately-seeded-synthetic-geometry-workloads) | The 20-satellite EOS-Bench JSON identified in the guide |
| Table 10: matched route-selection comparison | [Contact geometry and relay experiments](docs/contact_geometry.md) | The 3- and 20-satellite EOS-Bench JSONs identified in the guide |
| Tables 11-12: synthetic-workload rules and held-out RACS-U comparison | [RACS-U reserve experiments](reservation/README.md) | None; generated workloads |

Tables 1-3 describe related work, experiment scope and score terms; Figure 4
is a downlink-contact schematic rather than a measured result. Historical
DataPort and additional plotting outputs remain in the repository but are not
numbered results in the current paper. The independent angle-validation audit
is in the paper's contact-audit supplement, not in this public repository.

The archived results come from controlled scenarios, not operational measurements. External inputs must be obtained from their providers. Raw or source-derived scenario files, per-request route traces from external inputs, and manuscript files are not included. Write replays to a fresh `replay/` directory so the saved results remain intact.

## Literature-inspired comparisons and RACS rescue

The repository includes a local CGS-inspired one-hop selector adapted from
Lowe et al.'s published pickup-and-delivery decision principle, plus
capture-first routing, a restricted nominal-rate MILP adaptation, and a static
rate-only reserve. The local selector is not a re-implementation of Lowe et
al.'s published discrete-event CGS system. This simulator reserves the full
capture duration, whereas the published system models acquisition as a contact
event. The Data Cycles and RHRS methods are also represented only by clearly
scoped local adaptations. See [the comparison report](docs/cgs_racs_comparison.md)
and the [routing](docs/literature_routing.md) and
[reservation](docs/literature_reservations.md) protocols for exact method
definitions, inputs, outputs and limitations.

The new **RACS-rescue** variant preserves the original six-plan RACS decision
whenever it finds a feasible plan. Only on rejection does it search additional
pickup opportunities. Across six related profile/payload conditions on each of
two archived geometries, RACS-rescue improved the original RACS in two 20-satellite
high-payload cases, tied it in the other ten, and had no losses in completed
requests or delivered priority. Against the matched CGS-inspired adaptation, it
tied completion and priority in all 12 conditions and used fewer relay requests,
but the CGS-inspired policy delivered earlier. These deterministic synthetic
comparisons show an objective-specific relay-efficiency advantage, not universal
superiority or statistical generalization. The saved summary also supports a
derived ISL image-payload measure (GB): relayed-request count multiplied by
the one-tile payload for that condition. This is not reserved ISL time, energy,
or total network-resource use because per-link booked intervals are not saved.
The archived rescue counters record 72 triggered searches, three feasible
complete fallback plans and three rescued requests. Mean schedule-call runtime
increased by 1.47 ms for the three-satellite cases and 1.12 ms for the
twenty-satellite cases. These are run-specific timings, not portable guarantees.

## Fixed-pool HiGHS MILP audit

The repository includes an independent SciPy/HiGHS MILP selector over a frozen,
incumbent-seeded candidate pool. It maximizes delivered priority, then
completed-request count, with at-most-one-plan-per-request, exclusive resource
reservations, and cumulative onboard-buffer constraints. The pool combines
feasible plans generated along five deterministic selector trajectories with
the complete RACS and RACS-rescue incumbent schedules. It is exact only over
that finite pool, not over all possible schedules.

Across the 12 archived geometry/profile/payload conditions, the MILP tied
RACS-rescue on completion and delivered priority in all 12. Every run proved
zero relative gap within the pool and none timed out. Solver-only time was
1.89--4.93 ms. Full comparison-pipeline time was 347.5--1492.3 ms because it
includes scenario preparation, incumbent generation, pool construction and
the solve. The pool includes the rescue schedule, so these results show that
the MILP found no better compatible selection among the generated candidates;
they do not establish candidate completeness or an end-to-end speed advantage.
See [the per-instance protocol and results](docs/independent_milp_baseline.md).

Reproduce the comparison with the exact geometry files identified in that guide:

```sh
python scripts/run_independent_milp_comparison.py \
  --geometry /path/to/three/geometry.json \
  --geometry /path/to/twenty/geometry.json \
  --out replay/independent_milp
```

Reproduce both geometry comparisons into new output directories:

```sh
python scripts/run_cgs_adaptation_comparison.py \
  --geometry /path/to/consistent_contacts/twenty/geometry.json \
  --volumes 0.01 1 3 --out replay/cgs_twenty
python scripts/run_cgs_adaptation_comparison.py \
  --geometry /path/to/consistent_contacts/three/geometry.json \
  --volumes 0.01 1 3 --out replay/cgs_three
```
## Additional diagnostic experiments

The [profile-informed contact-time sweep](reservation/results/profile_budget_sweep_20261211/REPORT.md) tests RACS-U against fixed margins tuned with the same declared stress information at three limits on reserved link time. The [correlated-stress replay](reservation/results/correlated_stress_20261211/REPORT.md) tests endpoint-shared errors and stress misspecification. The [score/resource diagnostic](docs/score_resource_diagnostic.md) measures RACS score-term variation and a resource-use penalty on fixed candidate pools; its provider-derived per-task traces remain local. These are paired diagnostics, not evidence of operational reliability or generalization beyond the tested geometries. The profile and correlated-stress summaries are generated from synthetic workloads.
