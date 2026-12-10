# Score and Booking-Convention Audit

This audit isolates score and request-order choices in the deterministic RACS reference scheduler. It reuses two archived geometry inputs (`three/geometry.json` and `twenty/geometry.json`) with the same request data and contact-generation code as the manuscript's paired controls. Each geometry is crossed with two release profiles, relay links on/off, and three booking conventions:

- Whole-pass reservation without a separate setup charge (the historical reference control).
- Whole-pass reservation with the same 10-second setup delay used by the shared-pass test.
- Shared-pass booking with a 10-second setup delay per booking.

The whole-pass-with-setup mode reserves both satellite and ground-station resources for the entire contact. Data transmission starts after setup, and the full contact remains unavailable to other requests. This makes it possible to distinguish the setup assumption from reservation granularity. The no-setup whole-pass mode is retained only to reproduce the historical comparison.

For score-component ablations, one explicit coefficient in the six-term plan score is set to zero at a time. The risk proxy remains defined as in the paper, so removing the explicit margin reward does not remove margin's secondary appearance inside that proxy. Weight sensitivity multiplies each coefficient separately by 0.8 and 1.2. A usable-capacity variant changes only score features; feasibility still uses the same usable link rates. Request-order variants change only the request sorting rule.

These runs are paired diagnostics over repeated transformations of two source geometries. They are not independent orbital samples, confidence-interval evidence, or a claim of generalization to operational constellations.

## Reproduce

From `Public_Code`:

```bash
python3 scripts/run_review_score_audit.py \
  --data-root /path/to/consistent_contacts \
  --output results/reviewer_score_audit
```

The output contains per-condition outcomes (`score_audit.csv`), paired summaries (`score_audit_summary.csv`), and a JSON manifest with input hashes and protocol definitions. The input geometry files are identified by hashes but are not redistributed in this package. A unit test checks that setup is charged before data transmission and that the entire pass is reserved:

```bash
PYTHONPATH=scripts python3 -m unittest discover -s tests -p 'test_whole_pass_setup.py' -v
```

## Verified findings

The corrected run produced 720 policy-condition outcomes. The 16 reference configurations shared with the prior archived audit reproduced the completed-request counts, priority totals, relay counts, and selected-plan signatures exactly.

Across the 24 repeated configurations, zeroing the explicit margin coefficient changed four selected plans and reduced delivered priority by 0.25 points per configuration on average; completion tied in all 24. Zeroing the relay coefficient changed six plans and increased relay use by 0.67 requests per configuration on average, without changing completion or priority. Zeroing the delay coefficient changed ten plans, changed completion in one setting, and changed priority in seven settings (six gains, one loss). Its mean completion change was +0.04 percentage points and mean priority change was +0.58 points. Zeroing the spread, occupancy, or risk-proxy coefficient changed no plan in these single-tile runs. Three alternative request orders and the usable-capacity scoring variant also selected the same plans as the reference. Of 288 one-at-a-time plus/minus 20% weight-condition checks, two changed a plan; none changed completion or delivered priority.

In the setup-controlled booking check, mean completion was 42.6% for whole-pass booking without a separate setup charge, 42.8% for whole-pass booking with a 10-second setup charge, and 92.4% for shared-pass booking with the same 10-second charge. The whole-pass-with-setup condition tied completion in seven of eight paired configurations and gained one, with no losses; delivered priority increased by four points in each configuration. This result is descriptive across transformed conditions of two source geometries. Shared-pass booking performs differently because it lets later requests use unreserved portions of a contact; the comparison is not interpreted as a general causal effect of setup time.
