# RACS score-term and resource-cost diagnostic

The diagnostic freezes the feasible candidate pool and reservation ledger at each decision made by the reference RACS schedule. It logs each score component and asks whether an absolute link-time penalty changes the local choice. Penalties of 0.1, 1, and 10 score points per 100 booked link-seconds are tested. A separate replay applies each penalty sequentially, allowing later candidate pools to change. These two questions are reported separately. The experiment uses two orbital source geometries, two request-release profiles, ISL on/off, shared-pass booking with a 10-second ground setup, and one-tile requests at each of 0.01, 0.1, and 1.0 GB. These are repeated transformations of only two source geometries, not independent orbital samples.

Across the 0.01-GB conditions, there are 2,013 feasible candidate rows and 624 decision states with more than one candidate. Satellite spread and occupancy are constant across every candidate: spread is 1 and occupancy is 0.16. Risk is perfectly negatively correlated with margin because occupancy is constant. Link-seconds equal 11 for direct plans and 12 for relayed plans, so link-time cost is perfectly correlated with relay count. None of the tested penalties changes a fixed-state or sequential choice at this payload. At 1.0 GB, occupancy remains constant at 0.80 and spread remains 1. The 0.1- and 1-point penalties still change no choices. The stronger 10-point penalty changes five fixed-state choices and 13 sequentially selected plans across the eight transformed conditions. It saves 50 booked link-seconds and three relay uses in aggregate, without changing completions or delivered priority. This is a high penalty relative to the original score, not a tuned optimum.

With exactly the same feasible plans and ledger state at 0.01 GB, earliest finish differs from RACS in only 6 of 624 multi-candidate states, and fewest relays differs in 4 of 624. At 1.0 GB, the counts are 6 and 3 of 621 states. This fixed-state result explains why downstream completion often ties; it does not show that the schedulers would keep identical candidate pools after making different choices.

This is evidence of score-term degeneracy **under these single-tile, constant-link-factor scenarios**, not a general proof that the terms are redundant. In particular, multi-tile requests, heterogeneous link factors, or different booking semantics could make spread, occupancy, and absolute resource cost informative. The experiment does not justify a claim of score superiority or resource-efficiency improvement.

Replay from `Public_Code`, pointing to the locally obtained geometry inputs:

```sh
python scripts/run_score_resource_diagnostic.py --data-root /path/to/consistent_contacts --payload-gb 0.01 --output replay/score_resource_0p01
python scripts/run_score_resource_diagnostic.py --data-root /path/to/consistent_contacts --payload-gb 0.1 --output replay/score_resource_0p1
python scripts/run_score_resource_diagnostic.py --data-root /path/to/consistent_contacts --payload-gb 1.0 --output replay/score_resource_1p0
python scripts/run_score_resource_diagnostic.py --data-root /path/to/consistent_contacts --payload-gb 1.0 --penalty-per-100 10 --output replay/score_resource_1p0_strong_penalty
```

Each output contains `candidate_terms.csv`, `term_variation.csv`, `term_correlations.csv`, `fixed_state_rankings.csv`, `sequential_outcomes.csv`, and `protocol.json`. The source geometries are obtained separately from their providers and are not redistributed. The exact source inputs and parameters must be retained with the manuscript's replication record; this diagnostic alone does not establish orbital-model validation.
