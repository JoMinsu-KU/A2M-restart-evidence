import json
import unittest

from control.line_benchmark import CASES, LINES, BudgetExhausted, LineSession, build_episode, run_graph_rules
from control.line_aas import read_graph
from control.review import CHECK, HOLD, RESTART


def reports(action, ids=()):
    return {key: {"action": action, "evidence_ids": list(ids), "reason": "commissioning check"} for key in LINES}


class LineBenchmarkTests(unittest.TestCase):
    def test_all_episode_truths_are_reproduced_with_and_without_the_archive(self):
        for name in CASES:
            for history in (True, False):
                with self.subTest(name=name, history=history):
                    episode = build_episode(name, include_history=history)
                    result = run_graph_rules(LineSession(episode["public"]))
                    for key, expected in episode["truth"].items():
                        line = result["lines"][key]
                        self.assertEqual((line["raw_action"], line["final_action"]), (expected, expected))
                        self.assertFalse(line["guard_changed"])
                    self.assertFalse(result["production_command_sent"])

    def test_repair_and_missing_evidence_share_physical_snapshot_and_have_asof_boundaries(self):
        signed = build_episode("exchange_signed")["public"]
        unsigned = build_episode("exchange_unsigned")["public"]
        self.assertEqual(signed["physics"], unsigned["physics"])
        self.assertEqual(signed["readings"], unsigned["readings"])
        s = LineSession(unsigned)
        binding = s.call("get_meter_bindings", {})
        self.assertEqual([r["port"] for r in binding["signed_receipts"]], ["P24"])
        self.assertNotIn("J71", json.dumps(unsigned["aas_environment"]))
        self.assertNotIn("truth", s.brief)
        for blocked in ("exchange_unsigned", "case_id", "restriction", "ground_truth", "characteristic_form"):
            self.assertNotIn(blocked, json.dumps(s.brief))

    def test_topology_is_dereferenced_and_records_and_sources_are_in_the_aas(self):
        swapped = build_episode("swap_profiles")["public"]["aas_environment"]
        topology = read_graph(swapped)["lines"]
        self.assertEqual((topology["A"]["cooling_mode"], topology["A"]["air_load"]), ("pulse", "grip"))
        self.assertEqual((topology["B"]["cooling_mode"], topology["B"]["air_load"]), ("continuous", "blow"))
        self.assertEqual(len(swapped["assetAdministrationShells"][0]["submodels"]), 2)
        all_nodes = {sm["id"]: {r["idShort"] for r in sm["submodelElements"]} for sm in swapped["submodels"]}
        for sm in swapped["submodels"]:
            for node in sm["submodelElements"]:
                if node["modelType"] != "RelationshipElement":
                    continue
                for ref in (node["first"], node["second"]):
                    parent, element = ref["keys"]
                    self.assertIn(element["value"], all_nodes[parent["value"]])
        encoded = json.dumps(swapped)
        self.assertIn("metro_pump_1.json", encoded)
        self.assertIn('"idShort": "recorded_at"', encoded)
        self.assertIn('"idShort": "AppliesR01"', encoded)

    def test_normal_idle_and_unknown_binding_do_not_authorize_both_lines(self):
        s = LineSession(build_episode("exchange_unsigned")["public"])
        s.call("get_line_graph", {})
        s.call("get_meter_bindings", {})
        s.call("probe_air", {"scope": "HEADER", "window": "idle"})
        for key in LINES:
            s.call("probe_air", {"scope": key, "window": "loaded"})
        s.call("probe_cooling", {"serial": "FT-B", "window": "valve_open"})
        result = s.finish(reports(RESTART, [r["result"]["id"] for r in s.trace]))
        self.assertEqual(result["lines"]["A"]["final_action"], CHECK)
        self.assertIn("signed_meter_assignment_at_P17", result["lines"]["A"]["needed_fields"])
        self.assertIn("common_header_under_load", result["lines"]["A"]["needed_fields"])
        self.assertEqual(result["lines"]["B"]["final_action"], CHECK)

    def test_pulse_closed_window_does_not_prove_low_flow(self):
        s = LineSession(build_episode("normal")["public"])
        s.call("get_line_graph", {})
        s.call("get_meter_bindings", {})
        water = s.call("probe_cooling", {"serial": "FT-B", "window": "background"})
        self.assertLess(water["maximum"]["flow_lpm"], 0.1)
        result = s.finish(reports(HOLD, ["G01", "D01", water["id"]]))
        self.assertIsNone(result["lines"]["B"]["verified_action"])
        self.assertEqual(result["lines"]["B"]["guard_reason"], "UNSUPPORTED_HOLD")

    def test_header_failure_dominates_wrong_raw_restart_with_alternative_accepted_proofs(self):
        s = LineSession(build_episode("shared_air_drop")["public"])
        s.call("get_line_graph", {})
        s.call("probe_air", {"scope": "HEADER", "window": "loaded"})
        end = s.call("probe_air", {"scope": "B", "window": "loaded"})
        advice = reports(RESTART)
        advice["B"] = {"action": HOLD, "reason": "failed endpoint", "evidence_ids": ["G01", end["id"]]}
        result = s.finish(advice)
        self.assertEqual(result["lines"]["A"]["final_action"], HOLD)
        self.assertEqual(result["lines"]["B"]["guard_reason"], "SUPPORTED")
        self.assertEqual(result["first_discriminating_by_line"]["B"]["step"], 2)

    def test_citations_asof_budget_and_guards(self):
        public = build_episode("normal")["public"]
        output = run_graph_rules(LineSession(public))
        s = LineSession(public)
        for step in output["trace"]:
            s.call(step["tool"], step["arguments"])
        result = s.finish(reports(RESTART, ["fabricated"]))
        self.assertEqual(result["lines"]["A"]["final_action"], CHECK)
        self.assertEqual(result["lines"]["B"]["unseen_ids"], ["fabricated"])
        with self.assertRaises(BudgetExhausted):
            s.finish({})
        public["evaluated_at"] = "2026-11-24T00:00:07.4Z"
        early = LineSession(public, budget=3)
        self.assertEqual(early.call("probe_air", {"scope": "HEADER", "window": "loaded"})["n_valid"], 4)
        early.call("get_labels", {})
        with self.assertRaises(BudgetExhausted):
            early.call("get_line_graph", {})
        self.assertEqual(early.finish({})["action_count"], 3)

    def test_archive_ablation_reorders_inspections_without_authorizing_local_decisions(self):
        full = run_graph_rules(LineSession(build_episode("shared_air_drop")["public"]))
        ablated = run_graph_rules(LineSession(build_episode("shared_air_drop", include_history=False)["public"]))
        self.assertEqual(full["trace"][2]["tool"], "probe_air")
        self.assertEqual(ablated["trace"][2]["tool"], "get_meter_bindings")
        self.assertLess(full["call_count"], ablated["call_count"])
        raw = full["trace"][1]["result"]
        self.assertEqual(raw["compressor_source_question"]["id"], 1003)
        self.assertEqual((raw["air_duty_history"]["n_channel"], raw["air_duty_history"]["coverage"]["expected_bins"]), (118, 168))
        self.assertEqual(raw["condenser_history"]["n_channel"], 0)
        later = LineSession(build_episode("june_chiller_local_air")["public"]).call("get_ibm_history", {})
        self.assertGreater(later["condenser_history"]["n_channel"], 2800)
        self.assertEqual(later["source_as_of"], "2020-07-01T00:00:00Z")
        source_only = LineSession(build_episode("normal")["public"])
        source_only.call("get_ibm_history", {})
        self.assertEqual(source_only.finish(reports(RESTART, ["H01"]))["lines"]["A"]["final_action"], CHECK)


if __name__ == "__main__":
    unittest.main()
