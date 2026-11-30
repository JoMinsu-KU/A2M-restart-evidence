import copy
import json
from pathlib import Path
import tempfile
import unittest

from control import aas
from control.client import BlockingStdioClient
from control.cooling import CIRCUITS, CoolingRun, DEFAULT_DURATION, SCENARIOS, timestamp
from control.evaluate import run_evidence, summarize
from control.review import CHECK, EXPECTED, HOLD, RESTART, assess
from control.server import Repository


def evidence(case="normal", duration=DEFAULT_DURATION):
    sim = CoolingRun(case)
    sim.advance(duration)
    return sim.evidence()


def review_snapshot(snapshot):
    service = Repository(aas.build(snapshot))
    process = service.call("get_submodels", {"process_name": "DieCastingCooling"})
    work = service.call("get_maintenance", {"process_name": "DieCastingCooling"})
    instrument = service.call("get_circuit_observations", {"circuit": work["target_circuit"]})
    return assess(process, work, instrument)


class TestControl(unittest.TestCase):
    def test_frame_matches_timestamped_observation(self):
        for case in SCENARIOS:
            sim = CoolingRun(case)
            for delta in [0, 0.51, 2, 2, 0.2, 1.5, 9]:
                frame = sim.advance(delta)
                for circuit in CIRCUITS:
                    records = [r for r in sim.evidence()["observations"] if r["circuit"] == circuit]
                    obs = frame["circuits"][circuit]
                    if records:
                        self.assertEqual(obs["observed_at"], records[-1]["observed_at"])
                        for k in ["flow_lpm", "inlet_c", "outlet_c"]:
                            self.assertEqual(obs[k], records[-1][k])
                    else:
                        self.assertIsNone(obs["observed_at"])
                        self.assertIsNone(obs["flow_lpm"])
                    expected_quality = bool(records and records[-1]["context"] == "circulation_test")
                    self.assertEqual(obs["sensor_valid"], expected_quality)

    def test_time_step_independence(self):
        for case in SCENARIOS:
            sim = CoolingRun(case)
            for _ in range(960):
                sim.advance(1 / 60)
            self.assertEqual(sim.evidence(), evidence(case))

    def test_setup_hold_inputs_and_unit_context(self):
        self.assertEqual(review_snapshot(evidence(duration=1))["reason"], "OPEN_MAINTENANCE_ORDER")
        snapshot = evidence()
        snapshot["chiller_ok"] = False
        self.assertEqual(review_snapshot(snapshot)["action"], HOLD)
        normal = evidence()
        for expected, changes in [
            ("FUTURE_OBSERVATION", {"observed_at": timestamp(30)}),
            ("SENSOR_QUALITY", {"sensor_valid": False}),
            ("INTERRUPTED_TEST_WINDOW", {"observed_at": timestamp(15.7)}),
            ("FLOW_OUTSIDE_SIMULATED_TEST_BAND", {"flow_lpm": 3}),
        ]:
            modified = copy.deepcopy(normal)
            modified["observations"][-1].update(changes)
            self.assertEqual(review_snapshot(modified)["reason"], expected)
        normal["evaluated_at"] = timestamp(26)
        self.assertEqual(review_snapshot(normal)["reason"], "INCOMPLETE_OR_EXPIRED_TEST_WINDOW")

    def test_reference_resolution_and_wrong_sensor(self):
        snapshot = evidence("partial_blockage")
        env = aas.build(snapshot)
        def walk(value):
            if isinstance(value, dict):
                if value.get("type") == "ModelReference":
                    self.assertTrue(aas.resolve(env, value))
                for inner in value.values():
                    walk(inner)
            if isinstance(value, list):
                for inner in value:
                    walk(inner)
        walk(env)
        # The same data produces a different outcome only when maintenance
        # genuinely targets the other circuit.
        snapshot["maintenance"]["circuit"] = "C01"
        self.assertEqual(review_snapshot(snapshot)["action"], RESTART)
        snapshot["observations"][-1]["sensor"] = "FT_C01"
        with self.assertRaisesRegex(ValueError, "association"):
            aas.build(snapshot)

    def test_transport_and_repeated_captures(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            results = [run_evidence(evidence(case), base / case) for case in SCENARIOS]
            self.assertEqual([r["decision"]["action"] for r in results], list(EXPECTED.values()))
            self.assertEqual(summarize(results)["baseline"]["unsupported_restart_recommendations"], 3)
            for result in results:
                self.assertEqual(result["trace"][2]["result"]["aob"]["ScenarioId"], "411")
                self.assertEqual(result["trace"][-1]["arguments"], {"circuit": "C02"})
                self.assertFalse(result["decision"]["production_command_sent"])
                folder = base / result["scenario"] / "captures" / result["capture_id"]
                self.assertTrue((folder / "aas.json").is_file())
                self.assertEqual(json.loads((folder / "review.json").read_text(encoding="utf-8"))["decision"], result["decision"])
            repeated = run_evidence(evidence(), base / "normal")
            self.assertEqual(repeated["capture_id"], results[0]["capture_id"])
            newer = run_evidence(evidence(duration=20), base / "normal")
            self.assertNotEqual(newer["capture_id"], repeated["capture_id"])
            with BlockingStdioClient(base / "normal" / "aas.json") as client:
                self.assertEqual(client.call("get_submodels", {"value": "DieCastingCooling"})["id"], aas.PROCESS_SM)
                with self.assertRaisesRegex(ValueError, "Unknown tool"):
                    client.call("start_manufacturing", {"value": 1})


if __name__ == "__main__":
    unittest.main()
