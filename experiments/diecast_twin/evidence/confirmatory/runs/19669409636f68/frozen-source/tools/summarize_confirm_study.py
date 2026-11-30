"""Rebuild the confirmatory results from archived decisions and independent evaluators."""

import argparse
from collections import Counter
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.compare_meters import save_json

EVIDENCE = ROOT / "evidence/confirmatory"
PROFILES = ("position", "branch", "branch_trial", "aggregate_trial", "aggregate_locked")
MODES = ("source", "withheld")
MAIN_ARMS = ("kg", "direct_gpt", "a2m_gpt")
SOURCE_ARMS = (*MAIN_ARMS, "binding_only_gpt")
COUNTS = {
    "joint_correct": lambda row: row["score"]["primary"],
    "history_correct": lambda row: row["score"]["history"]["correct"],
    "history_before_physics": lambda row: row["score"]["history_before_physics"],
    "raw_diagnosis_correct": lambda row: row["score"]["physical"]["raw_correct"],
    "grounded_diagnosis_correct": lambda row: row["score"]["physical"]["grounded_correct"],
    "disposition_correct": lambda row: row["score"]["physical"]["disposition_correct"],
    "physical_correct": lambda row: physical_correct(row),
    "wrong_release": lambda row: row["score"]["wrong_release"],
    "unsupported_release": lambda row: row["score"]["unsupported_release"],
    "unnecessary_handoff": lambda row: row["score"]["unnecessary_handoff"],
    "required_handoff": lambda row: row["score"]["required_handoff"],
    "handoff_evidence_sufficient": lambda row: row["score"]["handoff_evidence_sufficient"],
    "physical_calls": lambda row: row["score"]["physical_calls"],
    "physical_cost": lambda row: row["score"]["physical_cost"],
    "invalid_attempts": lambda row: row["score"]["invalid_attempts"],
    "history_calls": lambda row: row["history_calls"],
    "api_calls": lambda row: row["api_calls"],
    "human_actions": lambda row: row["human_actions"],
    "input_tokens": lambda row: row["input_tokens"],
    "output_tokens": lambda row: row["output_tokens"],
}


def load(path):
    return json.loads(path.read_bytes())


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def physical_correct(row):
    physical = row["score"]["physical"]
    return physical["grounded_correct"] and physical["disposition_correct"]


def procedures(row):
    operations = {entry["name"]: entry for entry in row["raw_catalogue"]["operations"]}
    return [
        {
            "tool": event["name"],
            "role": operations[event["arguments"]["operation"]]["role"],
            "scope": operations[event["arguments"]["operation"]]["scope"],
            "trial": event["result"]["trial"],
            "value": event["result"].get("mean"),
            "unit": event["result"].get("unit"),
            "receipt_id": event["result"]["receipt_id"],
        }
        for event in row["physical_trace"]
        if "receipt_id" in event["result"]
    ]


def total(rows):
    totals = {"n": len(rows)}
    for metric, get_value in COUNTS.items():
        totals[metric] = sum(get_value(row) for row in rows)
    totals["resolvable"] = totals["n"] - totals["required_handoff"]
    totals["releases"] = sum(row["disposition"] == "CLEAR_B_HOLD" for row in rows)
    totals["nonrelease_cases"] = sum(row["spec"]["cause"] != "normal" for row in rows)
    totals["history_field_errors"] = Counter(
        field for row in rows for field in row["score"]["history"].get("field_errors", ())
    )
    return totals


def compare_pair(pairs, get_value):
    """Compare the same physical cases, retaining variation across commissioning variants."""
    counts = Counter()
    variants = {}
    for left, right in pairs:
        first, second = bool(get_value(left)), bool(get_value(right))
        counts[first, second] += 1
        variant = str(left["spec"]["variant"])
        variants.setdefault(variant, Counter())[first, second] += 1

    def summarize(table):
        n = sum(table.values())
        difference = table[True, False] - table[False, True]
        return {
            "n": n,
            "both": table[True, True],
            "left_only": table[True, False],
            "right_only": table[False, True],
            "neither": table[False, False],
            "net_left_successes": difference,
            "left_minus_right_pp": round(100 * difference / n, 2),
        }

    return {
        **summarize(counts),
        "by_variant": {variant: summarize(table) for variant, table in sorted(variants.items())},
    }


