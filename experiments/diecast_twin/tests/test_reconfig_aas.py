import hashlib
import json
import unittest

from jsonschema import Draft201909Validator

from control.aas import child, sm_ref
from control.reconfig_aas import CHANGE, CONFIGS, PROCESS, TOPOLOGY, discover, environment
from control.reconfig_mcp import ReconfigRepository, ReconfigTransport
from process.reconfig_physics import simulate
from tools.build_reconfig_aas import OUTPUT, SCHEMA_DIGEST, SCHEMA_FILE


class ReconfigurationAasTests(unittest.TestCase):
    def test_official_schema_and_exported_snapshots(self):
        raw = SCHEMA_FILE.read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(), SCHEMA_DIGEST)
        validator = Draft201909Validator(json.loads(raw))
        for config in CONFIGS:
            snapshot = json.loads((OUTPUT / (config + ".json")).read_bytes())
            with self.subTest(config=config):
                self.assertEqual(environment(config), snapshot)
                validator.validate(snapshot)
                self.assertEqual(len(discover(snapshot)["operations"]), 8)

    def test_temporal_boundary_and_unsigned_installation(self):
        signed = environment("replaced_live_old")
        self.assertEqual(discover(signed, "2026-11-23T07:59:59Z")["eligible_asset"], "VA-17")
        self.assertEqual(discover(signed, CHANGE)["eligible_asset"], "VA-41")
        self.assertIsNone(discover(environment("unsigned"))["eligible_asset"])
        self.assertIsNone(discover(signed, "2026-11-18T00:00:00Z")["eligible_asset"])
        child(child(signed["submodels"][0], "Install01"), "ValidUntil").pop("value")
        self.assertIsNone(discover(signed)["eligible_asset"])

    def test_sensor_scope_is_obtained_from_relationship(self):
        env = environment("original")
        self.assertIn("flow", discover(env)["measurement_tools"])
        child(env["submodels"][0], "MeasuresAuxFlow")["second"] = sm_ref(TOPOLOGY, "GripStation")
        self.assertNotIn("flow", discover(env)["measurement_tools"])
        child(env["submodels"][0], "MeasuresAuxFlow")["second"] = sm_ref(TOPOLOGY, "Nonexistent")
        with self.assertRaisesRegex(ValueError, "Unresolved"):
            discover(env)

    def test_plc_echo_cannot_claim_mechanical_independence(self):
        env = environment("replacement_without_position")
        d = discover(env)
        scopes = d["assets"][d["eligible_asset"]]
        self.assertNotIn("position", scopes)
        self.assertFalse(d["operations"][scopes["command_echo"]]["independent"])
        self.assertTrue(d["operations"][d["measurement_tools"]["flow"]]["independent"])
        op = next(op for sm in env["submodels"] for op in sm["submodelElements"]
                  if op["idShort"] == scopes["command_echo"])
        next(q for q in op["qualifiers"] if q["type"] == "Independent")["value"] = "true"
        with self.assertRaisesRegex(ValueError, "provenance"):
            discover(env)

    def test_live_retired_and_installed_transducers_are_distinct_over_stdio(self):
        cfg = "replaced_live_old"
        with ReconfigTransport(OUTPUT / (cfg + ".json"), cfg, simulate("stuck")) as mcp:
            proc = mcp.call("check_available_processes")["available"][0]["aas_name"]
            self.assertEqual(proc, PROCESS)
            d = mcp.call("get_submodels", {"process_name": proc})["discovery"]
            old = mcp.call(d["assets"]["VA-17"]["position"])
            active = mcp.call(d["assets"][d["eligible_asset"]]["position"])
            self.assertLess(old["mean"], .01)
            self.assertGreater(active["mean"], 99.)
            self.assertEqual((active["unit"], active["samples"], active["window_s"]), ("%", 21, [5., 6.]))
            self.assertNotEqual(active["observations_sha256"], old["observations_sha256"])
            self.assertEqual(mcp.receipts[-1]["receipt_id"], active["receipt_id"])
            self.assertEqual([r["jsonrpc_id"] for r in mcp.receipts], [3, 4, 5, 6])

    def test_missing_data_and_invalid_requests_fail_closed(self):
        cfg = "original"
        trace = [r for r in simulate() if r["t_s"] != 5.5]
        repo = ReconfigRepository(environment(cfg), cfg, trace)
        name = repo.catalogue["measurement_tools"]["flow"]
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            repo.call(name)
        with self.assertRaisesRegex(ValueError, "Expected"):
            repo.call(name, {"start_s": 5.})
        with self.assertRaisesRegex(ValueError, "Unregistered"):
            repo.call("aux_spool")


if __name__ == "__main__":
    unittest.main()
