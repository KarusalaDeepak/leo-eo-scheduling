# RACS rescue and contact-graph comparison

## Scope

This experiment compares the six-plan RACS reference, a fail-only RACS rescue
extension, a broad-search RACS ablation, and a local CGS-inspired one-hop
adaptation based on Lowe et al. The adaptation follows the published
pickup-and-delivery decision principle: test pickup opportunities, find an
earliest-arrival delivery route from each, and select a feasible end-to-end
plan. It is not a re-implementation of the published discrete-event CGS
system. An important modeling difference is that this simulator reserves the
full capture duration on the observing satellite, whereas the published
system treats acquisition as a contact event and distributes task messages
through a simulated network. The local model omits task upload,
allows at most one inter-satellite hop, and uses the repository's contact,
storage, setup and radio assumptions.

The 3- and 20-satellite inputs are two archived EOS-Bench-derived geometries.
Each was evaluated at two request profiles and three image volumes (0.01, 1,
and 3 GB), for six deterministic conditions per geometry. These are related
views of the same underlying contact/request scenarios, not 12 independent
deployments. We report descriptive outcomes without significance tests.

## Methods

- **RACS:** Original six capture/delivery templates and fixed weights.
- **RACS-rescue:** Run original RACS first. Only when it finds no feasible plan,
  search pickup opportunities using the same one-route-per-pickup candidate
  builder used by the CGS-inspired selector, then rank those fallback plans with the
  original RACS weights. Existing RACS decisions are not reconsidered.
- **RACS-expanded:** Use the expanded pickup/route candidate list for every
  request and rank it with the RACS score. This is an ablation, not the
  recommended extension.
- **CGS-inspired one-hop selector:** Use the expanded pickup/route candidates for each request and
  select the feasible plan with earliest end-to-end delivery. Request order is
  matched to RACS. All requests in these archived workloads have the same
  release time, so arrival-order and matched-order runs are identical.
- **Capture-first + routing:** Commit capture before checking for a complete
  delivery route. This is a separate decoupling baseline, not CGS.

For every request, all methods use the same availability, deadlines, contacts,
capacity limits, storage limits, one-hop relay bound, and feasibility validator.
The CGS-inspired selector and RACS-expanded use the same feasible pickup/route
candidate set for a request. Their later candidate sets can differ because
earlier choices reserve resources. The original RACS still uses its six
templates; RACS-rescue invokes the expanded candidate builder only on rejection.

## Results

Means below average the six profile/volume conditions for a geometry. Completion
is per 100 offered requests. Priority is the sum of completed requests' priority
points. Relay count is the number of completed requests using a relay. Latency
is averaged over completed requests and measured from request release until
data arrive at ground, not transmission time alone. ISL payload is derived as
relayed-request count multiplied by the condition's one-tile payload. Because
each request has one tile and the model permits at most one relay, this gives
the image volume forwarded over ISLs. It does not measure reserved ISL time,
energy, or total network-resource use. The archived summary does not retain
per-link reservation intervals, so those measures are unavailable. Runtime is
the scheduler-call duration recorded by the archived run; it is machine- and
run-dependent.

| Geometry | Method | Completed (%) | Priority (points) | Relayed requests | ISL payload (GB) | Mean delivery latency (h) | Runtime (ms) |
|---|---|---:|---:|---:|---:|---:|---:|
| 3 satellites | RACS | 95.0 | 568.0 | 0.0 | 0.00 | 22.58 | 166.85 |
| 3 satellites | RACS-rescue | 95.0 | 568.0 | 0.0 | 0.00 | 22.58 | 168.33 |
| 3 satellites | CGS-inspired one-hop selector | 95.0 | 568.0 | 37.0 | 54.61 | 20.34 | 3413.14 |
| 3 satellites | Capture-first + routing | 95.0 | 568.0 | 36.3 | 53.78 | 20.41 | 413.14 |
| 20 satellites | RACS | 93.0 | 528.2 | 9.7 | 13.20 | 5.48 | 54.27 |
| 20 satellites | RACS-rescue | 93.5 | 531.0 | 10.3 | 15.20 | 5.50 | 55.39 |
| 20 satellites | CGS-inspired one-hop selector | 93.5 | 531.0 | 50.8 | 71.00 | 4.31 | 129.63 |
| 20 satellites | Capture-first + routing | 89.5 | 503.0 | 42.8 | 58.64 | 4.85 | 34.63 |

