"""Check the published comparison through real local MCP and a mocked API response."""
import asyncio
import json
from pathlib import Path
import shutil
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tools import compare_meters as runner


class MeterComparisonTests(unittest.TestCase):
    def test_matched_inputs_mcp_and_explicit_live_mode(self):
        source = runner.ROOT / "evidence/meter-inspection/cases"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for relative in ("case-01/snapshot.json", "case-02/snapshot.json", "private/truth.json"):
                target = root/"cases"/relative
                target.parent.mkdir(parents=True)
                shutil.copyfile(source/relative, target)
            args = SimpleNamespace(root=root, checkout=None, gpt=False, env_file=root/"local.env")
            with patch.object(runner, "configuration", side_effect=AssertionError("Offline mode read credentials")):
                self.assertEqual(asyncio.run(runner.compare(args)), 0)
            args.gpt = True
            args.env_file.write_text("OPENAI_API_KEY=unit-test-local\nOPENAI_MODEL=test-model\n", encoding="utf-8")
            responses = []
            def reply(payload, *, api_key):
                self.assertEqual(api_key, "unit-test-local")
                self.assertEqual(payload["model"], "test-model")
                self.assertFalse(payload["store"])
                # First call of each independent case observes no public answers yet.
                self.assertNotIn("expected_action", json.dumps(payload))
                self.assertNotIn("true_meter_by_circuit", json.dumps(payload))
                first = len(payload["input"]) == 1
                name = "get_work_order" if first else "finish_inspection"
                args = {} if first else {"action":"RECOMMEND_RESTART","evidence_ids":[],"reason":"검증용 응답"}
                responses.append(name)
                return {"status":"completed","id":"test","output":[{"type":"function_call","name":name,
                        "arguments":json.dumps(args),"call_id":str(len(responses))}]}
            with patch("control.gpt_inspection.request_response", side_effect=reply):
                self.assertEqual(asyncio.run(runner.compare(args)), 0)
            self.assertEqual(responses, ["get_work_order","finish_inspection"]*2)
            report_file = next(p for p in (root/"runs").glob("*/comparison.json")
                               if json.loads(p.read_text(encoding="utf-8"))["mode"]=="gpt")
            raw = report_file.read_text(encoding="utf-8")
            self.assertNotIn("unit-test-local", raw)
            data = json.loads(raw)["cases"]
            self.assertEqual(data["case-01"]["rules"]["target_meter"], "FT_C01")
            self.assertEqual(data["case-02"]["rules"]["call_count"], 3)
            for case in data.values():
                self.assertTrue(case["rules"]["score"]["supported_raw_match"])
                self.assertEqual(case["gpt"]["raw_action"], "RECOMMEND_RESTART")
                self.assertEqual(case["gpt"]["final_action"], "REQUEST_CHECK")
                self.assertFalse(case["gpt"]["score"]["supported_raw_match"])
            self.assertTrue((root/"comparison.md").is_file())
            self.assertTrue((root/"baseline.md").is_file())
