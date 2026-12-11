"""Checks for matched pools and workload-level factorial attribution."""
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import run_factorial_decomposition as factorial


def test_generator_pools_are_nested_on_one_workload():
    physics = {"s2g_capacity_factor": 1.0, "isl_capacity_factor": 1.0}
    nominal = factorial.synthetic_case(1000, physics)
    nominal["tasks"] = nominal["tasks"][:6]
    nominal["downlink_guard_seconds"] = 10
    pools = {name: {factorial.plan_key(plan) for plan in
                    factorial.generate_pool(nominal, name)}
             for name in factorial.GENERATORS}
    assert pools["six_templates"] <= pools["expanded"]
    assert pools["expanded"] <= pools["satellite_enumeration"]


def test_all_selectors_and_commitments_share_each_frozen_pool():
    levels = dict(generator=("six_templates", "expanded"),
                  selector=("earliest", "racs"),
                  commitment=("sequential", "full_pool"),
                  reservation=("none", "quantile"))
    rows = factorial.evaluate_instance(1001, requests=6, draws=8,
                                       time_limit=5.0, block_size=3,
                                       levels=levels)
    assert len(rows) == 16
    for generator in levels["generator"]:
        for reservation in levels["reservation"]:
            cell = [row for row in rows if row["generator"] == generator
                    and row["reservation"] == reservation]
            assert len({row["pool_sha256"] for row in cell}) == 1
            assert len({row["pool_size"] for row in cell}) == 1
            assert all(row["optimal"] is True for row in cell
                       if row["commitment"] == "full_pool")
    effects = factorial.paired_effects(rows, levels=levels, bootstraps=100)
    assert len(effects) == 8
    assert all(row["instances"] == 1 for row in effects)


def test_missing_or_duplicate_factor_cell_is_rejected():
    levels = dict(generator=("a", "b"), selector=("x",),
                  commitment=("sequential",), reservation=("none",))
    rows = [dict(instance=0, generator=name, selector="x",
                 commitment="sequential", reservation="none",
                 expected_completed=1.0, expected_priority=2.0)
            for name in ("a", "b")]
    assert factorial.paired_effects(rows, levels=levels, bootstraps=10)
    with pytest.raises(ValueError, match="Incomplete factorial grid"):
        factorial.paired_effects(rows[:1], levels=levels)
    with pytest.raises(ValueError, match="Incomplete factorial grid"):
        factorial.paired_effects(rows[:1] * 2, levels=levels)