RACS-rescue versus original RACS yields **2 wins, 10 ties and 0 losses** in
completed-request count and delivered priority across the 12 conditions. Both
wins are at 3-GB payloads on the 20-satellite geometry: the original profile
improves from 96 to 98 completions (549 to 560 priority points), and the
modified profile improves from 88 to 89 (496 to 502). The rescue search adds
three and one relay-using requests in those cases. It leaves the six
3-satellite results unchanged and uses no relays there.

The archived search counters show 30 rescue attempts in the three-satellite
cases and 42 in the twenty-satellite cases. The expanded search returned three
feasible complete pickup-to-ground plans, all in the two 3-GB twenty-satellite
conditions, and rescued three requests. The other 69 triggered searches
returned no feasible fallback plan. Mean scheduler-call runtime increased by
1.47 ms in the three-satellite cases (166.85 to 168.33 ms) and 1.12 ms in the
twenty-satellite cases (54.27 to 55.39 ms). These are recorded runtimes from
the archived run, not portable runtime guarantees. The counter records
feasible complete fallback plans returned; it does not count every capture
window examined.

Against the CGS-inspired adaptation, RACS-rescue ties completion and priority in
all 12 cases. It uses fewer relays in every case: the geometry-level mean is
10.3 versus 50.8 relayed requests for 20 satellites, and 0 versus 37 for 3
satellites. It also forwards less image data over ISLs: 15.20 versus 71.00 GB
for 20 satellites and 0 versus 54.61 GB for 3 satellites. This is a data-volume
comparison, not a measurement of reserved link time or energy. The CGS-inspired
selector delivers earlier by 1.19 h on average in the 20-satellite cases and
2.23 h in the 3-satellite cases. Its recorded scheduler-call runtime is also
higher: 129.63 versus 55.39 ms in the 20-satellite cases and 3413.14 versus
168.33 ms in the 3-satellite cases. The result is a trade-off among forwarded
data volume, delivery latency and planning time, not an overall winner.

The broad RACS-expanded search is not the recommended change. In the
3-satellite geometry, it introduced 31--45 relay-using requests without
increasing completion or priority. The fail-only rule avoids that unnecessary
search when standard RACS already finds a plan.

Capture-first averages 4.0 fewer completions and 25.2 fewer priority points
than RACS-rescue in the six 20-satellite cases. Its results are not evidence
that the published CGS algorithm performs worse; the CGS-inspired adaptation
performs integrated pickup-and-delivery search and ties RACS-rescue's primary
metrics in these conditions.

## Reproduction and artifacts

Focused regression tests:

```sh
python -m unittest tests.test_cgs_adaptation_comparison tests.test_capture_first_routing_comparison -v
```

Run each archived geometry into a new output directory:

```sh
python scripts/run_cgs_adaptation_comparison.py \
  --geometry /path/to/consistent_contacts/twenty/geometry.json \
  --volumes 0.01 1 3 --out results/literature_cgs_adaptation/replay_twenty

python scripts/run_cgs_adaptation_comparison.py \
  --geometry /path/to/consistent_contacts/three/geometry.json \
  --volumes 0.01 1 3 --out results/literature_cgs_adaptation/replay_three
```

The submission-check run outputs are
`results/literature_cgs_adaptation/submission_comparison_2026_12_09_twenty/`
and `results/literature_cgs_adaptation/submission_comparison_2026_12_09_three/`. Each contains
aggregate CSV results and a manifest with input/source/output hashes. Raw
contacts and per-request schedules are not redistributed.

## Interpretation

### Fewest-relays control with the same rescue fallback

The fresh comparison in `replay/fewest_relays_rescue_twenty_20261211` and
`replay/fewest_relays_rescue_three_20261211` runs the same fail-only rescue
search for both selectors. Only the ranking of feasible plans differs.
Across the six 20-satellite profile/payload conditions, RACS-rescue and
fewest-relays+rescue both average 93.5 completions and 531.0 priority points.
They use relays for 10.3 and 8.3 completed requests, respectively. Their
mean delivery latencies are 5.50 and 5.58 hours. Earliest finish averages
93.0 completions, 528.2 priority points, 13.0 relay-using requests and
5.46 hours on those same conditions. In the six 3-satellite conditions,
the two rescue selectors tie at 95.0 completions, 568.0 priority points,
zero relay-using requests and 22.58 hours. These descriptive means are not
independent deployment-level evidence.

The data do not support a blanket claim that RACS is better on every metric.
They support a narrower positive claim: the targeted rescue extension improves
two high-payload 20-satellite cases without changing the other ten, and it
matches the CGS-inspired adaptation's completion/priority while using fewer relay
transfers in these two synthetic geometries. The adaptation has lower latency. More
independent geometries, measured contacts and a direct execution of the
published CGS implementation remain necessary for broader claims.
