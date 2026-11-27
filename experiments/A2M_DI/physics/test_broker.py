"""Run from A2M_DI with python -m unittest physics.test_broker; local tapes only."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from . import broker


class PhysicalGateway(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tasks={r["variant"]:t for t,r in broker.registry().items()
                   if r["family"]=="F3" and r["split"]=="pilot" and r["index"]==0}

    def test_equal_alias_opposite_independent_outcomes(self):
        a,b=[broker.resolve(self.tasks[k],"pilot",0)["report"] for k in ("V2","V3")]
        self.assertEqual(a["passive"],b["passive"])
        self.assertEqual(a["fresh_core"],b["fresh_core"])
        self.assertEqual(a["fork_fresh"],b["fork_fresh"])
        self.assertGreater(b["probe"]["feature"]-a["probe"]["feature"],2.)
        self.assertGreaterEqual(a["fresh_core"]["observations"][0][0],a["passive"]["observations"][-1][0]+.0099)
        self.assertFalse(any(word in json.dumps(a) for word in ('"eligible"','"variant"','"base"','"truth"')))

    def test_distinct_native_prefixes_and_cumulative_reports(self):
        task=self.tasks["V3"]
        for n in (0,1):
            packets=[broker.resolve(task,"pilot",n,a) for a in ("R0","R1","R2","R3")]
            r0,r1,r2,r3=[x["report"] for x in packets]
            for key,value in r0.items():self.assertEqual(r1[key],value)
            self.assertEqual(r1["fresh"],r2["fresh"])
            self.assertEqual(r2,r3)
            self.assertNotIn("independent",r1)
            self.assertNotIn("fresh",r0)
            self.assertEqual(r0["simulated_time_s"],3.5+2*n)
            self.assertEqual(packets[2]["restore"]["checkpoint_global_s"],1.5+2*n)
            self.assertLess(packets[3]["restore"]["future_reference_delta"],.03)

    def test_permission_and_counterfactual_restrictions(self):
        t=self.tasks["V5"]
        self.assertIsNone(broker.resolve(t,"pilot",0)["report"]["probe"])
        for args in ((t,"pilot",1,"core"),(t,"pilot",0,"R2"),(t,"id",0,"core"),(t,"pilot",9,"core")):
            with self.assertRaises(ValueError):broker.resolve(*args)

    def test_separate_simulator_capability_and_idempotent_submission(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(broker,"OUT",Path(folder)):
            task=self.tasks["V0"]
            saved=broker.submit("unit-drive",task,"pilot",0,"core","resume")
            self.assertEqual(saved["status"],"queued")
            self.assertNotIn("postcondition",saved)
            self.assertEqual(saved,broker.submit("unit-drive",task,"pilot",0,"core","resume"))
            with self.assertRaises(ValueError):broker.submit("unit-drive",task,"pilot",0,"core","reject")
            handoff=broker.submit("unit-stop",task,"pilot",0,"core","handoff")
            self.assertEqual(handoff["command_count"],0)
            self.assertIsNone(handoff["postcondition"])
            with self.assertRaises(ValueError):broker.submit("../other",task,"pilot",0,"core","resume")


if __name__=="__main__":unittest.main()
