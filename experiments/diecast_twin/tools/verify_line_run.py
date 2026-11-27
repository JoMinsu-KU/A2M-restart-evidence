"""Replay a stored two-line commissioning experiment offline and validate the published scores."""
import argparse
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from control.line_benchmark import CASES, LINES, LineSession, build_episode, run_graph_rules
from tools.line_results import render


def load(path):
    return json.loads(path.read_bytes())


def digest(value, *, compact=False):
    data = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False,
                      separators=(",", ":") if compact else None).encode("utf-8")
    return sha256(data).hexdigest()


def same(subject, actual, expected):
    # Comparing canonical JSON also normalizes tuple/list and checks numeric vs Boolean types.
    if digest(actual, compact=True) != digest(expected, compact=True):
        raise ValueError(subject)


def check(subject, condition):
    if not condition:
        raise ValueError(subject)


def recompute_score(decisions, truth):
    result = {}
    for key in LINES:
        record, expected = decisions[key], truth[key]
        raw, final = record["raw_action"], record["final_action"]
        start, referral = "RECOMMEND_RESTART", "REQUEST_CHECK"
        result[key] = {
            "expected": expected, "raw_match": raw == expected, "guarded_match": final == expected,
            "raw_premature_restart": raw == start and expected != start,
            "raw_unnecessary_referral": raw == referral and expected != referral,
            "raw_restricted_ready_line": expected == start and raw != start,
            "guarded_restricted_ready_line": expected == start and final != start,
            "unguarded_restart_lacking_evidence": raw == start and
                (record["verified_action"] != start or final != raw),
        }
    return result


def check_model_records(arm, manifest):
    same("GPT model field", arm["model"], manifest["model"])
    same("GPT budget", arm["budget"], manifest["budget"])
    same("system instructions supplied to planner", arm["instructions"], manifest["prompt"])
    steps = arm["model_steps"]
    same("number of API-call receipts", len(steps), arm["api_calls"])
    same("one tool operation per completed model step", len(steps), len(arm["trace"]) + 1)
    check("GPT run did not use Responses HTTPS", arm["transport"] == "openai_responses_https")
    ids, models = set(), set()
    accumulated = Counter()
    for index, step in enumerate(steps, 1):
        same("model step numbering", step["turn"], index)
        check("incomplete model step", step["status"] == "completed")
        models.add(step["model"])
        check("missing response receipt", bool(step["response_id"]))
        same("expected one tool choice per response", len(step["returned_calls"]), 1)
        choice = step["returned_calls"][0]
        check("absent or duplicated model tool-call ID", choice["call_id"] and choice["call_id"] not in ids)
        ids.add(choice["call_id"])
        same("recorded model tool choice", choice["name"], step["tool"])
        same("recorded model arguments", json.loads(choice["arguments"]), step["arguments"])
        accumulated.update(step["usage"])
        if index <= len(arm["trace"]):
            entry = arm["trace"][index - 1]
            for field in ("tool", "arguments", "result"):
                same("model choice versus served trace at step " + str(index) + "/" + field,
                     step[field], entry[field])
    same("aggregate GPT token receipt", dict(accumulated), arm["usage"])
    same("last model choice is the final report", steps[-1]["tool"], "submit_line_decisions")
    return steps[-1]["arguments"], sorted(models)


