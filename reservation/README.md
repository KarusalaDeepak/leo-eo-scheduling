# RACS-U contact reservation

RACS-U adjusts booking time and capacity for synthetic variations in setup time, link rate and contact end time. The matched-budget study tunes the fixed reserve on development workloads, then compares it with RACS-U using the same booking caps and held-out workloads. Neither experiment uses third-party inputs.

From the repository root, with requirements installed:

```sh
python -m unittest discover -s reservation -q
python reservation/run_reserve_sensitivity.py --out replay/reserve_sensitivity
python reservation/run_matched_booking_budget.py --workers 4 --out replay/matched_booking_budget
```

Use new output paths. The `results/` subdirectory contains archived results with their original run identifiers, workload splits and frozen protocols. Historical protocol hashes refer to the original replication archive before the source tree was reorganized; the reservation logic is unchanged.

## Check the paper tables

| Manuscript item | New output | Saved reference |
| --- | --- | --- |
| Tables 11–12: on-time delivery and booking cost | `replay/reserve_sensitivity/test_estimates.csv` and `paired_test_differences.csv` | [Reserve sensitivity estimates](results/reserve_sensitivity_v1/test_estimates.csv) and [paired differences](results/reserve_sensitivity_v1/paired_test_differences.csv) |
| Table 13: equal-budget comparison | `replay/matched_booking_budget/held_out_summary.csv` and `held_out_pairs.csv` | [Held-out summary](results/matched_booking_budget_v1/held_out_summary.csv) and [per-workload pairs](results/matched_booking_budget_v1/held_out_pairs.csv) |

For Tables 11–12, filter the estimates to `mode=shared` and `selector=fewest_relays`. For on-time delivery among all offered requests, use `metric=on_time_fraction`: at high stress, the untuned `fixed` and `q95` rows are 69.05% and 79.01%. The booking-cost metrics in Table 12 use the same subset and `level=high`. `reserved_s_per_delivery` divides total booked time by expected on-time deliveries; it is not a percentage or link utilization.

For Table 13, select `comparator=tuned_fixed` and `metric=on_time_fraction` in `held_out_summary.csv`. At high stress, RACS-U delivered 75.68% on time versus 76.15% for the tuned fixed reserve. The paired interval crosses zero. Do not compare these numbers directly with Tables 11–12: the tuned comparator, booking caps, and workload design differ. The CSV stores success rates as fractions; multiply by 100 for percentages, or multiply rate differences by 100 for percentage points.

The [reserve sensitivity manifest](results/reserve_sensitivity_v1/manifest.json) records the chosen quantile. The [equal-budget protocol](results/matched_booking_budget_v1/frozen_protocol.json) records the fixed reserve chosen on development workloads, synthetic stress parameters, seeds, and held-out workloads. The synthetic draws do not validate operational uncertainty.
