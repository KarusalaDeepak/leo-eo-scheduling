# Common-geometry and relay experiments

Obtain the two original EOS-Bench inputs:

- `Sats3_M100_T7d_cities_01.json` is inside [`output_re_s3.7z` at the pinned dataset revision](https://huggingface.co/datasets/Ethan19YQ/EOS-Bench/blob/ea7d9371afac3edefee7d290381ef2a6341fb470/output_re_s3.7z).
- [`Scenario_S1_Sats20_M500_T0.5d_dist0.json`](https://github.com/Ethan19YQ/EOS-Bench/blob/ee282656e8b2f6fd0d3cf84677b40966e2780ef3/docs/Scenario_S1_Sats20_M500_T0.5d_dist0.json) is the demo scenario in the pinned EOS-Bench repository. Use the raw JSON download.

Replace `/path/to` below with the input directory. Verify the SHA-256 fingerprints in `results/consistent_contacts/manifest.json`. Rebuilt scenarios contain source-derived records and should not be redistributed.

## Booking and selector comparisons

Run from the repository root:

```sh
THREE='/path/to/Sats3_M100_T7d_cities_01.json'
TWENTY='/path/to/Scenario_S1_Sats20_M500_T0.5d_dist0.json'
shasum -a 256 "$THREE" "$TWENTY"   # Compare with source_sha256 in the manifest.
python scripts/run_consistent_contacts.py "$THREE" "$TWENTY" --step-seconds 10 --contacts replay/contacts --out replay/geometry
python scripts/run_delivery_sweep.py --contacts replay/contacts --out replay/geometry/sweep
python scripts/summarize_delivery_sweep.py --results replay/geometry/sweep/delivery_sweep.csv --out replay/geometry
python scripts/check_relay_comparison.py replay/geometry
python scripts/run_relay_first_comparison.py --contacts replay/contacts --results replay/geometry
python scripts/report_relay_first.py replay/geometry replay/geometry/relay_first_rows.tex
```

The first command rebuilds capture, ground and relay windows from the same orbital model. The sweep varies payload, booking rule and setup time. The fewest-relays comparator first minimizes relay transfers within a feasible plan and then minimizes delivery time. It has its own reservation ledger and does not minimize relay use globally. Its comparison matches 96 one-receiver settings with relays enabled.

In the output, `used_relay` indicates actual relay use. `needed_and_used` means the image was delivered by a relay and no direct delivery fit before the deadline when tested alone. The direct ceiling is an upper bound without competition for contacts, not the result of a joint non-relay schedule. The ceiling in the reference experiment applies only to the 0.01-GB image payload. `executed_relays.jsonl` reports the selected routes and their times in seconds since the scenario starts. These request-level outputs stay local.

Use these outputs for the paper:

| Manuscript item | Generated file in `replay/geometry/` |
| --- | --- |
| Table 5 and Fig. 6 (reference settings) | `summary.csv`; `request_audit.csv` and `paired_request_changes.csv` for the underlying request counts |
| Tables 7–8 (setup and payload sweeps) | `guard_rows.tex`, `sweep_rows.tex`; full sweep in `sweep/delivery_sweep.csv` |
| Tables 9–10 (matched selectors) | `relay_first_summary.csv` for win/tie/loss counts; `relay_first_pairs.csv` for individual settings and swaps |

The saved `results/consistent_contacts/summary.csv` and `relay_first_summary.csv` are reference checks. In Table 5's 20-satellite shared-pass case, compare 90 to 98 completed requests for the original release profile and 82 to 89 for the modified profile. The independent angle spot check is part of the paper's contact-audit supplement, not a separate command in this repository.

## Sampling grid and camera angle

```sh
python scripts/run_consistent_contacts.py "$THREE" "$TWENTY" --step-seconds 1 --out replay/geometry/one_second_grid
python scripts/compare_grids_and_selectors.py replay/geometry
python scripts/run_fov_sensitivity.py "$THREE" "$TWENTY" --step-seconds 10 --reference replay/geometry --out replay/fov/grid10
python scripts/run_fov_sensitivity.py "$THREE" "$TWENTY" --step-seconds 1 --reference replay/geometry/one_second_grid --out replay/fov/grid1
python scripts/report_fov_sensitivity.py replay/fov/grid10 replay/fov/grid1 replay/fov/fov_sensitivity_rows.tex
```

A one-second grid changes the orbital sampling step, not the ten-second setup time. The camera angle is the full cone width, rather than the maximum off-nadir angle. The angle sweep checks that communication-window hashes stay the same as the camera cone changes and checks the reference 45-degree results against the earlier run on the same grid.

The final command writes the rows for Table 6. `replay/fov/grid10/paired_schedules.csv` and the corresponding one-second file contain the per-setting counts. In the 20-satellite RACS shared-pass rows at 60 degrees, three images in the original profile and two in the modified profile still require a relay on both grids.
