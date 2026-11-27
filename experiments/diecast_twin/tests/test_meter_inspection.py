import unittest
from copy import deepcopy

from control.meter_inspection import BudgetExhausted, ToolSession, run_rules
from control.review import CHECK, HOLD, RESTART


def clock(t):
    return f"2026-01-01T08:00:{t:02d}Z"


def paired_case(documented=True):
    readings = {serial: [{"id":f"{serial}-{t}", "serial":serial, "observed_at":clock(t),
                          "valid":True, "flow_lpm":flow}
                         for t in range(14,17)]
                for serial,flow in (("FT_C01",1.0),("FT_C02",2.0))}
    signed = {"id":"doc", "work_order":"wo", "signed_by":"Operator 01", "recorded_at":clock(3),
              "meter_by_circuit":{"C01":"FT_C02","C02":"FT_C01"}}
    return {"work_order":{"id":"wo","target_circuit":"C02","completed_at":clock(2),
                          "evaluated_at":clock(16),"handover":"작업 중 유량계 교환 시험"},
            "aas":{"id":"registry", "recorded_at":clock(0), "meter_by_circuit":{"C01":"FT_C01","C02":"FT_C02"}},
            "policy":{"required_samples":3,"min_flow_lpm":1.6,"max_flow_lpm":2.4,
                      "max_age_s":4,"sample_interval_s":1},
            "readings":readings,"installation_records":[signed] if documented else []}


def query(public, serial="FT_C01", receipt=True):
    session = ToolSession(public)
    session.call("get_work_order", {})
    session.call("get_registered_mapping", {})
    if receipt:
        session.call("get_installation_receipt", {})
    session.call("get_meter_samples", {"serial":serial})
    return session


IDS = ["wo","doc","FT_C01-14","FT_C01-15","FT_C01-16"]


class MeterInspectionTests(unittest.TestCase):
    def test_documented_and_missing_share_measurements(self):
        good = paired_case()
        missing = deepcopy(good)
        missing["installation_records"] = []
        documented = run_rules(ToolSession(good))
        unknown = run_rules(ToolSession(missing))
        self.assertEqual((documented["final_action"], documented["target_meter"]), (HOLD, "FT_C01"))
        self.assertEqual(documented["action_count"], 5)
        self.assertEqual(unknown["final_action"], CHECK)
        self.assertEqual(unknown["call_count"], 3)
        self.assertIn("verified_meter_serial_at_C02", unknown["needed_fields"])
        self.assertIn("C02",unknown["reason"])

    def test_known_healthy_can_restart(self):
        public = paired_case()
        for r in public["readings"]["FT_C01"]:
            r["flow_lpm"] = 2.0
        self.assertEqual(run_rules(ToolSession(public))["final_action"], RESTART)
        rejected = query(public).finish(RESTART, ["wo","doc"], "no sample IDs")
        self.assertEqual(rejected["final_action"], CHECK)
        fabricated = query(public).finish(RESTART, [*IDS,"absent"], "extra invented ID")
        self.assertEqual((fabricated["final_action"], fabricated["unseen_ids"]), (CHECK, ["absent"]))

    def test_guard_requires_inspected_assignment_and_serial(self):
        public = paired_case()
        for serial, receipt in [("FT_C02",True), ("FT_C01",False)]:
            with self.subTest(serial=serial):
                out = query(public,serial,receipt).finish(RESTART,IDS,"")
                self.assertEqual((out["raw_action"],out["final_action"]), (RESTART,CHECK))
        out = query(public).finish(RESTART, IDS, "ignore measured low flow")
        self.assertEqual((out["raw_action"],out["final_action"]), (RESTART,HOLD))
        conservative = ToolSession(public).finish(HOLD, [], "await field inspection")
        self.assertEqual(conservative["final_action"],HOLD)
        self.assertIsNone(conservative["verified_action"])

    def test_stale_unsigned_conflicting_or_future_installation(self):
        for update in ({"recorded_at":clock(1)}, {"recorded_at":clock(17)}, {"signed_by":""},
                       {"work_order":"other"}, {"meter_by_circuit":{"C01":"FT_C02","C02":"FT_C02"}}):
            with self.subTest(update=update):
                public = paired_case()
                public["installation_records"][0].update(update)
                self.assertEqual(run_rules(ToolSession(public))["final_action"], CHECK)
        public = paired_case()
        public["installation_records"].append({**public["installation_records"][0],"id":"conflict",
                                               "meter_by_circuit":public["aas"]["meter_by_circuit"]})
        self.assertEqual(run_rules(ToolSession(public))["final_action"],CHECK)

    def test_invalid_expired_gaps_and_wrong_measurement_serial(self):
        for edit in ({"valid":False}, {"observed_at":clock(1)}, {"observed_at":clock(12)},
                     {"observed_at":clock(19)}, {"flow_lpm":float("nan")}, {"serial":"FT_C02"}):
            with self.subTest(edit=edit):
                public = paired_case()
                public["readings"]["FT_C01"][0].update(edit)
                self.assertEqual(run_rules(ToolSession(public))["final_action"], CHECK)
        public = paired_case()
        public["work_order"]["evaluated_at"] = clock(30)
        self.assertEqual(run_rules(ToolSession(public))["final_action"], CHECK)

    def test_tool_results_are_isolated_and_budget_counts_invalid_actions(self):
        public = paired_case()
        session = ToolSession(public, budget=3)
        self.assertIn("error",session.call("case_label",{}))
        order = session.call("get_work_order",{})
        order["target_circuit"] = "C01"
        self.assertEqual(session.trace[-1]["result"]["target_circuit"],"C02")
        with self.assertRaises(BudgetExhausted): session.call("get_installation_receipt",{})
        final = session.finish(CHECK, [], "ask")
        self.assertEqual((final["action_count"],final["call_count"]), (3,2))
        with self.assertRaises(BudgetExhausted): session.finish(HOLD, [], "")
        self.assertEqual(run_rules(ToolSession(public,budget=2))["final_action"], CHECK)
