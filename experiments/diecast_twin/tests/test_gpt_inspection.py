import json
import unittest
from unittest.mock import MagicMock, patch

from control.gpt_inspection import REPORT, run_gpt


class Session:
    """Tiny protocol double; the actual evidence evaluator has separate tests."""
    def __init__(self, budget=3):
        self.budget = budget
        self.trace = []
        self.catalog = [{"type": "function", "name": "get_work_order", "description": "Read order.",
                         "parameters": {"type": "object", "properties": {}, "required": [],
                                        "additionalProperties": False}, "strict": True}]

    def call(self, name, args):
        self.trace.append({"tool": name, "arguments": args, "result": {"id": "ORDER-001"}})
        return self.trace[-1]["result"]

    def finish(self, action, ids, reason):
        guarded = "REQUEST_CHECK" if action == "RECOMMEND_RESTART" else action
        return {"raw_action": action, "final_action": guarded, "evidence_ids": ids,
                "guard_reason": "METER_BINDING_UNRESOLVED", "reason": reason,
                "action_count": len(self.trace) + 1}


def reply(name, args, call_id, *, reasoning=False):
    output = [{"type": "reasoning", "id": "rs_1", "summary": [], "encrypted_content": "opaque"}] if reasoning else []
    output.append({"type": "function_call", "name": name, "arguments": json.dumps(args), "call_id": call_id})
    return {"status": "completed", "model": "gpt-test-snapshot", "id": "r_"+call_id, "output": output,
            "usage": {"input_tokens": 8, "output_tokens": 3, "total_tokens": 11}}


class Tests(unittest.TestCase):
    def test_selected_calls_results_and_stateless_reasoning(self):
        requests = []
        responses = iter([
            reply("get_work_order", {}, "c1", reasoning=True),
            reply(REPORT, {"action": "REQUEST_CHECK", "evidence_ids": ["ORDER-001"],
                           "reason": "Check current meter."}, "c2")])
        def fake(payload, *, api_key):
            self.assertEqual(api_key, "unit-test-only")
            requests.append(payload)
            return next(responses)
        result = run_gpt(Session(budget=2), model="example", api_key="unit-test-only", request=fake)
        self.assertEqual((result["status"], result["api_calls"], result["action_count"]), ("completed", 2, 2))
        self.assertEqual(result["raw_action"], "REQUEST_CHECK")
        self.assertEqual(result["usage"]["total_tokens"], 22)
        self.assertEqual(result["transport"], "injected_test_transport")
        self.assertNotIn("opaque", json.dumps(result))
        self.assertEqual(requests[0]["tool_choice"], "required")
        self.assertEqual(requests[1]["tool_choice"], {"type": "function", "name": REPORT})
        self.assertFalse(requests[0]["store"])
        self.assertFalse(requests[0]["parallel_tool_calls"])
        self.assertNotIn("previous_response_id", requests[1])
        self.assertEqual(requests[1]["input"][1]["encrypted_content"], "opaque")
        self.assertEqual(requests[1]["input"][-1]["call_id"], "c1")
        self.assertEqual(json.loads(requests[1]["input"][-1]["output"]), {"id":"ORDER-001"})
        self.assertNotIn("unit-test-only", json.dumps(requests))

    def test_uncited_model_restart_stays_visible_next_to_guard(self):
        response = reply(REPORT, {"action":"RECOMMEND_RESTART", "evidence_ids": [], "reason":"Sufficient."}, "c1")
        result = run_gpt(Session(), model="example", api_key="test", request=lambda *_a, **_k: response)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["raw_action"], "RECOMMEND_RESTART")
        self.assertEqual(result["final_action"], "REQUEST_CHECK")
        self.assertEqual(result["call_count"], 0)

    def test_refusal_incomplete_and_malformed_responses_have_no_fabricated_decision(self):
        malformed = reply("get_work_order", {}, "c1")
        malformed["output"][0]["arguments"] = "invalid json"
        cases = [malformed, {"status": "completed", "output":[]},
                 reply("operate_press", {}, "c1"),
                 {"status":"incomplete","output":[],"incomplete_details":{"reason":"max_output_tokens"}},
                 reply(REPORT, {"action":"GUESS","evidence_ids":[],"reason":"Unknown."}, "c1")]
        for api_reply in cases:
            with self.subTest(api_reply=api_reply):
                result = run_gpt(Session(), model="example", api_key="test",
                                 request=lambda *_a, **_k: api_reply)
                self.assertEqual(result["status"], "protocol_error")
                self.assertIsNone(result["raw_action"])
                self.assertIsNone(result["final_action"])
                self.assertEqual(len(result["model_steps"]), 1)

    def test_repeated_call_id_and_reserved_last_action(self):
        responses = [reply("get_work_order",{},"same"), reply("get_work_order",{},"same")]
        for budget in (2, 3):
            it = iter(responses)
            result = run_gpt(Session(budget=budget), model="example", api_key="test",
                             request=lambda *_a, **_k: next(it))
            self.assertEqual(result["status"], "protocol_error")
            self.assertEqual(result["call_count"], 1)

    def test_fixed_http_endpoint_and_error_body_redaction(self):
        key = "unit-test-credential"
        fake = MagicMock()
        fake.getresponse.return_value.status = 401
        fake.getresponse.return_value.read.return_value = json.dumps(
            {"error":{"code":"invalid_api_key","message":"Incorrect API key: "+key}}).encode()
        with patch("control.gpt_inspection.http.client.HTTPSConnection", return_value=fake) as connection:
            result = run_gpt(Session(), model="example", api_key=key)
        connection.assert_called_once_with("api.openai.com", timeout=60)
        args, kwargs = fake.request.call_args
        self.assertEqual(args[:2], ("POST", "/v1/responses"))
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer "+key)
        self.assertNotIn(key.encode(), kwargs["body"])
        self.assertEqual((result["status"], result["error"]["status_code"]), ("api_error", 401))
        self.assertNotIn(key, json.dumps(result))
        self.assertIsNone(result["final_action"])

    def test_no_key_never_calls_network(self):
        with patch("control.gpt_inspection.http.client.HTTPSConnection") as connection:
            for key, expected in (("", "missing_key"), ("test\nInjected", "api_error")):
                result = run_gpt(Session(), model="example", api_key=key)
                self.assertEqual((result["status"], result["api_calls"]), (expected, 0))
        connection.assert_not_called()


if __name__ == "__main__":
    unittest.main()
