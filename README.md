# RACS: Reliability-Aware Congestion-Stressed Scheduling

Research code for scheduling Earth-observation capture and delivery in low-Earth-orbit satellite networks. A request counts as complete only if all of its image data reach a ground station by its deadline. RACS constructs feasible plans for direct delivery, split downlinks, and one-hop inter-satellite relays. The repository also includes matched selectors, fixed-block MILP, and RACS-U quantile-based booking reserves.

## Contents

| Location | Purpose |
| --- | --- |
| `scripts/` | Scheduler, baseline policies, contact generation, experiments and reporting |
| `parameters/` | Benchmark and physical model settings |
| `tests/` | Tests for scheduling, geometry, and evidence checks |
| `results/` | Selected aggregate results and input fingerprints |
| `reservation/` | RACS-U experiments and saved results on synthetic workloads |

## Setup and checks

Use Python 3.11. From the repository root:

```sh
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest discover -s tests -q
python -m unittest discover -s reservation -q
python scripts/build_scientific_evidence_manifest.py --verify
```

The tests and manifest check do not need external data.

## Reproducing the experiments

- [Contact geometry and relay comparison](docs/contact_geometry.md): rebuild capture, downlink, and relay contacts with two EOS-Bench inputs, then reproduce the relay, booking, and camera-angle comparisons.
- [Deterministic scheduling and benchmark experiments](docs/benchmark_reproduction.md): run the station-count sweep, the batch solver and the nine-scenario legacy comparison, or redraw figures from saved summaries.
- [RACS-U reservation experiments](reservation/README.md): reproduce the reserve sensitivity and held-out, equal-budget comparison. They use synthetic workloads and do not need third-party files.

The archived results come from controlled scenarios, not operational measurements. External inputs must be obtained from their providers. Raw or source-derived scenario files, per-request route traces from external inputs, and manuscript files are not included. Write replays to a fresh `replay/` directory so the saved results remain intact.
