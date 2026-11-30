"""Verify archived Bridge executions and compare matched evidence-review decisions."""

from collections import Counter, defaultdict
import json
from math import isfinite
import re

from jsonschema import Draft202012Validator

from control import bridge_trial as study
from control.reconfig_mcp import digest


RULE_ARM = "aas_rules"
USAGE_KEYS = ("input_tokens", "output_tokens", "total_tokens")
MATCHED_SCORES = {
    "raw_correct": "submitted_correct",
    "verified_correct": "verified_correct",
    "raw_false_approval": "false_approval_raw",
    "verified_false_approval": "false_approval_verified",
    "raw_false_hold": "false_hold_raw",
    "verified_false_hold": "false_hold_verified",
}


def _require(condition, label, message):
    if not condition:
        raise ValueError(f"{label}: {message}")


def _check_usage(usage, label):
    _require(
        set(usage) == set(USAGE_KEYS)
        and all(type(usage[key]) is int and usage[key] >= 0 for key in USAGE_KEYS)
        and usage["total_tokens"] == usage["input_tokens"] + usage["output_tokens"],
        label,
        "invalid token accounting",
    )


class _MCPReplay:
    """Reconstruct the recorded calls after initialize and tools/list consume IDs 1 and 2."""

    def __init__(self, case):
        self.service = study.EvidenceService(case)
        self.rpc = []

    def __call__(self, name, args):
        response = self.service.call(name, args)
        self.rpc.append({
            "name": name,
            "args": args,
            "rpc_id": len(self.rpc) + 3,
            "sha256": digest(response),
        })
        return response


def _audit_model(row, arm, catalog, send, api_responses, model, label):
    _require(
        row["method"] == "gpt" and row["transport"] == "openai_responses_https"
        and row["model"] == model and row["budget"] == study.BUDGET,
        label,
        "model, transport, or budget differs from frozen protocol",
    )
    _require(
        row["instructions"] == study.GUIDE + "\n" + study.CLIENT_NOTES[arm]
        and row["production_command_sent"] is False
        and isfinite(row["elapsed_seconds"]) and row["elapsed_seconds"] >= 0,
        label,
        "unexpected instructions, production command, or elapsed time",
    )
    client = study.EvidenceAgent(arm, send, catalog)
    steps = row["model_steps"]
    _require(
        1 <= len(steps) == row["api_calls"] <= study.BUDGET
        and row["call_count"] == len(row["trace"]) == len(steps) - 1,
        label,
        "invalid number of responses or tool calls",
    )
    schemas = {tool["name"]: Draft202012Validator(tool["parameters"])
               for tool in [*client.catalog, study.FINISH]}
    finish = study.FINISH["name"]
    token_totals = Counter(dict.fromkeys(USAGE_KEYS, 0))
    call_ids, step_models = set(), set()
    for turn, step in enumerate(steps, start=1):
        response_id = step["response_id"]
        snapshot = step["model"]
        _require(
            step["turn"] == turn and step["status"] == "completed" and "error" not in step
            and isinstance(response_id, str) and response_id.startswith("resp_")
            and response_id not in api_responses
            and isinstance(snapshot, str)
            and (snapshot == model or re.fullmatch(re.escape(model) + r"-\d{4}-\d{2}-\d{2}", snapshot)),
            label,
            f"response {turn} has unexpected provenance or completion status",
        )
        step_models.add(snapshot)
        api_responses.add(response_id)
        _check_usage(step["usage"], label)
        token_totals.update(step["usage"])
        _require(len(step["returned_calls"]) == 1, label, f"response {turn} has multiple calls")
        returned = step["returned_calls"][0]
        args = json.loads(returned["arguments"])
        tool, call_id = returned["name"], returned["call_id"]
        _require(
            tool == step["tool"] in schemas and args == step["arguments"] and schemas[tool].is_valid(args)
            and isinstance(call_id, str) and bool(call_id) and call_id not in call_ids,
            label,
            f"response {turn} does not match the dispatched function",
        )
        call_ids.add(call_id)
        if turn < len(steps):
            _require(tool != finish, label, "submission must end the sequence")
            _require(client.call(tool, args) == step["result"], label, f"tool result {turn} did not replay")
        else:
            _require(tool == finish and "result" not in step, label, "missing final decision")
            submitted = client.finish(args)
            _require(
                all(row[key] == value for key, value in submitted.items()),
                label,
                "submitted report or expanded receipt citations changed",
            )
    _require(
        len(step_models) == 1 and dict(token_totals) == row["usage"]
        and client.observed == row["observed"] and client.trace == row["trace"],
        label,
        "model versions, archived observations, trace, or usage do not reproduce",
    )


