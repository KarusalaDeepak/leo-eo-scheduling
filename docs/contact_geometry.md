# Common-geometry and relay experiments

Obtain `Sats3_M100_T7d_cities_01.json` and `Scenario_S1_Sats20_M500_T0.5d_dist0.json` from [EOS-Bench](https://github.com/Ethan19YQ/EOS-Bench), set `THREE` and `TWENTY` to their paths, and verify their SHA-256 fingerprints in `results/consistent_contacts/manifest.json`. Rebuilt scenarios contain source-derived records and should not be redistributed.

## Booking and selector comparisons

Run from the repository root:

```sh
python scripts/run_consistent_contacts.py "$THREE" "$TWENTY" --step-seconds 10 --contacts replay/contacts --out replay/geometry
python scripts/run_delivery_sweep.py --contacts replay/contacts --out replay/geometry/sweep
python scripts/summarize_delivery_sweep.py --results replay/geometry/sweep/delivery_sweep.csv --out replay/geometry
python scripts/check_relay_comparison.py replay/geometry
python scripts/run_relay_first_comparison.py --contacts replay/contacts --results replay/geometry
python scripts/report_relay_first.py replay/geometry replay/geometry/relay_first_rows.tex
```

The first command rebuilds capture, ground and relay windows from the same orbital model. The sweep varies payload, booking rule and setup time. The fewest-relays comparator first minimizes relay transfers within a feasible plan and then minimizes delivery time. It has its own reservation ledger and does not minimize relay use globally. Its comparison matches 96 one-receiver settings with relays enabled.

In the output, `used_relay` indicates actual relay use. `needed_and_used` means the image was delivered by a relay and no direct delivery fit before the deadline when tested alone. The direct ceiling is an upper bound without competition for contacts, not the result of a joint non-relay schedule. The ceiling in the reference experiment applies only to the 0.01-GB image payload. `executed_relays.jsonl` reports the selected routes and their times in seconds since the scenario starts. These request-level outputs stay local.

## Sampling grid and camera angle

```sh
python scripts/run_consistent_contacts.py "$THREE" "$TWENTY" --step-seconds 1 --out replay/geometry/one_second_grid
python scripts/compare_grids_and_selectors.py replay/geometry
python scripts/run_fov_sensitivity.py "$THREE" "$TWENTY" --step-seconds 10 --reference replay/geometry --out replay/fov/grid10
python scripts/run_fov_sensitivity.py "$THREE" "$TWENTY" --step-seconds 1 --reference replay/geometry/one_second_grid --out replay/fov/grid1
python scripts/report_fov_sensitivity.py replay/fov/grid10 replay/fov/grid1 replay/fov/fov_sensitivity_rows.tex
```

A one-second grid changes the orbital sampling step, not the ten-second setup time. The camera angle is the full cone width, rather than the maximum off-nadir angle. The angle sweep checks that communication-window hashes stay the same as the camera cone changes and checks the reference 45-degree results against the earlier run on the same grid.
