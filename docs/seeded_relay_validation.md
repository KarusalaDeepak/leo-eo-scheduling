# Seeded Relay-Opportunity Validation

This experiment tests whether relay gains occur beyond the two reference
profiles. It uses 30 separately seeded **synthetic** workloads conditional on
the open 20-satellite EOS-Bench source family. Each seed samples 100 of its
500 missions without replacement and independently redraws each satellite's
mean anomaly and ascending-node angle. Orbit size, eccentricity, inclination,
target pool and link-model assumptions remain from the same source family.
The resulting workloads are not measured passes or unrelated constellations.

For every seed, the contact generator rebuilds imaging, one-station downlink
and one-hop relay windows on a ten-second grid. Each image has 0.01 GB of
data. Shared downlink contacts include ten seconds of setup time. RACS,
earliest finish and fewest-relays-then-earliest use the same workload and
are each run with relays disabled and enabled. The isolated route test labels
a request `RELAY_ONLY` when it is capture-feasible but has no timely direct
route on that generated contact grid.

| Selector | Mean off | Mean on | Mean paired gain [95% bootstrap interval] | Gain/tie/loss workloads |
| --- | ---: | ---: | ---: | ---: |
| RACS | 91.90 | 95.83 | 3.93 [3.17, 4.77] | 29/1/0 |
| Earliest finish | 91.90 | 95.83 | 3.93 [3.17, 4.77] | 29/1/0 |
| Fewest relays | 91.90 | 95.80 | 3.90 [3.13, 4.77] | 29/1/0 |

Each workload has 100 requests. The bootstrap resamples the 30 **workload
differences** 10,000 times using `numpy.random.default_rng(26031)`. The
RACS gain ranged from zero to twelve requests, with median four. RACS and
earliest finish each delivered 118 additional requests across all workloads;
fewest relays delivered 117. Every gained request was `RELAY_ONLY` in its
isolated test. No policy lost a previously delivered request in this run.
Mean relay-using requests were 5.97 for RACS, 6.73 for earliest finish and
3.90 for fewest relays. The result supports relay opportunity in this model,
not superiority of the RACS ranking score.

The [per-seed aggregate CSV](seeded_relay_summary.csv) contains no mission
identifiers or source data. To regenerate it, obtain the EOS-Bench source
file named in `docs/contact_geometry.md` and run from the repository root:

```sh
python scripts/run_relay_necessity_replications.py \
  --source /path/to/Scenario_S1_Sats20_M500_T0.5d_dist0.json \
  --output replay/seeded_relay_audit.csv --seeds 30 --first-seed 26001
python -m pytest -q tests/test_relay_necessity_replications.py \
  tests/test_classify_relay_necessity.py
```

The full local output has 90 rows, one per seed and selector. It also records
request identifiers gained or lost. These identifiers and the benchmark
source are not redistributed in the public repository.
