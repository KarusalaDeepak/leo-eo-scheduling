# Relay-assumption sensitivity

This experiment changes one contact-model assumption at a time on the same
30 synthetic workloads. It does not validate operational satellite links.

Start with the provider-hosted EOS-Bench `Scenario_S1_Sats20_M500_T0.5d_dist0.json`
input described in `docs/contact_geometry.md`. Run from the repository root:

```sh
python scripts/run_relay_assumption_sensitivity.py \
  --source /path/to/Scenario_S1_Sats20_M500_T0.5d_dist0.json \
  --physics parameters/full_track_physics.json \
  --output results/relay_assumption_sensitivity.csv \
  --seeds 30 --first-seed 26001
```

Each seed resamples 100 of the 500 source targets and each satellite's orbital
phase and ascending-node angle. The experiment uses a 10-second contact grid,
shared-pass downlinks with 10-second setup, fixed nominal rates, and the same
three selectors in every paired relay-off/on comparison. The reference has one
receiver, 0.01-GB images, and relay links only between satellites adjacent in
the source ordering. Variants use two, four, or eight generated receiver sites;
the union of each satellite's nearest Earth-clear line-of-sight peer at each
sample; or 1- and 3-GB images. The alternative relay rule does not model a
maximum link range or compatible terminals.

`off_completed`, `on_completed`, and `net_gain` count completed requests.
`gained` and `lost` count request-identity changes; they need not equal the net
gain. For the reference setting, the output also classifies actual relay use
as `necessary_in_isolation`, `preference_with_same_pool_direct`,
`direct_only_under_single_sat_generator`, or
`contention_or_generator_limit`. The second category is a selector preference
within its own six-rule pool. The third means only the separate
single-satellite generator found a direct route. The fourth cannot distinguish
resource contention from a bounded plan-generator miss.

For larger images, a checked direct route includes one downlink or a split
downlink found by either of the scheduler's two delivery-order rules. Failure
to find a route is only a bounded-search result, not a proof that no direct
split route exists. The exhaustive small-instance check in
`tests/test_classify_relay_necessity.py` covers the one-window small-image
case only.

The manuscript's gain intervals resample the 30 paired workload differences
10,000 times with seed 26031. The reference RACS mean gain is 3.93 requests
per workload; it drops to zero with eight receivers. This finding limits the
one-receiver claim rather than supporting a general relay advantage.
