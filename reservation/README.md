# RACS-U contact reservation

RACS-U adjusts booking time and capacity for synthetic variations in setup time, link rate and contact end time. The matched-budget study tunes the fixed reserve on development workloads, then compares it with RACS-U using the same booking caps and held-out workloads. Neither experiment uses third-party inputs.

From the repository root, with requirements installed:

```sh
python -m unittest discover -s reservation -q
python reservation/run_reserve_sensitivity.py --out replay/reserve_sensitivity
python reservation/run_matched_booking_budget.py --workers 4 --out replay/matched_booking_budget
```

Use new output paths. The `results/` subdirectory contains archived results with their original run identifiers, workload splits and frozen protocols. Historical protocol hashes refer to the original replication archive before the source tree was reorganized; the reservation logic is unchanged.
