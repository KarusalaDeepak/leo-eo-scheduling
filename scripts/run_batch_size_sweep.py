"""Measure the batch-size/runtime trade-off on adapted benchmark inputs."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import matched_scheduler as m
import rolling_horizon_batch_scheduler as batch


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=Path("results/full_track/batch_size_summary.csv"))
    parser.add_argument("--time-limit", type=float, default=1.0)
    args = parser.parse_args()
    rows = []
    for path in sorted(args.dataset_dir.glob("*.json")):
        instance = m.load_instance(path)
        for size in (5, 10, 20, 40):
            result, _ = batch.evaluate(instance, size, "batch_racs", args.time_limit)
            result["source"] = path.name
            rows.append(result)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_csv(args.output, index=False)
    print(f"wrote {len(rows)} batch-size rows to {args.output}")


if __name__ == "__main__":
    main()
