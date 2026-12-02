# Deterministic scheduler experiments

Run commands from the repository root after installing the requirements. Runtimes depend on hardware and on the solver build.

## Plot saved results

```sh
mkdir -p replay/figures
python scripts/plot_matched_results.py --output replay/figures
python scripts/generate_full_track_figures.py --results results/journal_validation/overlay/full_track_regime_summary.csv --output replay/figures
python scripts/plot_relay_opportunities.py results/consistent_contacts/summary.csv replay/figures/relay_necessity.pdf
```

## Ground-station and batch-solver overlay

Set `ORIGINAL` to the path to `Scenario_S1_Sats20_M500_T0.5d_dist0.json` from [EOS-Bench](https://github.com/Ethan19YQ/EOS-Bench). Verify its SHA-256 against the `twenty` entry in `results/consistent_contacts/manifest.json`.

```sh
mkdir -p replay/overlay
python scripts/adapt_eos_bench_scenario.py --source "$ORIGINAL" --output replay/overlay/eos_s1_overlay.json
python scripts/audit_overlay_milp.py replay/overlay/eos_s1_overlay.json parameters/full_track_physics.json results/journal_validation/overlay/full_track_regime_summary.csv replay/overlay_audit
python scripts/run_full_track_regime_sweep.py --dataset-dir replay/overlay --output-dir replay/station_sweep
python scripts/run_batch_size_sweep.py --dataset-dir replay/overlay --output replay/station_sweep/batch_size_summary.csv
```

The audit compares replayed delivery, priority and priority-10 completion with the archived batch runs. It is not an independent timing measurement or a claim of global optimality.

## Legacy DataPort comparison

Set `DATAPORT_JSON_DIR` to the directory containing the nine JSON files from [IEEE DataPort](https://doi.org/10.21227/c3kh-z747). Verify the input hashes in `results/reviewer_revision/data_audit.json` before running.

```sh
python scripts/run_matched_evaluation.py --dataset-dir "$DATAPORT_JSON_DIR" --output-dir replay/legacy
python scripts/check_restricted_plan_optimum.py --dataset-dir "$DATAPORT_JSON_DIR" --output-dir replay/legacy
```

See the protocols under `results/` for calibration, stress sweeps, and the separate 24-file EOS-Bench transfer check. The two-source geometry study uses different contacts and must not be pooled with these results.