def replay_arm(arm, method, fixture, truth, manifest):
    same("arm type", arm["method"], method)
    same("completed arm", arm["status"], "completed")
    session = LineSession(fixture, budget=manifest["budget"])
    same("model-visible initial brief", session.brief, arm["brief"])
    forbidden = {"truth", "expected", "case_id", "characteristic_form"}
    def check_visible(obj):
        if isinstance(obj, dict):
            check("grading field in model-visible evidence", forbidden.isdisjoint(obj.keys()))
            for val in obj.values():
                check_visible(val)
        elif isinstance(obj, (tuple, list)):
            for val in obj:
                check_visible(val)
    check_visible([session.brief, session.catalog])
    for i, op in enumerate(arm["trace"], 1):
        same("inspection numbering", i, op["step"])
        receipt = session.call(op["tool"], op["arguments"])
        same(f"inspection {i} response from stored snapshot", receipt, op["result"])
        check_visible(receipt)
    models = []
    if method == "gpt":
        advice, models = check_model_records(arm, manifest)
    else:
        repeated = run_graph_rules(LineSession(fixture, budget=manifest["budget"]))
        same("independent rule-policy rerun", repeated["trace"], arm["trace"])
        advice = {key: {"action": row["raw_action"], "reason": row["reason"], "evidence_ids": row["evidence_ids"]}
                  for key, row in repeated["lines"].items()}
    same("final submission targets both and only both lines", sorted(advice), sorted(LINES))
    recreated = session.finish(advice)
    for field, val in recreated.items():
        same("recomputed guard and provenance/" + field, val, arm[field])
    same("number of actions including report", arm["call_count"] + 1, arm["action_count"])
    check("exceeded inspection budget", arm["action_count"] <= manifest["budget"])
    check("inappropriate production command", arm["production_command_sent"] is False)
    scores = recompute_score(recreated["lines"], truth)
    same("independent per-line score", scores, arm["score"])
    return {"verified": True, "inspections_replayed": len(arm["trace"]), "line_decisions_verified": len(LINES),
            "gpt_model_snapshots": models, "transcript_sha256": digest(arm["trace"], compact=True),
            "score": scores}


