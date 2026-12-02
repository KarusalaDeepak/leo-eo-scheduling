# Matched booking-budget comparison

## What was held fixed

Use the fewest-relays-then-earliest selector and shared-pass reservations with
10 seconds of nominal ground setup. The methods share workload, request
ordering, physics, feasibility checks, route templates and execution draws.
Only the allowance changes. A hard cap counts total link-seconds, including
setup and each hop separately. It is not a byte budget. Bookings are not
forced to fill the budget.

The cap is the rounded mean uncapped high-stress RACS-U booking time among
the four development workloads in each stratum. The resulting caps for
40 regular, 40 sparse, 80 regular and 80 sparse are 1700, 1169, 2782 and
2422 seconds. The same caps are used for all three stress levels.

## Tuning and validation

RACS-U retains q=0.95 from the prior study. The 100-point fixed grid crosses
rate loss {0.10, 0.14, 0.16, 0.18, 0.20}, contact-end loss
{0.02, 0.03, 0.04, 0.0475, 0.05}, and additional ground setup
{0, 2, 3, 4} seconds. This includes the exact RACS-U high-stress margin.
Rank by mean on-time fraction among all offered requests on 16 new
development workloads at high stress, then by less booked time, then grid
order. No held-out workloads or execution outcomes enter tuning. The winner,
fixed_051 (16%, 4%, 4 seconds), delivered 77.01% on development.

The manifest records the cap and chosen margins before generating 24 new
held-out workloads. Each workload and stress level uses 500 common draws.
All three methods use the same draws on any contact they both book. Pointwise
95% intervals resample paired workloads 10,000 times within the four strata.
The unit of analysis is the workload, not each uncertainty draw. Low and
moderate stress are frozen-margin transfer checks, not retuned comparisons.

## Held-out results

| Stress | Tuned fixed on time | RACS-U on time | Paired RACS-U minus fixed (pp; 95% interval) | RACS-U wins/ties/losses |
| --- | ---: | ---: | --- | --- |
| Low | 76.72% | 82.15% | +5.44 [4.81, 6.06] | 24/0/0 |
| Moderate | 76.72% | 80.51% | +3.79 [3.11, 4.51] | 24/0/0 |
| High | 76.15% | 75.68% | -0.46 [-1.07, 0.09] | 14/0/10 |

At high stress, RACS-U booked 1929.58 link-seconds per workload and tuned
fixed booked 1929.88 (shared mean cap 2018.25); unused usable capacity was
23.94 versus 22.55 GB respectively. The 14 wins range from +0.29 to +1.82
points, while the 10 losses range from -4.74 to -0.70 points. Zero lies
inside the paired interval; this does not demonstrate either superiority or
equivalence. RACS-U delivers 8.75 points more than untuned padding on the new
high-stress workloads; its advantage does not persist against tuned fixed.
At low and moderate stress RACS-U beats untuned padding on 18 and 12
workloads, respectively, with no ties.

## Files and replay

- `frozen_protocol.json`: split and caps, high-stress tuning winner, stress
  parameters, seed, dependency versions and source checksums.
- `development_grid_summary.csv`, `development_workloads.csv`: all grid
  candidates and development scores with the common cap.
- `held_out_workloads.csv`: paired delivery and resource values, including
  the untuned fixed reference.
- `held_out_summary.csv`: workload-average estimates and paired intervals.
  Win/tie/loss columns always refer to delivery, not to the resource metric.
- `held_out_pairs.csv`: every win, tie or loss versus the tuned fixed
  reserve, indexed by workload and stress.

From `Reliability_Pilot`, run `python -m unittest test_matched_booking_budget`
and then `python run_matched_booking_budget.py --workers 4 --out matched_booking_budget_replay`.
The destination must not exist. No external data is needed.
