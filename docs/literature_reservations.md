# Literature-anchored reservation comparison

## Scope And Labels

B is a **generic restricted-plan nominal MILP inspired by joint optimization**, not a Levinson reimplementation. Levinson et al. use Data Cycles, agile-satellite coordination, and energy constraints in their NASA application; those are not reproduced here. [Levinson et al., IJCAI 2025](https://ijcai.org/proceedings/2025/0950.pdf).

C is a **static development-tuned rate-only ablation**, not Chi RHRS. Chi et al. combine conditional prediction-error modeling with rolling-horizon EDF decisions and feedback updates; C does not implement those mechanisms. [Chi et al., HPCC 2026](https://clouds.cis.unimelb.edu.au/papers/LEOSatellite-HPCC2026.pdf).

These are controlled baseline/ablation comparisons under this repository's simulator, not experimental reproductions of either published algorithm. No positive result is enforced.

## Frozen Protocol

- Original protocol: `reservation/results/matched_booking_budget_v1/frozen_protocol.json`. All 16 development and 24 held-out profiles are unchanged, balanced across 40/80 tasks and regular/sparse contacts.
- Shared caps (link-seconds): 40 regular 1700; 40 sparse 1169; 80 regular 2782; 80 sparse 2422. Caps are historical development-derived values, not recomputed or selected using held-out data.
- Five methods evaluated on every one of the same 24 cases at low/moderate/high stress: RACS-U q95, historical tuned fixed, original no reserve, B nominal MILP, C rate-only.
- Each method uses 500 keyed independent draws, with `Trials((20261205, split, case, level), 500, None, "independent")`; the same Trials object is shared across methods within a case/stress level. Contact-level keys preserve common random numbers when schedules differ.
- Historical fixed reserve remains `(rate_loss=.16, end_loss=.04, setup_seconds=4)`, selected in the original development tuning. The 100-point grid was **not newly executed**. It is a preregistered historical comparator, not a fresh current-source training claim.
- Rate-only grid is `.10, .14, .16, .18, .20`, with end/setup allowances exactly zero. Selection uses only high-stress development coverage, then lower reserved seconds, then declared grid order. Selected **.20**, development on-time fraction **0.612959375**, mean booked seconds **1900.4375**. No held-out retuning.
- Nominal and no-reserve use exactly `Headroom(0, 0, 0)`, not a median-quantile approximation. Physical shared-booking setup remains 10 seconds for all methods; zero setup allowance does not remove physical setup.
- The same candidate helper and independent storage/resource/contact/payload validator are reused without changing existing code. Priorities and execution physics are unchanged.

Protocol was saved before development evaluation; the selected rate and final protocol were saved before any held-out evaluation:
- Initial freeze: `2026-12-09T10:57:47.994860+00:00`.
- Selection freeze: `2026-12-09T10:57:53.004402+00:00`.

## Nominal MILP

One binary MILP covers the full 40- or 80-task workload, maximizing admitted nominal priority with no objective tie perturbation. Constraints enforce at most one plan per request, resource interval conflicts, cumulative storage bounds at all event epochs, and the same link-seconds budget **inside** the MILP. The incumbent is independently validated; no repair or clipping is used. No small rolling batches or request truncation are used.

The pool uses the same six construction templates in the direct/fallback/forced-one-hop views used by the sequential comparators, deduplicated and physics-screened. It can therefore contain more than six plans per task across those views. MILP candidates are generated once against an empty ledger; sequential methods generate against their evolving ledgers. Fixed slots can disadvantage the MILP by omitting useful delayed/packed alternatives. Its status/gap certifies only the restricted-plan priority optimization, **not a universal optimum** or superiority/inferiority of joint optimization generally.

## Measured Results

Coverage is the workload-average on-time fraction of all offered requests. Differences below are RACS-U minus comparator in percentage points (pp); CIs are pointwise 95% percentile intervals from 10,000 paired workload bootstrap samples, stratified with six cases per stratum and seed 20261205. Win/tie/loss counts refer to coverage on 24 workloads, not independent Monte Carlo draws. Table values are rounded; full floating-point measurements are in the CSVs.

| Stress | Comparator | RACS-U % | Comparator % | Difference pp | 95% CI pp | W/T/L |
|---|---|---:|---:|---:|---|---|
| low | Historical tuned fixed | 82.153958 | 76.718750 | +5.435208 | [+4.810727, +6.060523] | 24/0/0 |
| low | Original no reserve | 82.153958 | 54.461875 | +27.692083 | [+26.721849, +28.718479] | 24/0/0 |
| low | B: nominal restricted MILP | 82.153958 | 51.143542 | +31.010417 | [+29.623633, +32.287083] | 24/0/0 |
| low | C: static rate-only | 82.153958 | 75.615313 | +6.538646 | [+5.806979, +7.270836] | 24/0/0 |
| moderate | Historical tuned fixed | 80.505729 | 76.718750 | +3.786979 | [+3.109888, +4.513857] | 24/0/0 |
| moderate | Original no reserve | 80.505729 | 45.121146 | +35.384583 | [+34.230625, +36.530971] | 24/0/0 |
| moderate | B: nominal restricted MILP | 80.505729 | 41.882917 | +38.622812 | [+37.229576, +39.910323] | 24/0/0 |
| moderate | C: static rate-only | 80.505729 | 67.702604 | +12.803125 | [+11.965622, +13.692961] | 24/0/0 |
| high | Historical tuned fixed | 75.684167 | 76.148958 | -0.464792 | [-1.065000, +0.091779] | 14/0/10 |
| high | Original no reserve | 75.684167 | 40.514896 | +35.169271 | [+33.867987, +36.420911] | 24/0/0 |
| high | B: nominal restricted MILP | 75.684167 | 36.891562 | +38.792604 | [+37.364784, +40.206573] | 24/0/0 |
| high | C: static rate-only | 75.684167 | 59.718333 | +15.965833 | [+15.053714, +16.860641] | 24/0/0 |

At high stress, RACS-U is **0.464792 pp lower** on average than historical fixed; its CI [-1.065000, +0.091779] pp crosses zero, with 14 wins and 10 losses. This does not establish a high-stress advantage over the tuned fixed comparator. Improvements against B and C do not establish superiority over the published Levinson or Chi methods. The MILP optimizes priority rather than coverage; this objective difference must also be considered.

### Resource And Priority Means

All methods respect the same caps. Reserved seconds count setup and relay/downlink hops separately. Priority below is expected delivered priority under the same uncertainty draws, not the MILP's nominal objective. Complete resource and priority contrasts/CIs are in `held_out_summary.csv`.

| Stress | Method | Admitted | Delivered Priority | Reserved Seconds | Nominal Reserved GB | Unused GB |
|---|---|---:|---:|---:|---:|---:|
| low | RACS-U q95 | 48.875000000 | 277.417500000 | 1879.041666667 | 69.008854167 | 7.650904197 |
| low | Historical tuned fixed | 45.541666667 | 256.958333333 | 1929.875000000 | 75.127656250 | 22.562834954 |
| low | Original no reserve | 50.166666667 | 181.475166667 | 1850.583333333 | 67.090260417 | 2.263811266 |
| low | B: nominal restricted MILP | 43.375000000 | 180.885416667 | 1562.250000000 | 63.996250000 | 2.607338909 |
| low | C: static rate-only | 47.250000000 | 255.299500000 | 1926.666666667 | 72.598750000 | 15.612744766 |
| moderate | RACS-U q95 | 47.791666667 | 271.967916667 | 1909.541666667 | 71.885156250 | 13.056065821 |
| moderate | Historical tuned fixed | 45.541666667 | 256.958333333 | 1929.875000000 | 75.127656250 | 22.552499996 |
| moderate | Original no reserve | 50.166666667 | 150.117333333 | 1850.583333333 | 67.090260417 | 3.315818586 |
| moderate | B: nominal restricted MILP | 43.375000000 | 148.165750000 | 1562.250000000 | 63.996250000 | 3.598688439 |
| moderate | C: static rate-only | 47.250000000 | 228.630333333 | 1926.666666667 | 72.598750000 | 15.517516627 |
| high | RACS-U q95 | 45.000000000 | 252.735500000 | 1929.583333333 | 76.027395833 | 23.942728834 |
| high | Historical tuned fixed | 45.541666667 | 254.986583333 | 1929.875000000 | 75.127656250 | 22.551636557 |
| high | Original no reserve | 50.166666667 | 135.073500000 | 1850.583333333 | 67.090260417 | 5.691881243 |
| high | B: nominal restricted MILP | 43.375000000 | 130.885166667 | 1562.250000000 | 63.996250000 | 5.854310224 |
| high | C: static rate-only | 47.250000000 | 201.390083333 | 1926.666666667 | 72.598750000 | 15.943457204 |

## Solver Check

All **24/24** actual solves returned status **0**, success true, and reported relative MIP gap **0.0**. No timeouts or missing incumbents occurred. Solver time: min **1.429083000 ms**, mean **4.618092166 ms**, max **12.790541979 ms**. Mean end-to-end MILP planning time, including candidate generation and validation: **58.435871455 ms**. A 60-second solve limit and zero requested relative gap were preregistered. The same nominal MILP schedule is reused at all three stresses: 24 solves, not 72 independent solves.
Candidate pools contain **70-274** plans per workload. `solver_diagnostics.csv` records each status, message, time, gap, dual bound, node count, workload size, plan count, nominal objective, cap and booked seconds.

## Archived Replay Check

Both RACS-U and historical tuned fixed were rerun on current code. All **144** case/stress/method rows reproduce archived counts and all nine checked metric fields **exactly**, with no tolerance and no numeric differences. See `archive_replay_check.json`. The old frozen metadata has six source-hash mismatches; these are disclosed rather than silently accepted. The optional supplement check shows the scheduler and booking-budget driver are byte-identical to the supplied later supplement; the four other compared files differ only by trailing whitespace and/or the portable `CODE` path. This supports replay compatibility without claiming the original tuning was rerun.

## Test Check

- 15 reservation tests passed, including seven new tests for cap enforcement/zero cap, full 40/80 workload in one MILP, zero nominal margins, retained physical setup, common draw keys, development-only rate selection, frozen configuration, source hashes, reference-path privacy, portable commands, and one diagnostic per actual solve.
- 107 repository tests passed. Logs are in the results root.
- Post-run integrity checks confirm 80 development rows, 360 unique held-out rows, all caps, all full workloads, zero nominal margins, zero rate-only end/setup allowances, exact archive replay, unchanged source hashes, and run artifact hashes. See `validation.json`.

## Sources And Packaging

Runner and test sources are frozen at the hashes below. The run manifest also records physics, all imported repository scheduler/evaluator sources, package versions, historical hashes, original archive artifact hashes, and the optional supplement comparison. Reference directory paths are not persisted. `completion.json` hashes the original run artifacts; `package_manifest.json` additionally hashes this report, test logs and packaging outputs.

| Source | SHA-256 |
|---|---|
| `run_matched_booking_budget.py` | `b2da982d0e263055e04f5f9ead41bf84f53e01694df5631a9f7dfb4a9f251ab4` |
| `full_track_physics.json` | `d0ce4c071098246c924f8f5ec987d787e1bd3ce701d6150db7e0e3cadb5529d9` |
| `matched_scheduler.py` | `e2ceeeaa0cbc8824090a4a065583c3f95e2d886b81363a58366442cc0cc4eeb6` |
| `rolling_horizon_batch_scheduler.py` | `a17425dcb8ceb827d852169cd9ed1392e02c5d32901fab296229be4e06e1c081` |
| `run_full_track_regime_sweep.py` | `46076d31b46d2e817ab83455aae594a25156c2aa2708d5446c5d1613a7478b0d` |
| `parameter_registry.py` | `9fa29190bf82cbf1905be5327d5640d0689b2a7bca79fe642820ddebac2363c3` |
| `run_reserve_sensitivity.py` | `a98fa1e7a19ee8b85c104edea43f9b47c6c60a135a459e2634896a32fe58be23` |
| `run_uacg_experiment.py` | `bd16e0ff507bf351cf5009632742c7f9bafacce56408de6249171add50bf65e0` |
| `run_matched_generator.py` | `e2267f6bae181549d166bc3b41b586a6a81395abccdec54732434e33ac4c80ac` |
| `run_reliability_pilot.py` | `476e7251d8435d815246548fa4e154080a5697e4efecee1f118f0c08562745d7` |
| `run_literature_reservation_comparison.py` | `39cd46a90e39782b88c88f20b5d3503399f648800773c1f6a9ee87ecdd348edc` |
| `test_literature_reservation_comparison.py` | `f840d6b6c1e3b4cc682174d0917b38f0eab103897aee3fcbf7477ee76932249f` |

### Reproduce

From the public-code root, use a suitable Python environment and a fresh output directory. Replace `<fresh-output>` with a directory that does not yet exist:

```sh
python reservation/run_literature_reservation_comparison.py --workers 4 --out <fresh-output>
```

To reproduce the manuscript's high-stress per-workload comparison plot from the
archived paired outcomes, run:

```sh
python scripts/plot_racs_u_paired_differences.py \
  --pairs results/literature_reservations/held_out_pairs.csv \
  --summary results/literature_reservations/held_out_summary.csv \
  --output results/figures/racs_u_paired_differences.pdf
```

Optionally supply `--reference-source-dir` pointing to a reservations supplement root containing `Reliability_Pilot/` and `Code_and_Manuscript/`; that local path is never written into manifests. Existing output directories are deliberately not overwritten. All outputs are written directly into the requested directory; no version-named or per-case directories/files are generated. The runner uses only the frozen archive shipped in the repository for profiles, caps, fixed selection, and numeric replay checks. No manuscript or existing scheduler/evaluator file was edited; no commit was created.

## Public Export Check

All public artifacts are directly in `results/literature_reservations/`; there are no subdirectories or per-case checkpoint files. The portable command is recorded in both protocol manifests. All five scientific result CSVs match the accepted run exactly, excluding measured planning/solver runtimes, which were refreshed by the rerun. Sources and artifact hashes were regenerated after the source change. No user-home or temporary reference paths occur in the public export.
