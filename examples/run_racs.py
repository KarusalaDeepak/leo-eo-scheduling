"""Show one image delivery that needs a relay and two ground contacts."""

import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import matched_scheduler as scheduler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--policy", choices=("racs", "fewest_relays"), default="racs")
    parser.add_argument("--no-relay", action="store_true")
    args = parser.parse_args()

    # Windows are in seconds, volumes in GB, and contact rates in Gbit/s.
    instance = {
        "name": "synthetic_relay_example",
        "stress": "base",
        "satellites": 2,
        "tasks": [{
            "id": "image-1", "arrival": 0, "deadline": 60, "priority": 5,
            "atoms": [{"id": "tile-1", "duration": 10, "volume": 1.0}],
        }],
        "obs": {"tile-1": [("A", 0, 10)]},
        "isl": {} if args.no_relay else {"A": [("B", 10, 30, 1.0)]},
        "downlinks": {"B": [("ground", 30, 34, 1.0), ("ground", 40, 44, 1.0)]},
        "storage": {"A": 2.0, "B": 2.0},
    }
    metrics, plans = scheduler.evaluate(
        instance, policy=args.policy,
        weights=scheduler.REFERENCE_WEIGHTS if args.policy == "racs" else None,
    )
    print(f"{args.policy}: delivered {metrics['completed']}/{metrics['tasks']} requests")
    for plan in plans:
        print(f"{plan.task_id}: finished at {plan.completion} s; "
              f"{len(plan.relays)} relay transfer, {len(plan.deliveries)} downlinks")


if __name__ == "__main__":
    main()
