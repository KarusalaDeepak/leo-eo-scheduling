# Contact-Time-Constrained Marginal-Gain Reservation (CTMR)

CTMR is a separate exploratory method for reserving uncertain satellite
communication contacts. The constraint is an aggregate limit on **reserved
link-seconds**. It is not a monetary or energy budget. A 20-second satellite-
to-ground booking costs 20 link-seconds; a 20-second relay hop plus a 20-second
ground downlink costs 40 link-seconds. The ordinary contact-conflict and
storage checks still apply separately.

## Decision rule

For request `i`, feasible plan `q`, and reserve allowance `h`, the code
estimates `s_hat(i,q,h)`, the fraction of common planning draws on which all
image data reach the ground by the request deadline. The candidate's score is

`priority_i * s_hat(i,q,h) - lambda * booked_link_seconds(i,q,h)`.

The scheduler chooses the highest positive score and commits its contact
reservations. This comparison implicitly values the increase in expected
priority against the extra link-seconds required by a more conservative
allowance. It is a **sequential heuristic**: success curves can be
non-concave, future requests compete for contacts, and no global optimality
claim follows. A predeclared price grid is tried from an empty ledger each
time; the schedule with the highest planning-draw expected priority is used.

The allowance menu contains no reserve and five allowances computed from
the **same declared setup, rate, and contact-end error ranges** available to
the fixed comparator. All methods use the same capture/delivery candidate
rules, request order, physical checks, and held-out execution draws.

## Comparator and data split

The matched comparator uses the same price-based plan selector and the same
contact-time limit, but applies **one fixed allowance to every booking**. Its
allowance is selected on separate development workloads using fresh
development-evaluation draws, with reserved time breaking ties. Test
workloads are not used to choose that allowance. The 40- and 80-request
synthetic workloads contain
0.01-, 1-, 3-, and 20-GB payloads and the existing three link-rate classes.
The uncertainty draws are synthetic uniform errors, not measured failures.
The four base contact-time limits are 1700, 1169, 2782, and 2422
link-seconds for 40-regular, 40-sparse, 80-regular, and 80-sparse workloads.
They were rounded from an earlier development-only matched experiment and
are fixed constants in this runner, not chosen from CTMR test outcomes.

The main comparison gives both methods the same maximum link-seconds. They
may use different amounts below that limit. A stricter sensitivity test
additionally limits CTMR to no more link-seconds than the fixed method
actually books on each workload. This is an **analysis control**: a deployed
CTMR scheduler would not know a different method's future booking total.

The primary endpoint is on-time delivered priority divided by total offered
priority; rejected requests contribute zero. Secondary outputs are on-time
completed requests divided by offered requests, reserved link-seconds,
unused capacity, and schedule-construction time. Bootstrap intervals resample
workloads within the four request-density/contact-mix strata. The independent
statistical unit is a workload, not one simulation draw.

## Run

Install `requirements.txt`, then run from the repository root:

```sh
python -m unittest discover -s reservation -p 'test_contact_time_marginal_reservation.py' -q
python reservation/run_contact_time_marginal_reservation.py \
  --out replay/ctmr_high --stress high --cap 1.0 \
  --development-per-stratum 4 --per-stratum 15 \
  --planning-draws 64 --evaluation-draws 500
```

For the stricter contact-time control, choose new, disjoint seed-family
offsets and add `--match-realized-contact-time`. Each output directory must
be new. `protocol.json` records the frozen settings and workload IDs,
`development_fixed_grid.csv` records the fixed-allowance selection,
`workload_results.csv` records every paired outcome, and
`paired_summary.csv` records the stratified bootstrap comparison.

The strict control reported below used `--test-offset 13000
--development-offset 14000 --match-realized-contact-time` with the other
settings unchanged. It uses a separate test family, not the same 60 cases
as the equal-maximum-time comparison.

This prototype does not yet establish performance under real contact
uncertainty, correlated failures, or different orbital data. It should not
replace the existing paper's conclusions without those validations.

## Initial results (2026-12-11)

The high-stress, equal-maximum-time comparison used 16 development workloads
and 60 fresh test workloads. The fixed allowance selected on development was
16% rate reduction, 4.5% early-end allowance, and 4 seconds of extra setup.
The primary paired 95% interval resamples workloads within the four strata.

| Constraint | Method | Offered priority delivered | Requests delivered on time | Mean reserved link-seconds |
| --- | --- | ---: | ---: | ---: |
| Same maximum contact time | CTMR | 75.99% | 73.07% | 1757.6 |
| Same maximum contact time | Matched tuned fixed | 74.97% | 72.93% | 1698.7 |
| At most the fixed method's realized time | CTMR | 75.48% | 72.25% | 1666.1 |
| At most the fixed method's realized time | Matched tuned fixed | 75.39% | 74.56% | 1762.5 |

Under the shared maximum, CTMR's priority difference is **+1.02 percentage
points**, with a stratified paired interval of **+0.58 to +1.46 points** and
49 wins, zero ties, 11 losses. Its on-time request-completion difference is
only +0.14 points, with an interval crossing zero. CTMR books 58.9 more
link-seconds on average, although it stays under the common maximum on every
workload.

