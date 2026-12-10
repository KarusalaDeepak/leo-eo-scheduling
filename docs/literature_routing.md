# Capture-first + contact routing comparison

## Interpretation

Baseline A is **generic capture-first + contact routing**, inspired only by
scheduled-contact, store-and-forward DTN routing. It is not an implementation,
reproduction, or benchmark of Lowe's CGS, nor an exact implementation of CGR or
SABR. Lowe et al. coordinate pickup and delivery: downstream delivery routes
inform pickup assignment. Their CGS must not be characterized as capture-first.
Their separately named "First" scheme is also not reproduced here, since this
comparison retains the local RACS capture/resource/buffer checks. See the primary
paper's abstract, Section 1.4 and Section 5.1, read for this distinction:
[Lowe et al., Ad Hoc Networks 151 (2023), 103289](https://strathprints.strath.ac.uk/86667/7/Lowe_etal_AHN_2023_A_delay_tolerant_network_approach_to_satellite_pickup_and_delivery_scheduling.pdf),
[DOI](https://doi.org/10.1016/j.adhoc.2023.103289).

## Matched Experiment

The run uses the exact archived `common-geometry-v2` instance, not regenerated
contacts: 20 satellites, 100 single-atom tasks, 10-second contact sampling,
569 observation windows, 342 ground windows and 133 ISL windows before station
selection. Source-derived contacts and request schedules are not exported.

- Archived file SHA-256: `9e5858111430b631f86c3282c604d7551c4b4cce4a44a5a7054f8d91b050a6c6`.
- All-window SHA-256: `c8b70a52323925be51697be6ff89baff698932fff8a54625d79b195b13490bc6`.
- Original source SHA-256: `1ee36edc00612eb2ef1bd67972e064b565cab813c0b6a5448818b118be5a2724`.
- All methods use the same selected receiver (`gs1`), shared passes, 10-second setup per ground fragment, ISL enabled, and payloads of 0.01, 1 and 3 decimal GB per task.
- All use the same lifetime ordering: ascending deadline minus arrival, descending priority, ascending payload, then task ID. This is offline planning, **not FIFO** or causal request-arrival simulation.
- Original uses the as-archived arrivals/deadlines/priorities. Modified uses the existing `transformed(..., urgent_fraction=0.1)` rule: the last ten arrival-sorted requests receive priority at least 10, release halfway from scenario start to original deadline, and deadline no later than 600 seconds after that release.
- Original and modified have identical contacts. Task order is identical across methods within each case; the modified profile changes the order relative to original. Manifest hashes record effective contacts, tasks and order. No deadline-floor clips occurred.
- Rates, storage capacities, plan-wise energy screen, capacity derating (ground 0.80, ISL 0.85), task feasibility and resource model are shared. Configured 20-second slew checking is the existing within-plan screen; this experiment adds neither cross-task slew nor cumulative battery accounting.

## Algorithms

**RACS and earliest:** unchanged `matched_scheduler` candidate generation,
`physics_feasible` filtering and sequential commitment. Up to six greedy
observation/delivery variants are deduplicated. RACS uses the recorded reference
weights; earliest selects minimum completion within that generated pool. Both
commit only complete plans. Existing routing tries direct delivery first, then
the first successful one-relay fallback; it is not an exhaustive earliest-arrival
router.

**Capture-first:** for each request in the same order, find the earliest
resource-free capture interval per supplied observation window. Rank candidates
by capture end, existing satellite reservation duration, satellite ID and start.
Apply capture physics and buffer checks, without reading ground or relay
contacts. The first admissible capture is committed **before** routing. This is
per-request decoupling, not a first phase that schedules all captures globally.
If the first slot in a window is buffer-infeasible, try other window candidates;
delayed capture starts within that same window are not exhaustively searched.

The router then compares direct delivery with routes containing exactly one
complete-payload ISL transfer followed by possibly fragmented ground delivery.
For every supplied first-hop contact, it enumerates **every integer-second start
in every jointly free segment**, not only the first free slot. Starts whose ISL
completion cannot precede the best known ground arrival are safely pruned. A
regression test requires a later ISL start because an earlier one overflows the
receiver's buffer. Route ties prefer fewer relays, then lexicographic transfer
records. Direct delivery does not automatically suppress a faster relay route.

Downstream ground transfers use the earliest jointly free satellite/antenna
segments, splitting payload as necessary and charging setup for every fragment.
The script rejects variable rates or overlapping ground contacts on a satellite;
with uniform-rate, nonoverlapping contacts, earliest free-segment service is an
earliest-arrival downstream construction. This is a bounded integer-time search
for the **fixed capture and current ledger**, not an optimal task assignment,
global scheduler, continuous-time router, arbitrary multi-hop search, or full CGR.
Routing depth and resource rules match RACS; route enumeration differs, so the
comparison does not isolate only capture ranking under an identical plan pool.

All routes reserve the transmitting satellite and ground antenna. ISLs reserve
both satellites and the undirected link. Reservations are half-open intervals;
contacts, releases and deadlines are hard bounds. Storage events aggregate at
equal times and debit transferred data at transfer completion, matching RACS.
The existing completed-plan validator separately checks data readiness at
transmission start.

**Failure handling:** a failed route does not roll back the capture, its imaging
reservation or its positive buffer event. Failed routing trials make no partial
transfer commitments. The retained payload stays onboard indefinitely, including
past its deadline: there is no expiry, deletion, retry or recapture policy. A new
capture is conservatively admitted only if holding its payload without assuming
any future delivery is buffer-feasible alongside already committed work. If no
capture passes, nothing is committed. This can reject captures that a joint
capture/delivery planner could admit; that is an explicit decoupling limitation.

## Measured Results

Each profile has 100 requests. Priority is the **sum of integer request priority
weights for completed requests**, not a percentage or a data-volume measure.

| Profile | GB/task | RACS completed / priority | Earliest completed / priority | Capture-first completed / priority | Capture-first orphans | Retained GB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Original | 0.01 | 98 / 560 | 98 / 560 | 94 / 531 | 6 | 0.06 |
| Modified | 0.01 | 89 / 502 | 89 / 502 | 86 / 478 | 5 | 0.05 |
| Original | 1 | 98 / 560 | 98 / 560 | 94 / 531 | 6 | 6 |
| Modified | 1 | 89 / 502 | 89 / 502 | 86 / 478 | 5 | 5 |
| Original | 3 | 96 / 549 | 96 / 549 | 92 / 524 | 8 | 24 |
| Modified | 3 | 88 / 496 | 88 / 496 | 85 / 476 | 6 | 18 |

At 0.01 GB, the original/modified average completed count is **93.5** for RACS
and earliest, versus **90.0** for capture-first, a difference of 3.5 requests
(3.5 percentage points because each case has 100 requests). Average delivered
priority is 531 versus 504.5. These are descriptive averages of two views of one
workload, not independent replications or significance estimates.

Capture-first retained 100 captures in every original case and 91 in every
modified case. Nine modified requests had no admissible capture. No buffer-blocked
capture occurred in these measured cases; synthetic tests exercise that branch.
Capture-first used 43/41 relay requests at 0.01 and 1 GB (original/modified), and
47/42 at 3 GB. More relay use is consistent with its fixed early captures and
earliest-arrival rather than relay-penalized routing; it is not a CGS comparison.

An **orphan capture** is a committed, feasible observation with no committed
complete delivery route; it contributes zero delivered priority and remains in
the resource and buffer ledger. Here one capture equals one task. `final_buffer_gb`
is total remaining payload over all satellites at the final event and thereafter,
in decimal GB (1 GB = 10^9 bytes); it equals orphan count times GB/task.
`peak_satellite_buffer_gb` is the maximum occupancy of any single satellite at
any event epoch, not the sum of all satellite peaks. Floating residuals around
10^-17 GB in the CSV are zero within the shared 10^-7 GB buffer tolerance.

For joint methods, `captured` counts only committed complete plans and equals
`completed`; failed uncommitted candidate captures are not counted. Capture-first
`buffer_blocked` counts requests with resource/physics-eligible capture candidates
but no buffer-feasible candidate. `capture_unavailable` covers no resource-feasible
capture or all candidates failing capture physics; these counters apply only to
capture-first and are zero placeholders for the joint methods.

## Validation And Reproduction

All 18 cases passed completed-route validation and a full retained-state replay.
The latter independently reconstructs capture-only states, checks observation
contacts/durations/volumes/releases/deadlines and physics, checks all retained
resource intervals for conflicts, matches both ledger components to retained
work, sweeps global storage at every event epoch, and verifies that final storage
equals orphan payload. This is not completed-only validation that ignores
orphan occupancy.

The 23 new synthetic tests cover public-safe provenance, no delivery lookup during capture, irreversible
failure, orphan resource/buffer blocking, safe failed admission, later first-hop
starts, an exhaustive small integer-time oracle, direct versus relay choice,
one-relay scope, setup per fragment, derated rates, deadlines, physics gates,
corrupt state rejection and common ordering. The complete `tests/` suite passed
107 tests using the requested Anaconda Python interpreter.

From the repository root:

```sh
python -m unittest discover -s tests -v
python scripts/run_capture_first_routing_comparison.py \
  --geometry /path/to/archived/consistent_contacts/twenty/geometry.json \
  --volumes .01 1 3 --out results/literature_routing/replay
```

The output directory must be new. Input verification requires the exact archived
file hash in addition to the published source/contact hashes; it fails closed
instead of substituting geometry. All measurement rows are in
`results/literature_routing/run/summary.csv`; provenance and state fingerprints
are in `run/manifest.json`. Public input provenance contains only the canonical
filename, schema, provider description and hashes, never the local input path.
The verification record likewise uses a portable test command without a local
interpreter path. State fingerprints hash in-memory schedules without
exporting those schedules. Timing includes scheduling and validation and is
machine-dependent; exhaustive routing is intentionally slower than the existing
bounded RACS generator. No ISL-off runs or independent geometry audit were added.

`results/literature_routing/verification.json` records final checks and
`checksums.sha256` fingerprints the deliverables. The results directory is ignored
by the repository's existing blanket results rule but exists on disk; no ignore
rule, README, existing scheduler, reservation baseline, manuscript, or preexisting
audit was edited by this work. No commit was made.
