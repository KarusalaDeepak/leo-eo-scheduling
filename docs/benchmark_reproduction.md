# Deterministic scheduler experiments

Run commands from the repository root after installing the requirements. Save new results under `replay/`. Runtimes depend on hardware and solver build; the paper's recorded times are not acceptance criteria for a replay.

## Plot saved results

```sh
mkdir -p replay/figures
python scripts/plot_matched_results.py --output replay/figures
python scripts/generate_full_track_figures.py --results results/journal_validation/overlay/full_track_regime_summary.csv --output replay/figures
python scripts/plot_relay_opportunities.py results/consistent_contacts/summary.csv replay/figures/relay_necessity.pdf
```

The first command writes Fig. 8 as both PDF and PNG. The second writes one PDF for each of Figs. 2–5 (their filenames start at `figure1_`). The last writes Fig. 6. None requires an external dataset.

## Ground-station and batch-solver overlay

Set `ORIGINAL` to the path to the [20-satellite EOS-Bench demo scenario](contact_geometry.md#common-geometry-and-relay-experiments). Verify its SHA-256 against the `twenty` entry in `results/consistent_contacts/manifest.json`.

```sh
ORIGINAL='/path/to/Scenario_S1_Sats20_M500_T0.5d_dist0.json'
shasum -a 256 "$ORIGINAL"   # On Linux, sha256sum "$ORIGINAL" also works.
mkdir -p replay/overlay
python scripts/adapt_eos_bench_scenario.py --source "$ORIGINAL" --output replay/overlay/eos_s1_overlay.json
python scripts/audit_overlay_milp.py replay/overlay/eos_s1_overlay.json parameters/full_track_physics.json results/journal_validation/overlay/full_track_regime_summary.csv replay/overlay_audit
python scripts/run_full_track_regime_sweep.py --dataset-dir replay/overlay --output-dir replay/station_sweep
python scripts/run_batch_size_sweep.py --dataset-dir replay/overlay --output replay/station_sweep/batch_size_summary.csv
python scripts/run_ordering_ablation.py --dataset-dir replay/overlay --output-dir replay/ordering
```

The audit compares delivery, priority, and priority-10 completion against all 48 archived batch runs. It is not a timing replication or a claim of global optimality. The sweep produces `replay/station_sweep/full_track_regime_summary.csv`. Compare delivery fields, excluding timing, with `results/journal_validation/overlay/full_track_regime_summary.csv`. The separate batch-size file records block size, delivered priority, and solver time. To reconstruct Table 4 with the paper's original timing data, pass the archived timed results to the table builder:

```sh
mkdir -p replay/tables
python scripts/build_full_track_table.py --results results/journal_timing/full_track_regime_summary.csv --output replay/tables/table4.tex
```

## Legacy DataPort comparison

Set `DATAPORT_JSON_DIR` to the directory containing the nine JSON files from [IEEE DataPort](https://doi.org/10.21227/c3kh-z747). Verify the input hashes in `results/reviewer_revision/data_audit.json` before running.

```sh
DATAPORT_JSON_DIR='/path/to/dataport-jsons'
python scripts/run_matched_evaluation.py --dataset-dir "$DATAPORT_JSON_DIR" --output-dir replay/legacy
python scripts/check_restricted_plan_optimum.py --dataset-dir "$DATAPORT_JSON_DIR" --output-dir replay/legacy
python scripts/run_weight_calibration.py --dataset-dir "$DATAPORT_JSON_DIR" --output-dir replay/weight_calibration
python scripts/run_camera_ready_diagnostics.py --dataset-dir "$DATAPORT_JSON_DIR" --milp-csv replay/legacy/restricted_plan_optimum.csv --output-dir replay/benchmark_diagnostics
```

For Table 14, use `comparison_summary.csv` and the held-out weight-calibration `summary.csv`. For Table 15, check the diagnostic JSON/CSVs and `restricted_plan_optimum.csv`. The diagnostic uses the archived cross-fitted score configurations by default; it does not tune on the test scenario. Compare against the saved files under `results/reviewer_revision/`, `results/weight_calibration/`, and `results/camera_ready_diagnostics/`.

To also repeat the appendix's nested score/forest robustness and 24-file EOS-Bench transfer analyses, set `EOS_ROOT` to a local folder containing the pinned checkout in `repo/`, the four original archives in `archives/`, the unpacked JSON subsets in `extracted/`, and the revision metadata in `hf_dataset_api.json`. The [frozen protocol](../parameters/eos_bench_transfer_protocol.json) specifies the checkout commit, Hugging Face revision, archive hashes, and subset names. The audit verifies these inputs and rejects a different revision. This is distinct from the two-source relay experiment.

```sh
python scripts/run_parameter_robustness.py --dataset-dir "$DATAPORT_JSON_DIR" --output-dir replay/parameter_robustness
python scripts/run_eos_bench_transfer_audit.py --eos-root "$EOS_ROOT" --output-dir replay/eos_bench_transfer
```