The stricter control uses a different fresh 60-workload seed family. CTMR
books **no more** link-seconds than the fixed comparator on every workload.
Its priority difference is **+0.09 points** (interval **-0.29 to +0.46**;
32 wins, one tie, 27 losses). Its request-completion difference is **-2.31
points** (interval **-3.05 to -1.67**). Because bookings are discrete, this
control leaves CTMR with 96.4 fewer reserved link-seconds on average rather
than exactly equal realized time. It is a sensitivity analysis, not a
deployed decision rule.

Delivered priority points per 1,000 booked link-seconds are averaged by
workload, rather than dividing aggregate points by aggregate time. Under the
shared maximum, CTMR/fixed are 142.61/144.77 (paired difference -2.16,
stratified 95% interval -5.55 to +1.62). Under the at-most-fixed-usage
diagnostic, they are 149.16/140.32 (difference +8.84, interval +6.06 to
+11.87). The latter efficiency gain accompanies a -2.31-point completion
difference, so it is not evidence of overall superiority. Reproduce these
efficiency summaries with:

```sh
python reservation/summarize_ctmr_efficiency.py \
  replay/ctmr_high_60_20261211/workload_results.csv \
  replay/ctmr_realized_60_20261211/workload_results.csv
```

These results do **not** establish CTMR as a superior scheduler. They show a
small priority gain under an equal maximum contact-time constraint, but no
clear priority gain under the stricter realized-time control and a request-
completion loss. Both comparisons use generated contacts and independent
synthetic uniform perturbations. No real-contact or correlated-error
generalization is supported.

The shared maximum is not an equal-use comparison. Across the 60 earlier
workloads, the mean limit was 2018.25 link-seconds. The tuned fixed rule booked
1698.7 link-seconds (84.6% of its per-workload limit on average), and CTMR
booked 1757.6 (87.0%). Neither rule reached its limit on any workload. Thus,
the first comparison cannot isolate the effect of choosing margins from the
effect of booking more contact time.

`run_ctmr_contact_time_frontier.py` is an exploratory follow-up. It evaluates
all 100 combinations in the existing fixed-margin grid plus the CTMR margin
menu. It also evaluates CTMR at limits from 50% to 150% of the reference.
At each limit, every fixed setting and CTMR are rerun under the same per-run
limit. For each workload and CTMR point, the analysis takes the best fixed
setting that books **no more** link-seconds than CTMR; it also considers
randomized mixtures of two settings whose expected booking does not exceed
CTMR's usage. The envelope uses held-out outcomes to choose its best point,
so it is an
**optimistic diagnostic**, not a deployable fixed policy or a fair test of
trained generalization. The plot includes paired workload intervals and both
priority and completion remain in the machine-readable results. Run:

```sh
python reservation/run_ctmr_contact_time_frontier.py \
  --out replay/ctmr_frontier --per-stratum 15 \
  --planning-draws 64 --evaluation-draws 500
python reservation/plot_ctmr_contact_time_frontier.py replay/ctmr_frontier
```

The previous 60-workload matched-usage check used a separate seed family and
was added after inspecting the equal-maximum result. The frontier is likewise
exploratory. No experiment here was preregistered, so any promising contrast
requires fresh confirmatory workloads before a method-superiority claim.

### Matched-cap pilot (four workloads)

The corrected high-stress pilot evaluated the 100-setting fixed grid plus the
CTMR menu at a common 1.0x limit, using eight planning draws and 100 held-out
execution draws per workload. It used one workload per density/contact-mix
stratum. This sample is deliberately too small for a confidence interval or
a publication claim. CTMR delivered 71.16% of offered priority and completed
70.83% of requests on time. The optimistic fixed envelope, constrained to no
more than CTMR's booked link-seconds on each workload, reached 75.42% priority
and 74.12% on-time completion. CTMR lost on priority in all four paired
workloads. The diagnostic difference was -4.26 percentage points in priority
and -3.30 points in completion. Because the envelope selects its best point
using the test outcomes, it is an optimistic comparator and does not itself
demonstrate that a deployable fixed policy would attain those numbers.

The pilot files are in `replay/ctmr_frontier_corrected_pilot_20261211`.
The earlier `replay/ctmr_frontier_pilot_20261211` used fixed schedules
generated at the largest cap for every comparison. The intermediate
`replay/ctmr_frontier_matched_cap_pilot_20261211` forced exact-time equality,
which penalized efficient fixed schedules. Both are retained as invalid
protocol audit trails, not scientific evidence. The current implementation
uses matched caps and an at-most-time frontier. Neither the paper nor the
replication package has been changed to claim CTMR superiority.

The saved result directories are `replay/ctmr_high_60_20261211` and
`replay/ctmr_realized_60_20261211`. The first directory contains both the
original summary and `paired_summary_stratified.csv`; use the stratified file
for the intervals above. The second was produced with the stratified
bootstrap directly in `paired_summary.csv`.