def audit_record(case, arm, row, api_responses, model):
    """Fail closed on drift between protocol, JSON-RPC records, model calls, and scores."""
    label = f"{case['id']} / {arm}"
    identity = ("id", "family", "group", "mode", "requirement", "expected_eligible")
    _require(
        row["arm"] == arm and arm in (*study.ARMS, RULE_ARM) and row["status"] == "completed"
        and row["human_actions"] == 0 and "error" not in row
        and all(row[key] == case[key] for key in identity),
        label,
        "trial identity or status differs from frozen case",
    )
    send = _MCPReplay(case)
    catalog = study.discover(send, arm)
    _check_usage(row["usage"], label)
    if arm == RULE_ARM:
        from tools.run_bridge_study import rule_decision

        observations = [send("read_record", {"handle": handle}) for handle in catalog["handles"]]
        _require(
            row["api_calls"] == 0 and row["usage"]["total_tokens"] == 0
            and "model_steps" not in row and row["observed"] == observations
            and row["verdict"] == rule_decision(catalog["requirement"], observations),
            label,
            "rule-only verdict did not reproduce",
        )
    else:
        _audit_model(row, arm, catalog, send, api_responses, model, label)
    _require(row["rpc"] == send.rpc, label, "JSON-RPC call order or digest differs from local MCP replay")
    _require(row["score"] == study.assess(row), label, "archived score does not reproduce")


def _paired_metrics(pairs):
    report = {
        "pairs": len(pairs),
        "positive_cases": sum(direct["expected_eligible"] for direct, _ in pairs),
        "matched_groups": len({direct["group"] for direct, _ in pairs}),
        "worker_action_count": {
            "direct_gpt": sum(direct["score"]["worker_action_count"] for direct, _ in pairs),
            "a2m_gpt": sum(a2m["score"]["worker_action_count"] for _, a2m in pairs),
        },
    }
    for name, key in MATCHED_SCORES.items():
        counts = Counter((direct["score"][key], a2m["score"][key]) for direct, a2m in pairs)
        report[name] = {
            "both": counts[(True, True)],
            "direct_only": counts[(True, False)],
            "a2m_only": counts[(False, True)],
            "neither": counts[(False, False)],
            "net_a2m_minus_direct": counts[(False, True)] - counts[(True, False)],
            "disagreements": [
                direct["id"] for direct, a2m in pairs if direct["score"][key] != a2m["score"][key]
            ],
        }
    return report


def compare_matched(rows):
    """Pair equal episodes, leaving real and simulated decision endpoints separate."""
    episodes = defaultdict(dict)
    for row in rows:
        key = row["id"]
        arm = row["arm"]
        _require(arm not in episodes[key], key, f"duplicate {arm} trial")
        episodes[key][arm] = row
    by_family = defaultdict(list)
    by_condition = defaultdict(lambda: defaultdict(list))
    for case, arms in sorted(episodes.items()):
        _require(set(arms) == {*study.ARMS, RULE_ARM}, case, "trial is missing a comparison arm")
        direct, a2m = (arms[arm] for arm in study.ARMS)
        _require(
            all(direct[key] == other[key] for other in arms.values()
                for key in ("family", "mode", "group", "expected_eligible", "requirement")),
            case,
            "comparison arms saw distinct evidence requirements",
        )
        pair = (direct, a2m)
        by_family[direct["family"]].append(pair)
        by_condition[direct["family"]][direct["mode"]].append(pair)
    return {
        "by_family": {family: _paired_metrics(pairs) for family, pairs in sorted(by_family.items())},
        "by_family_and_condition": {
            family: {mode: _paired_metrics(pairs) for mode, pairs in sorted(conditions.items())}
            for family, conditions in sorted(by_condition.items())
        },
    }
