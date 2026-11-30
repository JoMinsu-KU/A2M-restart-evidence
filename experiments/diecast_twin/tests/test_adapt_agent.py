import unittest

from control.adapt_agent import AgentClient
from control.adapt_tools import Stand


class AdaptiveAgentEvidence(unittest.TestCase):
    def test_registered_operations_and_trial_handles_are_separate_enums(self):
        from jsonschema import validate
        from control.adapt_contract import PROFILES
        from control.adapt_tools import compact_catalog
        from control.adapt_contract import environment
        for arm in ("direct_gpt","a2m_gpt"):
            for profile in PROFILES:
                table = compact_catalog(environment(profile))
                client = AgentClient(arm,None,table,True)
                op = next(o["name"] for o in table["operations"] if o["role"]=="force")
                schema = client.catalog[0]["parameters"]
                validate({"operation":op,"trial":"baseline"},schema)
                if profile=="aggregate_trial":
                    validate({"operation":op,"trial":"R1"},schema)
                self.assertNotIn(op,schema["properties"]["trial"]["enum"])

    def test_rejected_measurement_does_not_shift_next_receipt_label(self):
        rows = [{"t_s":5+i/20,"loadcell_n":95.,"aux_command":0.} for i in range(21)]
        stand = Stand("position",0,rows)
        first = True
        def send(name,args):
            nonlocal first
            result = stand.call(name,args)
            if first:
                first = False
                result["snapshot_sha256"] = "expired snapshot"
            return result
        client = AgentClient("a2m_gpt",send,stand.call("get_catalogue",{}))
        rejected = client.call("read_signal",{"operation":"current.read.aux.command","trial":"baseline"})
        valid = client.call("read_signal",{"operation":"current.read.gripper.force","trial":"baseline"})
        self.assertFalse(rejected["received_evidence"])
        self.assertEqual([{"cite":"E2","test":"read_signal","role":"force","scope":"gripper","trial":"baseline"}],
                         valid["evidence_ledger"])
        self.assertEqual({"E2":valid["receipt_id"]},client.labels)
