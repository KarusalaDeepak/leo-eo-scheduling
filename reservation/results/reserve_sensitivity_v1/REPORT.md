# RACS-U: quantile sensitivity and resource-efficiency experiment

## Scope

The IEEE Access title, manuscript and replication package are unchanged. This
separate study evaluates a reservation method, not reliability-first ranking.
The existing fewest-relays and original RACS selectors each receive all five
reserve settings, with no certification, look-ahead or opportunity-cost score.
The opportunity-cost result belongs to a separate experiment.

## Methods

We generated 36 fresh synthetic workload/contact realizations. Development
contains 12 workloads and test contains 24, balanced across four strata:
40 or 80 offered requests, crossed with regular or sparse contacts. The sparse
case randomly removes approximately 35% of communication windows, preserving
both directions or neither for each relay contact. The 80-request cases add an
independent set of requests mapped onto the same spacecraft. The regimes are
synthetic; they do not approximate a measured satellite deployment.

Both whole-pass and shared-pass booking use the same direct and one-hop
templates, order and nominal resource checks. The stress levels follow UACG v1:
ground setup varies by up to +/-1, +/-2 or +/-4 seconds; rate varies by
+/-5%, +/-10% or +/-20%; contact ends can shorten by up to 1%, 3% or 5%,
respectively. Setup is 10 seconds nominal for shared passes and zero nominal
for whole passes, with realized ground setup clipped at zero. Actual setup and
rate are sampled symmetrically; shortening is one-sided. Test draws are paired
across reserve methods and selectors in each workload/stress/mode cell.

Methods are no reserve; fixed (2 s extra ground setup, 10% lower rate, 3%
shorter contact); and quantile settings 90, 95 and 99. For quantile `q`, we
reserve against the lower `1-q` percentile of rate and the upper `q`
percentiles of setup and contact-tail loss. Time is rounded conservatively to
whole seconds; two different quantiles can have equal rounded allowances.
These are design margins, not a guarantee of reliability.

Before the test workloads were generated, the development rule selected the
quantile giving the highest workload-average all-offered delivery using
fewest relays on shared passes, averaged over three stress levels. Ties prefer
less booked link time. The frozen quantile versus fixed reserve is the main
validation comparison. Other test quantiles are sensitivity results, not
retuned defaults. Each condition uses 500 draws separate from development.
Pointwise paired 95% intervals use 10,000 workload bootstrap resamples,
stratified by density and contact availability; they do not treat requests or
draws within a workload as independent observations.

## Resource accounting

- Reserved link-seconds: sum of booked transmission slot lengths on ground
  and relay links, including setup; a relay is counted once as a link.
- Nominal reserved GB: the payload budget of those slots at nominal usable rates
  and nominal setup, before uncertainty.
- Realized usable GB: the expected budget left after sampled setup, rate and
  contact-end changes in those same slots.
- Utilized GB: bytes actually transferred across ground and relay legs,
  including partial transfers. The same payload can count twice on a relay
  route; these are link bytes, not unique image bytes.
- Unused GB: realized usable GB minus utilized GB. Capacity that disappears
  under uncertainty is not counted as unused. A relay cannot downlink bytes
  it never received. Partial images do not count as completed requests.
- Link-seconds per on-time delivery: all booked link time divided by expected
  delivered requests. This accounts for resources booked for failed deliveries.

The simulation retains nominal slots and planned routes, with no retry,
post-deadline recovery, or new resource reservations. The held-out reliability
estimate is the fraction delivered on time among admitted requests, not an
individual plan certification. On-time delivery among all offered requests
is the primary outcome and is averaged equally over workloads.

## Replay

From the pilot directory, using the existing Python environment:

```sh
python3 -m unittest -v
python3 run_reserve_sensitivity.py --out reserve_sensitivity_v1_replay
```

Use a new output directory. Raw test and development results, frozen selection,
stratified intervals and paired differences are in the outcome files.

## Main test result

Development selected the 95th-percentile reserve. Under high uncertainty
and shared-pass booking on the 24 untouched test workloads, fewest relays
delivered 79.01% on time with that reserve versus 69.05% with fixed padding:
+9.96 percentage points (paired 95% interval +8.71 to +11.13, 24/24 wins).
Original RACS gained 9.65 points with the same reserve change. Low stress
showed a smaller benefit; moderate shared-pass performance was similar.
The three quantiles all achieved about 79% at high stress, and the 99th
percentile did not maximize delivery among all offered requests.

The selected reserve increased booked link time from 1,987.67 to 2,055.25
seconds per workload. It lowered time booked per successful delivery from
49.05 to 44.58 seconds but increased unused usable capacity from 15.51 to
25.69 GB. This is a request-delivery improvement with a capacity trade-off,
not a claim that utilization or unique image-byte throughput improved. See
`RACS_U_manuscript.pdf` for the follow-up research draft.