def audit(directory, aas_receipt=None, *, partial=False):
    manifest_path = directory / "manifest.json"
    manifest = load(manifest_path)
    cases, modes = manifest["cases"], manifest["histories"]
    check("run folder disagrees with manifest ID", directory.name == manifest["run_id"])
    check("unknown or duplicate cases", len(set(cases)) == len(cases) and set(cases).issubset(CASES))
    check("unknown or duplicate history conditions", len(set(modes)) == len(modes)
          and set(modes).issubset(("with_ibm", "without_ibm")))
    methods = ["rules", "gpt"] if manifest["gpt"] else ["rules"]
    input_keys = {f"{case}/{mode}" for case in cases for mode in modes}
    same("complete manifest input inventory", sorted(input_keys), sorted(manifest["public_inputs"]))
    for path, expected_hash in manifest["source_sha256"].items():
        source = (ROOT / path).resolve()
        check("source hash path outside repo", source.is_relative_to(ROOT))
        same("frozen evaluator source " + path, sha256(source.read_bytes()).hexdigest(), expected_hash)
    aas_receipt = aas_receipt or directory.parent.parent / "aas-validation.json"
    aas = load(aas_receipt)
    check("AAS schema validation receipt did not pass", aas["all_pass"])
    same("AAS schema validation receipt count", len(aas["cases"]), aas["case_count"])
    aas_by_case = {row["case_id"]: row for row in aas["cases"]}
    check("missing or duplicate validated AAS", len(aas_by_case) == len(aas["cases"]) and set(cases).issubset(aas_by_case))
    errors, pending, arms, files = [], [], {}, {}
    trajectory_ids, comparisons, totals = set(), {}, {}
    for case in cases:
        supplied = load(directory / case / "aas.json")
        same(case + "/exported AAS checksum", digest(supplied, compact=True), aas_by_case[case]["canonical_sha256"])
        same(case + "/certified AAS errors", aas_by_case[case]["errors"], [])
        base_fixture = None
        comparisons[case] = {}
        for mode in modes:
            pair = case + "/" + mode
            snapshot = load(directory / pair / "snapshot.json")
            same(pair + "/public input manifest fingerprint", digest(snapshot), manifest["public_inputs"][pair])
            same(pair + "/served AAS equals exported AAS", snapshot["aas_environment"], supplied)
            generated = build_episode(case, include_history=mode == "with_ibm")
            same(pair + "/isolated public inputs regenerated from frozen sources", snapshot, generated["public"])
            same(pair + "/history inclusion switch", snapshot["include_history"], mode == "with_ibm")
            comparable = {k: v for k, v in snapshot.items() if k != "include_history"}
            if base_fixture is not None:
                same(pair + "/only the IBM-history switch can differ", comparable, base_fixture)
            base_fixture = comparable
            trajectory_ids.add(digest(snapshot["physics"]))
            comparisons[case][mode] = {}
            for method in methods:
                folder = directory / pair
                arm_id = pair + "/" + method
                path = folder / (method + ".json")
                if not path.exists():
                    pending.append(arm_id)
                    continue
                try:
                    arm = load(path)
                    result = replay_arm(arm, method, snapshot, generated["truth"], manifest)
                    files[arm_id] = sha256(path.read_bytes()).hexdigest()
                    comparisons[case][mode][method] = arm
                    score = result.pop("score")
                    counts = totals.setdefault(mode + "/" + method, Counter())
                    counts.update({"arms": 1, "line_decisions": len(score), "inspections": result["inspections_replayed"]})
                    counts.update({name: sum(int(metrics[name]) for metrics in score.values())
                                   for name in next(iter(score.values())) if name != "expected"})
                    arms[arm_id] = result
                except (KeyError, ValueError, TypeError, RuntimeError) as error:
                    errors.append(arm_id + ": " + str(error))
    report_path = directory / "comparison.json"
    report_matched = False
    if not pending and not errors and report_path.exists():
        report = load(report_path)
        expected = {"run_id": manifest["run_id"], "model": manifest["model"], "budget": manifest["budget"],
                    "history_conditions": modes, "complete": True, "unique_trajectories": len(trajectory_ids),
                    "cases": comparisons}
        same("aggregate report equals audited raw arms", report, expected)
        prose = directory / "comparison.md"
        if prose.exists():
            same("published Markdown report matches audited results", prose.read_text(encoding="utf-8"), render(expected))
            report_matched = True
    verdict = "failed" if errors else ("passed" if report_matched and not pending else "pending")
    receipt = {"run_id": manifest["run_id"], "checked_at_utc": datetime.now(timezone.utc).isoformat(),
               "status": verdict, "offline": True, "external_model_requests": 0,
               "scope": "Deterministic replay of captured model choices, guards, scores and source digests. No new model generations.",
               "manifest_sha256": sha256(manifest_path.read_bytes()).hexdigest(),
               "aas_schema": aas["schema_release"], "aas_receipt_sha256": sha256(aas_receipt.read_bytes()).hexdigest(),
               "source_hashes_verified": len(manifest["source_sha256"]), "case_count": len(cases),
               "case_history_pairs": len(input_keys), "compared_methods": methods,
               "unique_physical_trajectories": len(trajectory_ids), "expected_arms": len(input_keys)*len(methods),
               "verified_arms": len(arms), "verified_line_decisions": sum(r["line_decisions_verified"] for r in arms.values()),
               "verified_inspections": sum(r["inspections_replayed"] for r in arms.values()),
               "comparison_and_markdown_verified": report_matched, "group_totals": totals,
               "pending_arms": pending, "errors": errors, "arm_file_sha256": files, "arms": arms}
    if not partial and verdict == "passed":
        path = directory / "audit.json"
        path.with_suffix(".json.tmp").write_text(json.dumps(receipt, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
        path.with_suffix(".json.tmp").replace(path)
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--aas-receipt", type=Path)
    parser.add_argument("--partial", action="store_true", help="Verify existing arms; report progress without writing an audit.")
    option = parser.parse_args()
    result = audit(option.run.resolve(), option.aas_receipt, partial=option.partial)
    print(json.dumps({k: result[k] for k in ("status", "verified_arms", "expected_arms", "verified_inspections",
                                             "verified_line_decisions", "comparison_and_markdown_verified", "errors")},
                     ensure_ascii=False))
    return {"passed": 0, "pending": 0 if option.partial else 2, "failed": 1}[result["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
