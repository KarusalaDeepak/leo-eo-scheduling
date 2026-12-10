# Literature-Inspired Baseline Evaluation

## Scope

These experiments adapt mechanisms from related satellite scheduling work to
the repository's simulator. They are not faithful reimplementations of Lowe
et al.'s Contact Graph Scheduling (CGS), Levinson et al.'s Data Cycles MILP, or
Chi et al.'s rolling-horizon robust scheduler. The published methods have
different algorithms, objectives, and system models. The adaptations are useful
for controlled comparisons on the available inputs, but their scores must not
be reported as results for the cited papers' systems.

## A. Capture-First Then Contact Routing

`scripts/run_capture_first_routing_comparison.py` commits the earliest eligible
capture before looking for a complete delivery route. It then checks direct or
one-hop relay routing and may split ground delivery across contacts. Failed
routing does not undo a capture; the retained image consumes storage and counts
as captured-but-undelivered. RACS and earliest-finish instead require a complete
feasible capture-and-delivery plan before accepting a request.

The comparison uses the archived 20-satellite common geometry, one receiver, 100
single-tile tasks, shared passes, and identical contact and resource limits.
Original and modified release profiles are tested at 0.01, 1, and 3 GB per task.
These six rows reuse the same geometry and request families. They are not six
independent constellation trials, so the results are descriptive and no
population-level significance claim is made.

| Profile | Payload GB | RACS completed / priority | Earliest completed / priority | Capture-first completed / priority | Captures left undelivered |
|---|---:|---:|---:|---:|---:|
| Original | 0.01 | 98 / 560 | 98 / 560 | 94 / 531 | 6 |
| Original | 1 | 98 / 560 | 98 / 560 | 94 / 531 | 6 |
| Original | 3 | 96 / 549 | 96 / 549 | 92 / 524 | 8 |
| Modified | 0.01 | 89 / 502 | 89 / 502 | 86 / 478 | 5 |
| Modified | 1 | 89 / 502 | 89 / 502 | 86 / 478 | 5 |
| Modified | 3 | 88 / 496 | 88 / 496 | 85 / 476 | 6 |

RACS and earliest-finish tie on completion and delivered priority in all six
conditions. Capture-first completes three or four fewer tasks and leaves five to
eight committed captures without delivery. It uses 41--47 relay requests,
compared with 9--10 for RACS and 12--15 for earliest-finish. This tests the risk
of decoupling capture from route feasibility. It does not show that the
published CGS performs worse; CGS integrates pickup and delivery.

## B and C. Reservation Comparators

`reservation/run_literature_reservation_comparison.py` evaluates the following
methods on the same 24 held-out workload profiles and paired uncertainty draws:

- **No reserve:** nominal rate and contact interval, with no extra uncertainty
  allowance.
- **Nominal-rate MILP adaptation:** full 40- or 80-request binary optimization
  of nominal delivered priority under storage, resource-conflict and shared
  link-time-cap constraints. It uses a fixed candidate pool and zero uncertainty
  margins. The candidates are generated against an initially empty ledger, so
  they are not identical to candidates constructed by sequential methods as
  bookings accumulate. It is not Levinson et al.'s Data Cycles MILP.
- **Rate-only reserve:** same sequential fewest-relays selector, with only a
  rate backoff. Its 20% rate reduction was selected from a preregistered grid on
  development workloads; extra setup and contact-end padding are zero. It does
  not include Chi et al.'s conditional error model, rolling horizon, or
  feedback.
- **Tuned fixed reserve:** 16% rate reduction, 4% contact-end trim and 4 s extra
  ground setup, selected on separate development workloads.
- **RACS-U:** 95th-percentile allowances for setup, rate and contact-end changes.

Every method is evaluated at the same maximum link-time caps. This matches the
resource ceiling, not necessarily the time each method actually books. There
are 500 keyed perturbation trials per held-out workload and stress level; the
same trial keys are shared across methods. Confidence intervals are pointwise
95% paired percentile bootstrap intervals over workloads (10,000 resamples,
stratified by workload group). The intervals are not adjusted for multiple
comparisons. W/T/L counts compare the workload-level on-time fractions and do
not count individual Monte Carlo draws as independent samples.

| Stress | Comparator | RACS-U % | Comparator % | RACS-U minus comparator (pp), paired 95% CI | W/T/L |
|---|---|---:|---:|---:|---:|
| Low | Tuned fixed | 82.15 | 76.72 | +5.44 [4.81, 6.06] | 24/0/0 |
| Low | No reserve | 82.15 | 54.46 | +27.69 [26.72, 28.72] | 24/0/0 |
| Low | Nominal MILP adaptation | 82.15 | 51.14 | +31.01 [29.62, 32.29] | 24/0/0 |
| Low | Rate-only reserve | 82.15 | 75.62 | +6.54 [5.81, 7.27] | 24/0/0 |
| Moderate | Tuned fixed | 80.51 | 76.72 | +3.79 [3.11, 4.51] | 24/0/0 |
| Moderate | No reserve | 80.51 | 45.12 | +35.38 [34.23, 36.53] | 24/0/0 |
| Moderate | Nominal MILP adaptation | 80.51 | 41.88 | +38.62 [37.23, 39.91] | 24/0/0 |
| Moderate | Rate-only reserve | 80.51 | 67.70 | +12.80 [11.97, 13.69] | 24/0/0 |
| High | Tuned fixed | 75.68 | 76.15 | -0.46 [-1.07, 0.09] | 14/0/10 |
| High | No reserve | 75.68 | 40.51 | +35.17 [33.87, 36.42] | 24/0/0 |
| High | Nominal MILP adaptation | 75.68 | 36.89 | +38.79 [37.36, 40.21] | 24/0/0 |
| High | Rate-only reserve | 75.68 | 59.72 | +15.97 [15.05, 16.86] | 24/0/0 |

At high stress, RACS-U's mean is 0.46 percentage points below the tuned fixed
reserve. The interval includes zero, with 14 workload wins and 10 losses, so
the data establish neither superiority nor equivalence. RACS-U is higher than
the specific no-reserve, nominal-MILP and rate-only adaptations in these
simulations. The nominal MILP maximizes nominal priority rather than uncertain
on-time coverage and uses a different candidate-generation procedure. Its
large coverage difference must therefore not be attributed solely to its lack
of a reserve, or generalized to Levinson et al.'s published solver.

## Fresh Verification

The fresh routing output is in
`results/literature_routing/verification_run_2026_12_09/`; the fresh reservation
output is in `results/literature_reservations/verification_run_2026_12_09/`.
The exact geometry hash and source/data fingerprints are in each run manifest.
The source geometry and external benchmark files are not included in this
public repository. The reservation workloads are synthetic and generated by the
runner.

Focused tests passed: 23 routing tests and 7 reservation-baseline tests. To
reproduce, use the commands in `literature_routing.md` and
`literature_reservations.md`. Full methods, assumptions and limitations are in
those files.