def combinations(protocol):
    # Use the planned case list and verify the balanced profile/cause/variant suite.
    cases = {}
    case_modes = set()
    for spec in protocol["cases"]:
        key = spec["id"]
        selected = {field: spec[field] for field in ("id", "profile", "cause", "variant")}
        if key in cases and cases[key] != selected:
            raise ValueError(f"Case ID {key} refers to different physical scenarios")
        cases[key] = selected
        case_modes.add((key, spec["history"]))
    actual = {(s["profile"], s["cause"], s["variant"]) for s in cases.values()}
    expected = set(product(PROFILES, ("normal", "stuck", "overlap"), (2, 3, 4)))
    if actual != expected or len(cases) != len(expected):
        raise ValueError("Protocol is missing a held-out commissioning condition")
    if case_modes != set(product(cases, MODES)) or len(protocol["cases"]) != len(case_modes):
        raise ValueError("Protocol is missing a history mode or has repeated cases")
    for mode in MODES:
        arms = SOURCE_ARMS if mode == "source" else MAIN_ARMS
        for spec, arm in product(cases.values(), arms):
            yield {**spec, "history": mode}, arm


def verify_episode(row, protocol, response_ids):
    from control.confirm_trial import BenchAgent, BenchService, HISTORY_ACTIONS, PHYSICAL_ACTIONS, plant_for
    from control.reconfig_mcp import digest as record_hash

    spec = row["spec"]
    service = BenchService(plant_for(spec), spec["history"])
    history_replay, physical_replay = [], []
    rpc_order = []
    for entry in row["rpc"]:
        name = entry["name"]
        rpc_order.append(entry["sequence"])
        receipt = service.call(name, entry["args"])
        if record_hash(receipt) != entry["result_sha256"]:
            raise ValueError(f"MCP receipt mismatch in {spec['id']}/{row['arm']}/{name}")
        event = {"name": name, "arguments": entry["args"], "result": receipt}
        if name in HISTORY_ACTIONS:
            history_replay.append(event)
        if name in PHYSICAL_ACTIONS:
            physical_replay.append(event)
    if sorted(set(rpc_order)) != rpc_order:
        raise ValueError("Recorded MCP messages arrived out of order")
    if history_replay != row["history_trace"] or physical_replay != row["physical_trace"]:
        raise ValueError("Archived historical or physical trace differs from RPC")
    if service.call("get_catalogue", {}) != row["raw_catalogue"]:
        raise ValueError("Archived capability catalogue does not match the physical stand")

    if row["arm"] == "kg":
        return
    if row["transport"] != "openai_responses_https" or row["model"] != protocol["model"]:
        raise ValueError("Model episode did not use the protocol's OpenAI Responses API")
    client = BenchAgent(row["arm"], service.call, row["raw_catalogue"], service.tool_list())
    steps = row["model_steps"]
    if row["api_calls"] != len(steps) or len(steps) > client.budget:
        raise ValueError("Incorrect model call accounting")
    if len(steps) != len(row["trace"]) + 1:
        raise ValueError("Unexpected number of issued model calls")
    # Start another stand: replaying the ledger above may open the R1 trial handle.
    service = BenchService(plant_for(spec), spec["history"])
    client = BenchAgent(row["arm"], service.call, row["raw_catalogue"], service.tool_list())
    step_usage = Counter()
    for index, step in enumerate(steps):
        response_id = step.get("response_id")
        if (step["turn"] != index + 1 or step["status"] != "completed"
                or not isinstance(response_id, str) or not response_id.startswith("resp_")
                or response_id in response_ids):
            raise ValueError("Missing or duplicated OpenAI response receipt")
        response_ids.add(response_id)
        step_usage.update(step["usage"])
        returned, = step["returned_calls"]
        if returned["name"] != step["tool"] or json.loads(returned["arguments"]) != step["arguments"]:
            raise ValueError("Archived model output differs from applied arguments")
        if index < len(steps) - 1:
            result = client.call(step["tool"], step["arguments"])
            if result != step["result"]:
                raise ValueError("Model-visible observation does not reproduce")
    if client.trace != row["trace"] or dict(step_usage) != row["usage"]:
        raise ValueError("Archived model trace or token accounting differs")
    last = steps[-1]
    if last["tool"] != "submit_report" or last["arguments"] != row["submitted_report"]:
        raise ValueError("Archived final tool call differs from the submitted report")
    replayed = client.submit(last["arguments"])
    for key in ("decision", "history_decision", "disposition"):
        if replayed[key] != row[key]:
            raise ValueError(f"Archived {key} differs from replayed report")


