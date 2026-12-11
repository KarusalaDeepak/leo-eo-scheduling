# Relay-necessity audit

This tool answers a narrower question than the scheduler: for a one-image
request tested **alone**, is there a timely direct route, only a timely
one-hop relay route, or neither? `DIRECT` does not mean a direct route remains
available after other requests reserve contacts. `RELAY_ONLY` means no direct
single-window route exists under the tested contact and booking model. It does
not assert that the scheduler will find or jointly schedule the relay route.

For each eligible observation window the tool uses the earliest legal capture
finish. It checks all direct downlinks, then all one-hop ISL/downlink pairs,
with integer-second transfer durations and the configured usable rate. A
positive label includes a witness: capture, hop if used, and ground delivery.
The earliest capture is sufficient only for this isolated existence test:
delaying capture cannot make a later contact available sooner. It is not a
proof about shared storage, energy, camera slew, or competing bookings.
With a direct scan of the supplied windows, its per-request work is bounded
by the number of capture windows times the direct downlinks plus the number
of one-hop ISL/downlink pairs. The implementation does not claim an indexed
near-linear search or exhaustive multi-request optimization.

For relays used in a finished schedule, the tool replays earlier commitments
and reports one of four reasons:

- `necessary_in_isolation`: the request has no direct route even alone.
- `preference_with_same_pool_direct`: the selector's own candidate pool
  contained a feasible direct plan under the replayed ledger, but it chose
  a relay.
- `direct_only_under_single_sat_generator`: the six-rule pool had no direct
  plan, but the separate single-satellite generator found one. This is a
  candidate-generation difference, not evidence that ranking favored relay.
- `contention_or_generator_limit`: a direct route exists in isolation but
  the bounded candidate generator found none under the replayed ledger.
  This category cannot distinguish contention from a search limitation.

The audit does not test split downlinks, multi-hop relays, simultaneous
schedules, or operational reliability. It is not a global optimality test.

## Reproduce

First obtain the two original EOS-Bench files named in
`docs/contact_geometry.md`, then rebuild the contact windows with the
10-second grid:

```sh
python scripts/run_consistent_contacts.py /path/to/three-source.json \
  /path/to/twenty-source.json --out replay/contact_reference \
  --contacts replay/contacts
python scripts/run_relay_necessity_audit.py \
  --three replay/contacts/three/geometry.json \
  --twenty replay/contacts/twenty/geometry.json \
  --output replay/relay_necessity
python -m pytest -q tests/test_classify_relay_necessity.py
```

The input to the second command is a reconstructed `geometry.json`, **not**
an original EOS-Bench JSON. The wrapper uses one ground station, the original
and modified release profiles, a 0.01-GB one-image payload, and both whole-
pass and shared-pass booking. Shared pass adds a 10-second downlink setup.
The five CSVs contain request labels and witnesses, aggregate route counts,
selected relay-use labels, aggregate relay-use counts and priority sums, and
paired relay-off/on gains and losses. A request lost in the relay-on schedule
is a schedule difference, not proof that relay contention caused its loss.
They are local outputs because reconstructed routes derive from external
scenario data. The brute-force test independently enumerates integer capture
and transfer starts on 200 random small instances; those are test cases, not
200 independent orbital scenarios.

## Separately Seeded Synthetic Geometry Workloads

The extended test resamples 100 of the 500 mission targets in the open
20-satellite EOS-Bench input and independently draws each satellite's mean
anomaly and ascending-node longitude. It retains each satellite's orbit size,
eccentricity and inclination. The same 30 seeds (26001--26030), reconstructed
10-s contact grid, one ground station, 0.01-GB images and 10-s shared-pass
setup are used for all policies and for both relay-off and relay-on runs.
This is a synthetic replication conditional on one source family; it is not
validation against 30 unrelated constellations or measured ground passes.

```sh
python scripts/run_relay_necessity_replications.py \
  --source /path/to/Scenario_S1_Sats20_M500_T0.5d_dist0.json \
  --output replay/seeded_relay_audit.csv --seeds 30 --first-seed 26001
python -m pytest -q tests/test_relay_necessity_replications.py
```

The saved local CSV has one row per seed and selector, with direct-route
labels, relay-off/on completions, request gains and losses, and selected
relay-use counts. Bootstrap intervals below resample the **30 workload-level
differences**, not the 3,000 individual requests, 10,000 times with NumPy's
`default_rng(26031)`.

| Selector | Mean relay off | Mean relay on | Mean gain [paired 95% interval] | Gain/tie/loss workloads | Mean relay uses |
| --- | ---: | ---: | ---: | ---: | ---: |
| RACS | 91.90 | 95.83 | 3.93 [3.17, 4.77] | 29/1/0 | 5.97 |
| Earliest finish | 91.90 | 95.83 | 3.93 [3.17, 4.77] | 29/1/0 | 6.73 |
| Fewest relays, then earliest | 91.90 | 95.80 | 3.90 [3.13, 4.77] | 29/1/0 | 3.90 |

The gain ranged from 0 to 12 requests per workload (median 4). Across the
30 workloads, 136 requests had an isolated relay-only route. RACS and
earliest finish each delivered 118 additional requests with relays, and the
fewest-relays rule delivered 117. Every gained request lacked an isolated
direct route on its own workload's 10-s contact grid; no policy lost a
previously delivered request in this run. The 30 target samples overlap
because they draw from the same 500-mission pool. These observations support
relay opportunity under the model, not RACS score superiority.

## Reference checks

The isolated direct counts match the archived direct ceilings in
`results/consistent_contacts/summary.csv`.

| Geometry | Release profile | Direct | Relay-only | No tested route |
| --- | --- | ---: | ---: | ---: |
| 3 satellites | Original | 100 | 0 | 0 |
| 3 satellites | Modified | 90 | 0 | 10 |
| 20 satellites | Original | 90 | 8 | 2 |
| 20 satellites | Modified | 82 | 7 | 11 |

These route labels happen to be the same in whole- and shared-pass booking
for the 0.01-GB payload. In the 20-satellite **shared-pass** schedule, all
three selectors complete 98 requests in the original profile and 89 in the
modified profile. Their relay-use counts differ:

| Selector | Original: necessary / optional | Modified: necessary / optional |
| --- | ---: | ---: |
| RACS | 8 / 2 | 7 / 2 |
| Earliest finish | 8 / 5 | 7 / 5 |
| Fewest relays, then earliest finish | 8 / 0 | 7 / 0 |

Here, “optional” means a feasible direct candidate existed in the
selector's own six-rule pool under its replayed ledger. The simple
fewest-relays rule matches completion
while using fewer relays in these cases. Therefore the result supports the
**relay-necessity diagnostic**, not superiority of the RACS score. The
three-satellite input spans seven days and the 20-satellite input spans twelve
hours, so their raw counts are not a controlled constellation-size comparison.

The paired relay-off/on comparison shows eight gained and zero lost requests
in the 20-satellite original shared-pass case, and seven gained and zero lost
in the modified case. All 15 gained requests are relay-only by the isolated
test. In the original three-satellite whole-pass case, three requests are
gained and three are lost, so completion does not change. These paired
differences identify substitutions, not the physical cause of each loss.
Earliest-finish can legitimately choose an optional relay when it completes
sooner than a direct plan; requiring zero optional relays from that selector
would be an invalid test.
