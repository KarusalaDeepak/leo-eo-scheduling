# Restricted contact-option MILP

`scripts/independent_contact_milp.py` builds direct and one-hop schedules from
the input observation, downlink, and inter-satellite contact tables. It does
not select from RACS-generated plans. SciPy/HiGHS then maximizes delivered
priority, breaks ties by completed-request count, and finally prefers fewer
relays. This is an independent **restricted-option** comparator, not a proof of
global optimality for every possible schedule.

The model supports one image tile per request and one complete ground contact
per image. It reserves the whole downlink window, permits at most one relay,
and tests only the earliest and latest integer-second capture and relay start
times. It enforces exclusive satellite, ground-station and ISL use plus
cumulative onboard-storage limits. It does not include split downlinks,
intermediate start times, or the separate energy and camera-separation
sensitivity screens. An `optimal` solver status applies only to its enumerated
options.

The paper's Profile A and Profile B come from **the same** 20-satellite
EOS-Bench source, reconstructed by two contact-generation scripts. Both
contain eight modeled receiver sites. They are not independent constellations
and are not the one-receiver relay-necessity configuration. The source JSON is
provider-hosted and is not redistributed here. See `docs/contact_geometry.md`
for its filename, provenance, and input checks.

After obtaining the 3-satellite and 20-satellite source JSONs, run from the
repository root:

```sh
mkdir -p replay/contact_b
python scripts/run_consistent_contacts.py /path/to/three-source.json \
  /path/to/twenty-source.json --out replay/contact_summary \
  --contacts replay/contact_a
python scripts/build_geometry_replication.py /path/to/twenty-source.json \
  replay/contact_b/geometry.json
python scripts/independent_contact_milp.py \
  --dataset-dir replay/contact_a/twenty --output-dir replay/milp_a \
  --time-limit 60
python scripts/independent_contact_milp.py \
  --dataset-dir replay/contact_a/twenty --output-dir replay/milp_a_first25 \
  --max-requests 25 --time-limit 60
python scripts/independent_contact_milp.py \
  --dataset-dir replay/contact_b --output-dir replay/milp_b \
  --time-limit 60
python -m pytest -q tests/test_independent_contact_milp.py
```

Each run writes `independent_milp_comparison.csv`, selected schedules, and a
protocol file. Report the `end_to_end_runtime_seconds` and
`solver_runtime_seconds` separately. Timings vary with hardware and are not
part of the optimality claim.
