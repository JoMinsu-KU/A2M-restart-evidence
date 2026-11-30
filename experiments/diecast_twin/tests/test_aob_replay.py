import json
from hashlib import sha256
import unittest

from control.aob_replay import DATA, scenario_context, telemetry_window, work_order_records


PRESSURE = "Pneumatic_Panel_Pressure_bar"
FLOW = "Chiller 6 Condenser Water Flow"


class ReplayTests(unittest.TestCase):
    def test_content_hashes_and_upstream_revisions(self):
        manifest = json.loads((DATA / "manifest.json").read_bytes())
        for name, digest in manifest["products_sha256"].items():
            with self.subTest(file=name):
                self.assertEqual(sha256((DATA / name).read_bytes()).hexdigest(), digest)
        self.assertEqual(len(manifest["github_revision"]), 40)
        self.assertEqual(len(manifest["huggingface_revision"]), 40)

    def test_incident_day_uses_original_numeric_series(self):
        data = telemetry_window("mp_1", "2020-04-18", "2020-04-19", "2020-04-19", PRESSURE)
        self.assertEqual(data["status"], "complete")
        self.assertEqual(data["coverage"]["expected_bins"], 24)
        samples = data["samples"]
        self.assertEqual(len(samples), 24)
        self.assertAlmostEqual(sum(row["values"][PRESSURE] for row in samples) / 24, 8.810276651745417)

    def test_follow_up_has_empty_hours_and_a_stale_tail(self):
        data = telemetry_window("mp_1", "2020-04-20", "2020-04-27", "2020-04-27", [PRESSURE])
        coverage = data["coverage"]
        self.assertEqual((data["status"], coverage["samples"], coverage["expected_bins"]), ("partial", 118, 168))
        self.assertEqual(coverage["last_sample"], "2020-04-25T02:00:00")
        self.assertEqual(coverage["channels"][PRESSURE]["age_at_as_of_s"], 46 * 3600)
        self.assertTrue(coverage["channels"][PRESSURE]["stale_at_as_of"])

    def test_inclusive_as_of_exclusive_end_and_offset(self):
        args = ("mp_1", "2020-04-18T00:00:00Z", "2020-04-18T03:00:00Z")
        early = telemetry_window(*args, "2020-04-18T10:00:00+09:00", PRESSURE)
        self.assertEqual(early["coverage"]["samples"], 2)
        self.assertEqual(early["status"], "partial")
        self.assertTrue(early["coverage"]["as_of_truncated"])
        closed = telemetry_window(*args, "2020-04-18T03:00:00Z", PRESSURE)
        self.assertEqual(early["samples"], closed["samples"][:2])
        self.assertEqual(closed["coverage"]["last_sample"], "2020-04-18T02:00:00")
        late = telemetry_window(*args, "2020-04-25", PRESSURE)
        self.assertEqual(late["status"], "complete")
        self.assertTrue(late["coverage"]["channels"][PRESSURE]["stale_at_as_of"])

    def test_chiller_has_no_april_sensor_evidence(self):
        april = telemetry_window("CHILLER6", "2020-04-27", "2020-05-04", "2020-05-04", FLOW)
        self.assertEqual((april["asset_id"], april["status"], april["samples"]), ("Chiller 6", "unavailable", []))
        june = telemetry_window("Chiller 6", "2020-06-01", "2020-07-01", "2020-07-01", FLOW)
        self.assertEqual(june["coverage"]["samples"], 2876)
        self.assertEqual(june["coverage"]["expected_bins"], 2880)
        self.assertEqual(june["status"], "partial")
        self.assertEqual(june["samples"][0]["values"][FLOW], 6047.8850449535175)

    def test_order_identity_cutoff_and_later_actual_finish(self):
        self.assertEqual(work_order_records("CHILLER6", "2020-04-28T09:14:59Z"), [])
        [order] = work_order_records("CHILLER6", "2020-04-28T09:15:00Z", "MAIN")
        self.assertEqual((order["wonum"], order["status"], order["actfinish"]), ("1000045", "WAPPR", None))
        self.assertEqual(work_order_records("CHILLER6", "2021-01-01", "NORTH"), [])
        self.assertEqual(work_order_records("CWC04009", "2021-01-01"), [])
        [early] = work_order_records("AHU2", "2020-06-01T12:00:00Z")
        [after] = work_order_records("AHU2", "2020-06-15T16:30:00Z")
        self.assertIsNone(early["actfinish"])
        self.assertIsNone(early["status"])
        self.assertEqual((after["status"], after["actfinish"]), ("COMP", "2020-06-15T16:30:00+00:00"))

    def test_scenario_records_exclude_answers_and_future_context(self):
        for number, line in [(109, 29), (411, 75), (509, 119), (1003, 3)]:
            context = scenario_context(number)
            self.assertEqual(set(context), {"id", "text", "type", "source_id", "source_line", "source"})
            self.assertEqual(context["source_line"], line)
        self.assertIsNone(scenario_context(1003, "2020-04-18"))
        self.assertIn("April 19", scenario_context(1003, "2020-04-27")["text"])

    def test_invalid_inputs_fail_explicitly(self):
        with self.assertRaises(ValueError):
            telemetry_window("mp_1", "2020-04-18", "2020-04-18", "2020-04-18")
        with self.assertRaises(ValueError):
            telemetry_window("CWC04009", "2020-04-18", "2020-04-19", "2020-04-19")
        with self.assertRaises(ValueError):
            telemetry_window("mp_1", "2020-04-18", "2020-04-19", "2020-04-19", FLOW)


if __name__ == "__main__":
    unittest.main()
