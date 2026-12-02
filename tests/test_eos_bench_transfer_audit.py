"""Focused tests for the frozen EOS-Bench adapter and simulation boundary."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import matched_scheduler as m
import run_eos_bench_transfer_audit as audit


def protocol():
    return audit.load_protocol(ROOT / "parameters" / "eos_bench_transfer_protocol.json")


def fixture():
    return {
        "scenario_id": "fixture",
        "scenario_type": "test",
        "metadata": {
            "name": "fixture",
            "creation_time": "2025-01-01T00:00:00",
            "duration": 43200,
            "time_step": 1,
        },
        "satellites": [{
            "id": "SAT-1",
            "satellite_specs": {"max_data_storage_GB": 2},
            "observation_capability": {"sensors": [{
                "sensor_id": "SENSOR-1",
                "data_rate_Mbps": 8,
            }]},
        }],
        "missions": [{
            "id": "M-1",
            "priority": 5,
            "observation_requirement": {"duration_s": 10},
            "target_location": {"latitude": 0, "longitude": 0, "altitude_km": 0},
        }],
        "observation_windows": [{
            "satellite_id": "SAT-1",
            "sensor_id": "SENSOR-1",
            "mission_id": "M-1",
            "time_windows": [{
                "start_time": "2025-01-01T00:01:40+00:00",
                "end_time": "2025-01-01T00:03:20+00:00",
            }],
        }],
    }


class EOSBenchAdapterTests(unittest.TestCase):
    def adapt(self, data):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "fixture.json"
            path.write_text(json.dumps(data))
            return audit.adapt_eos_scenario(path, protocol())

    def test_provider_mapping_and_simulation_labels(self):
        instance, manifest = self.adapt(fixture())
        self.assertEqual(instance["satellites"], 1)
        self.assertEqual(instance["tasks"][0]["arrival"], 0)
        self.assertEqual(instance["tasks"][0]["deadline"], 43200)
        self.assertAlmostEqual(instance["tasks"][0]["atoms"][0]["volume"], 0.01)
        self.assertEqual(instance["obs"]["obs::M-1"], [("SAT-1", 100, 200)])
        self.assertEqual(instance["isl"], {})
        self.assertEqual(len(instance["downlinks"]["SAT-1"]), 2)
        self.assertEqual(instance["downlinks"]["SAT-1"][0],
                         ("SIM_GS_0", 10800, 11400, 0.01))
        self.assertEqual(manifest["provider_ground_stations"], 0)
        self.assertEqual(manifest["simulated_ground_stations"], 1)
        self.assertIn("simulated_fields", instance["raw"])

    def test_adapted_schedule_passes_independent_validator(self):
        instance, _ = self.adapt(fixture())
        weights = protocol()["policies"]["candidate6_weights"]
        row, plans = m.evaluate(instance, policy="racs", weights=weights)
        self.assertEqual(row["completed"], 1)
        self.assertEqual(len(plans), 1)
        m.validate_schedule(instance, plans)

    def test_unknown_reference_fails_closed(self):
        data = fixture()
        data["observation_windows"][0]["mission_id"] = "UNKNOWN"
        with self.assertRaisesRegex(ValueError, "unknown mission"):
            self.adapt(data)

    def test_unknown_sensor_fails_closed(self):
        data = fixture()
        data["observation_windows"][0]["sensor_id"] = "UNKNOWN"
        with self.assertRaisesRegex(ValueError, "unknown sensor"):
            self.adapt(data)

    def test_invalid_or_out_of_horizon_window_fails_closed(self):
        data = fixture()
        data["observation_windows"][0]["time_windows"][0]["end_time"] = (
            "2025-01-02T00:00:01+00:00"
        )
        with self.assertRaisesRegex(ValueError, "invalid/out-of-horizon"):
            self.adapt(data)

    def test_short_window_is_discarded_not_extended(self):
        data = fixture()
        data["observation_windows"][0]["time_windows"][0]["end_time"] = (
            "2025-01-01T00:01:45+00:00"
        )
        instance, manifest = self.adapt(data)
        self.assertNotIn("obs::M-1", instance["obs"])
        self.assertEqual(len(instance["tasks"]), 1)
        self.assertEqual(manifest["discarded_short_windows"], 1)
        self.assertEqual(manifest["missions_without_retained_opportunity"], 1)

    def test_provider_delivery_layer_is_not_silently_overwritten(self):
        data = fixture()
        data["ground_stations"] = [{"id": "PROVIDER-GS"}]
        with self.assertRaisesRegex(ValueError, "assumes no provider delivery layer"):
            self.adapt(data)

    def test_overlay_is_deterministic(self):
        first, _ = self.adapt(fixture())
        second, _ = self.adapt(copy.deepcopy(fixture()))
        self.assertEqual(first["downlinks"], second["downlinks"])
        self.assertEqual(first["tasks"], second["tasks"])
        self.assertEqual(first["obs"], second["obs"])


if __name__ == "__main__":
    unittest.main()
