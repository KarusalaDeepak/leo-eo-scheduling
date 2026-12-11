"""Summarize delivered priority per booked link-second for saved CTMR tests.

The bootstrap unit is a workload. Each of the four density/contact-mix strata
is resampled separately so that uncertainty draws are not treated as new cases.
"""

import argparse
import csv
import json
from pathlib import Path

import numpy as np


METHODS = ("ctmr", "matched_tuned_fixed")


def summarize(path: Path, *, resamples: int = 10000, seed: int = 20261212):
    with path.open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    groups = {}
    for row in rows:
        key = (row["case"], row["density"], row["contact_mix"])
        methods = groups.setdefault(key, {})
        if row["method"] in methods:
            raise ValueError(f"Duplicate method for workload {key}")
        methods[row["method"]] = row
    if not groups or any(set(methods) != set(METHODS) for methods in groups.values()):
        raise ValueError("Every workload must contain exactly the two matched methods")

    values = {method: [] for method in METHODS}
    strata = []
    for key, methods in sorted(groups.items()):
        strata.append(key[1:])
        for method in METHODS:
            row = methods[method]
            seconds = float(row["reserved_seconds"])
            if seconds <= 0:
                raise ValueError(f"Nonpositive booked time for workload {key}")
            values[method].append(1000 * float(row["delivered_priority"]) / seconds)

    ctmr = np.asarray(values["ctmr"])
    fixed = np.asarray(values["matched_tuned_fixed"])
    difference = ctmr - fixed
    rng = np.random.default_rng(seed)
    sample_parts = []
    for stratum in sorted(set(strata)):
        indices = np.asarray([i for i, value in enumerate(strata) if value == stratum])
        sample_parts.append(rng.choice(indices, size=(resamples, len(indices))))
    sampled = np.concatenate(sample_parts, axis=1)
    low, high = np.quantile(difference[sampled].mean(axis=1), [0.025, 0.975])
    return {
        "workloads": len(groups),
        "unit": "delivered priority points per 1000 booked link-seconds",
        "ctmr": float(ctmr.mean()),
        "matched_tuned_fixed": float(fixed.mean()),
        "paired_difference": float(difference.mean()),
        "lower95": float(low),
        "upper95": float(high),
        "bootstrap_resamples": resamples,
        "bootstrap_seed": seed,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workload_results", type=Path, nargs="+")
    args = parser.parse_args()
    for path in args.workload_results:
        print(json.dumps({"source": str(path), **summarize(path)}, indent=2))


if __name__ == "__main__":
    main()
