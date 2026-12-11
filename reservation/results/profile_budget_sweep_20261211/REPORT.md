# Profile-informed fixed reserves and reserved-contact-time sweep

This test addresses whether the quantile formula helps beyond giving a fixed-reserve comparator the same declared stress level. The selector is fewest relays then earliest finish, and all policies use the same candidate generator, request order, physical feasibility checks, contacts, and keyed 500-draw execution replay. The independent observation is one workload, not one draw. The 16 development and 24 held-out workloads use the four density/contact strata from the earlier matched-budget study.

The fixed-reserve grid was specified before held-out evaluation. It contains no reserve, the original padding, three quantile-equivalent margins at each declared stress level, and the previously selected high-stress fixed margin. At each booking cap, one fixed policy is selected for each declared stress level and one is selected across all levels. Development selection maximizes on-time deliveries among offered requests, then minimizes booked link-seconds. RACS-U retains its existing 95th-percentile rule. Every comparison uses the same maximum booked-link-time cap, but actual bookings may differ.

The reference caps, derived only from prior development workloads, are 1700, 1169, 2782, and 2422 link-seconds for 40-regular, 40-sparse, 80-regular, and 80-sparse strata. The three tested limits are 0.75x, 1.00x, and 1.25x these values. The cap is enforced before plan selection. Paired 95% percentile-bootstrap intervals resample the 24 workloads within strata 10,000 times.

## Held-out results

| Cap | Stress | RACS-U on time | Profile-tuned fixed on time | Delta (pp), 95% paired interval | RACS-U W/T/L |
| --- | --- | ---: | ---: | --- | --- |
| 0.75x | Low | 69.09% | 69.09% | 0.00 [-0.47, +0.53] | 19/1/4 |
| 0.75x | Moderate | 66.41% | 66.41% | 0.00 [0.00, 0.00] | 0/24/0 |
| 0.75x | High | 61.44% | 61.21% | +0.23 [-0.66, +1.13] | 14/0/10 |
| 1.00x | Low | 82.15% | 81.98% | +0.18 [-0.08, +0.44] | 4/0/20 |
| 1.00x | Moderate | 80.51% | 80.51% | 0.00 [0.00, 0.00] | 0/24/0 |
| 1.00x | High | 75.68% | 76.15% | -0.46 [-1.07, +0.08] | 14/0/10 |
| 1.25x | Low | 83.56% | 83.56% | 0.00 [0.00, 0.00] | 0/24/0 |
| 1.25x | Moderate | 81.96% | 81.96% | 0.00 [0.00, 0.00] | 0/24/0 |
| 1.25x | High | 78.49% | 78.65% | -0.16 [-0.47, +0.13] | 14/0/10 |

At the reference cap, RACS-U booked 1,879, 1,910, and 1,930 mean link-seconds at low, moderate, and high stress. The corresponding profile-tuned fixed policies booked 1,879, 1,910, and 1,930 after rounding. Thus there is no evidence here that quantile reserves outperform a fixed lookup policy supplied with the same stress label. By contrast, a *single pooled* fixed policy falls behind RACS-U at low and moderate stress; that is evidence for using stress information, not necessarily for the quantile formula.

The compact grid includes exact quantile-equivalent fixed margins. Therefore some ties are expected by design, and the comparison tests whether the formula is better than a tuned lookup rule, not whether it produces different schedules by construction. The 0.75x low-stress average tie hides individual gains and losses; consult `held_out_workloads.csv` before interpreting a mean alone.

`frozen_protocol.json` records the development-only choices before held-out execution. `development_grid.csv`, `held_out_workloads.csv`, and `paired_summary.csv` contain the observations. `delivery_vs_budget.pdf` visualizes the primary result. The uncertainty and booking model are synthetic; no operational reliability guarantee follows.