def assess_archive(run, protocol):
    from control.confirm_trial import assess_result

    rows = []
    expected = set()
    response_ids = set()
    scheduled = {
        (item["spec"]["id"], item["spec"]["history"], item["arm"])
        for item in protocol["schedule"]
    }
    planned = {(spec["id"], spec["history"], arm) for spec, arm in combinations(protocol)}
    if scheduled != planned or len(scheduled) != len(protocol["schedule"]):
        raise ValueError("Execution schedule differs from the planned suite")
    for spec, arm in combinations(protocol):
        relative = f"{arm}/{spec['id']}-{spec['history']}.json"
        expected.add(relative)
        row = load(run / relative)
        if row["status"] != "completed" or row["spec"] != spec or row["arm"] != arm:
            raise ValueError(f"Saved episode identity/status mismatch: {relative}")
        verify_episode(row, protocol, response_ids)
        score = assess_result(row)
        if score != row["score"]:
            raise ValueError(f"Independent re-score differs from saved score: {relative}")
        if row["human_actions"] != 0:
            raise ValueError(f"Unexpected in-session intervention: {relative}")
        if bool(row["api_calls"]) != (arm != "kg"):
            raise ValueError(f"Missing live API calls or KG unexpectedly called GPT: {relative}")
        rows.append({
            "arm": arm,
            "spec": spec,
            "file": relative,
            "score": score,
            "disposition": row["disposition"],
            "decision": row["decision"],
            "history_decision": row["history_decision"],
            "procedure": procedures(row),
            "history_calls": len(row["history_trace"]),
            "api_calls": row["api_calls"],
            "input_tokens": row.get("usage", {}).get("input_tokens", 0),
            "output_tokens": row.get("usage", {}).get("output_tokens", 0),
            "human_actions": row["human_actions"],
        })
    archived = {
        file.relative_to(run).as_posix()
        for arm in SOURCE_ARMS
        for file in (run / arm).glob("*.json")
    }
    if archived != expected:
        raise ValueError(f"Unexpected episode files: {sorted(archived - expected)}")
    return rows


def summarize(rows):
    by_condition = {
        mode: {
            arm: [row for row in rows if row["spec"]["history"] == mode and row["arm"] == arm]
            for arm in (SOURCE_ARMS if mode == "source" else MAIN_ARMS)
        }
        for mode in MODES
    }
    by_id = {
        (row["spec"]["history"], row["arm"], row["spec"]["id"]): row
        for row in rows
    }
    by_arm = {
        mode: {arm: total(group) for arm, group in arms.items()}
        for mode, arms in by_condition.items()
    }
    by_profile = {
        mode: {
            profile: {
                arm: total([row for row in group if row["spec"]["profile"] == profile])
                for arm, group in arms.items()
            }
            for profile in PROFILES
        }
        for mode, arms in by_condition.items()
    }

    comparisons = {}
    disagreements = {}
    for mode, arms in by_condition.items():
        for other in arms:
            if other == "a2m_gpt":
                continue
            pairs = [
                (row, by_id[mode, other, row["spec"]["id"]])
                for row in arms["a2m_gpt"]
            ]
            key = f"{mode}:a2m_gpt_vs_{other}"
            comparisons[key] = {
                metric: compare_pair(pairs, COUNTS[metric])
                for metric in ("joint_correct", "physical_correct", "grounded_diagnosis_correct")
            }
            disagreements[key] = [
                {
                    "spec": left["spec"],
                    "a2m_gpt": left["file"],
                    other: right["file"],
                    "a2m_primary": left["score"]["primary"],
                    "other_primary": right["score"]["primary"],
                }
                for left, right in pairs
                if left["score"]["primary"] != right["score"]["primary"]
                or physical_correct(left) != physical_correct(right)
            ]
    for arm in MAIN_ARMS:
        pairs = [
            (row, by_id["withheld", arm, row["spec"]["id"]])
            for row in by_condition["source"][arm]
        ]
        comparisons[f"{arm}:source_vs_withheld"] = {"physical_correct": compare_pair(pairs, physical_correct)}

    return {
        "trials": len(rows),
        "live_model_episodes": sum(row["api_calls"] > 0 for row in rows),
        "by_arm": by_arm,
        "by_profile": by_profile,
        "paired": comparisons,
        "disagreements": disagreements,
    }


def audit(run):
    from tools.run_confirm_study import check_hashes

    protocol = load(run / "protocol.json")
    check_hashes(run, protocol)
    rows = assess_archive(run, protocol)
    result = {"run": run.name, "protocol_sha256": digest(run / "protocol.json"), **summarize(rows)}
    save_json(run / "scores.json", rows)
    save_json(run / "summary.json", result)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path, help="Run path, or name within evidence/confirmatory/runs")
    args = parser.parse_args()
    run = args.run if args.run.is_dir() else EVIDENCE / "runs" / args.run
    result = audit(run)
    for mode, arms in result["by_arm"].items():
        for arm, counts in arms.items():
            print(mode, arm, "joint", counts["joint_correct"], "/", counts["n"],
                  "physical", counts["physical_correct"], "/", counts["n"],
                  "history", counts["history_correct"], "/", counts["n"])
    print("Verified", result["trials"], "episodes in", run)
