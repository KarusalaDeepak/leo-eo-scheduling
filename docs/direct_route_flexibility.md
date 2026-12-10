# Direct-route opportunity audit

This diagnostic quantifies one limited aspect of delivery flexibility for the
one-tile geometry workloads. For each request, it counts distinct pairs of an
eligible capture window and a direct satellite-to-ground window that can
complete the image by its deadline under the stated booking rule. It counts
opportunities for one request in isolation. It does not enumerate all start
times, split deliveries, relay paths, or schedules with competing requests.

## Reproduction

Obtain the same EOS-Bench source scenarios described in the manuscript and
results/consistent_contacts/manifest.json. The scenario inputs are not
redistributed in this repository. Generate the common-geometry contact files,
then count the direct opportunities:

    python scripts/run_consistent_contacts.py \
      /path/to/three-satellite-source.json \
      /path/to/twenty-satellite-source.json \
      --out /tmp/route-opportunity-build \
      --contacts /tmp/route-opportunity-contacts

    python scripts/audit_direct_route_flexibility.py \
      --three /tmp/route-opportunity-contacts/three/geometry.json \
      --twenty /tmp/route-opportunity-contacts/twenty/geometry.json \
      --physics parameters/full_track_physics.json \
      --output results/route_flexibility

The first command uses the common 10-second contact grid. The audit applies
the same one-station selection and original/modified release profiles as the
relay study. It writes per-request records and a compact summary. The
direct_feasible_requests count should match the individual direct ceiling in
the relay table.

## Archived result

| Geometry | Profile | Booking | Direct-feasible requests | With multiple direct pairs | Median pairs among feasible | Maximum |
|---|---|---:|---:|---:|---:|---:|
| 3 satellites | Original | Whole pass | 100 | 100 | 88.5 | 179 |
| 3 satellites | Original | Shared pass | 100 | 100 | 88.5 | 179 |
| 3 satellites | Modified | Whole pass | 90 | 90 | 88.5 | 179 |
| 3 satellites | Modified | Shared pass | 90 | 90 | 88.5 | 179 |
| 20 satellites | Original | Whole pass | 90 | 77 | 5.0 | 25 |
| 20 satellites | Original | Shared pass | 90 | 77 | 5.0 | 29 |
| 20 satellites | Modified | Whole pass | 82 | 69 | 5.0 | 25 |
| 20 satellites | Modified | Shared pass | 82 | 69 | 5.0 | 25 |

The three-satellite input spans seven days and the twenty-satellite input
spans twelve hours. Their raw opportunity counts are therefore not a
constellation-size comparison. Several isolated alternatives can also
overlap in time, so the count is not a measure of simultaneous capacity or
joint schedulability.
