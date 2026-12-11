# Correlated and misspecified synthetic-contact stress

Using the previously frozen profile-specific fixed margins and the reference booking cap, this test replays 24 held-out workloads at moderate and high declared stress. Each policy's schedule is fixed before replay. Two error modes are compared: independent contact errors and a mixture in which contacts sharing a terminal draw from a common endpoint severity. The latter preserves uniform one-contact marginals but creates dependence. Actual uncertainty is either as declared or 25% larger in setup-time, rate, and early-closure ranges. The same keyed 500 draws are used across policies for each workload; paired workload bootstrap intervals use 10,000 stratified resamples.

| Declared stress | Actual range | Dependence | RACS-U on time | Profile-fixed on time | Delta (pp), 95% paired interval |
| --- | ---: | --- | ---: | ---: | --- |
| Moderate | 1.00x | Independent | 80.51% | 80.51% | 0.00 [0.00, 0.00] |
| Moderate | 1.00x | Shared endpoint | 80.50% | 80.50% | 0.00 [0.00, 0.00] |
| Moderate | 1.25x | Independent | 78.68% | 78.68% | 0.00 [0.00, 0.00] |
| Moderate | 1.25x | Shared endpoint | 78.65% | 78.65% | 0.00 [0.00, 0.00] |
| High | 1.00x | Independent | 75.68% | 76.15% | -0.46 [-1.06, +0.09] |
| High | 1.00x | Shared endpoint | 75.69% | 76.15% | -0.46 [-1.07, +0.09] |
| High | 1.25x | Independent | 72.95% | 72.78% | +0.17 [-0.40, +0.71] |
| High | 1.25x | Shared endpoint | 72.98% | 72.83% | +0.15 [-0.43, +0.69] |

All 96 independent/declared workload-policy rows exactly matched the preceding profile-budget run. Correlation and 25% stress misspecification lower overall delivery, but neither produces a repeatable advantage for RACS-U over the equally informed tuned fixed rule in this synthetic model. The dependence mechanism is intentionally simple; it is not a measured weather, pointing, or equipment-failure process.

`protocol.json`, `workload_results.csv`, and `paired_summary.csv` make the comparison auditable. No manuscript claim should treat 500 execution draws per workload as independent workloads.
