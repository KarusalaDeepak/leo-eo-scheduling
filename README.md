# RACS: Reliability-Aware Congestion-Stressed Scheduling

Research code for scheduling Earth-observation capture and delivery in low-Earth-orbit satellite networks. A request counts as complete only if all of its image data reach a ground station by its deadline.

**RACS** builds feasible plans that can deliver data directly, split delivery across ground contacts, or use a one-hop satellite relay. It ranks the plans with a fixed score in the relay experiments. **RACS-U** changes how much contact time and capacity a plan reserves when setup time, link rate, or contact end time is uncertain. The main RACS-U comparison holds the plan selector fixed so it measures the effect of the reserve, not of a different ranking rule.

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

Table and figure numbers below refer to the IEEE Access manuscript. Use the saved summaries to inspect results or redraw figures without rerunning the scheduler. For a fresh run, use the indicated inputs and compare the new outputs with the archived evidence.

| Paper result | How to reproduce it | Inputs for a fresh run |
| --- | --- | --- |
| Table 4 and Figs. 2–5: station count, relay availability, batch size, and later arrivals | [Station and batch experiments](docs/benchmark_reproduction.md#ground-station-and-batch-solver-overlay) | The 20-satellite EOS-Bench JSON identified in the guide |
| Tables 5–10 and Fig. 6: direct-delivery bounds, camera width, setup time, and selector comparison | [Contact geometry and relay experiments](docs/contact_geometry.md) | The 3- and 20-satellite EOS-Bench JSONs identified in the guide |
| Tables 11–13: reserve sensitivity, booking cost, and equal-budget test | [RACS-U reserve experiments](reservation/README.md) | None; generated workloads |
| Tables 14–15 and Fig. 8: retained benchmark comparison and diagnostic | [Legacy benchmark experiments](docs/benchmark_reproduction.md#legacy-dataport-comparison) | The nine IEEE DataPort JSONs identified by their saved hashes |

To redraw the seven data-driven figure files directly from the saved summaries, see [Plot saved results](docs/benchmark_reproduction.md#plot-saved-results). Figure 1 is a system schematic and Fig. 7 is a booking illustration in the manuscript, not experimental plots. The independent angle-validation audit is provided with the paper's contact-audit supplement; this repository does not include that audit package or the manuscript.

The archived results come from controlled scenarios, not operational measurements. External inputs must be obtained from their providers. Raw or source-derived scenario files, per-request route traces from external inputs, and manuscript files are not included. Write replays to a fresh `replay/` directory so the saved results remain intact.
