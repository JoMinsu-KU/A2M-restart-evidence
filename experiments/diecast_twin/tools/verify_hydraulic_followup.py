"""Reconstruct every measurement, residual hint and diagnosis score without an API call."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from control.hydraulic_residual import numerical_policy, rank_candidates
from tools.compare_meters import save_json


def read(path):
    return json.loads(path.read_bytes())


def check(test, name):
    if not test:
        raise ValueError(f"Audit mismatch: {name}")


def audit(run):
    fixture = run.parents[1]/"input.json"
    public = read(fixture)["public"]
    gold = read(fixture)["private"]["gold_by_id"]
    spec, summary = read(run/"manifest.json"), read(run/"summary.json")
    check(sha256(fixture.read_bytes()).hexdigest() == spec["input_sha256"], "frozen inputs")
    check(summary["complete"] and summary["frozen_code_intact"], "completion")
    healthy = public["normal_calibration"]["measurements"]
    by_id = {r["id"]:r for r in public["references"]}
    references = [by_id[name] for name in spec["reference_order"]]
    candidates = {c["id"]: c["measurements"] for c in public["candidates"]}
    counts, answer_ids = Counter(), set()
    probes = 0
    for case, arm, repeat in spec["ordered_jobs"]:
        row = read(run/f"{case}-{arm}-{repeat}.json")
        check(row["status"] == "completed" and row["instructions"] == spec["instructions"], "model status or prompt")
        panels = {}
        steps = row["model_steps"]
        check(row["trace"][0]["arguments"] == {"panel":"pressure"} and len(row["trace"]) <= 3, "budget")
        for i, event in enumerate(row["trace"]):
            p = event["arguments"]["panel"]
            check(event["tool"] == "inspect_panel", "tool name")
            if p in panels:
                result = {"error":"panel_already_observed"}
            else:
                panels[p] = candidates[case][p]
                result = {"panel":p,"query":panels[p],"healthy":healthy[p],
                          "archives":[{"example":f"R{j+1:02d}","measurements":ref["measurements"][p],
                                       "degraded":ref["components"]} for j,ref in enumerate(references)]}
                if arm == "archive_plus_residual":
                    # The lookup receives only already-observed panels of the test cycle.
                    result["residual_aid"] = rank_candidates(healthy, references, list(panels), panels)
            check(result == event["result"], "evidence returned")
            if i == 0:
                check(row["initial_task"] == spec["task_prefix"]+json.dumps(result, ensure_ascii=False), "initial exposure")
            else:
                check(steps[i-1]["tool"] == "inspect_panel" and steps[i-1]["arguments"] == {"panel":p}
                      and steps[i-1]["result"] == result, "live tool response")
            probes += 1
        check(len(steps) == row["api_calls"] == len(row["trace"]), "API call accounting")
        ids = [step["response_id"] for step in steps]
        check(all(ids) and len(set(ids)) == len(ids) and not answer_ids.intersection(ids), "unique API responses")
        answer_ids.update(ids)
        check(steps[-1]["tool"] == "submit_diagnosis", "finish")
        actual, expected = set(steps[-1]["arguments"]["components"]), set(gold[case])
        check(actual == set(row["predicted"]), "reported prediction")
        score = {"exact":actual == expected,"tp":len(actual & expected),"fp":len(actual-expected),"fn":len(expected-actual)}
        check(score == row["score"], "recomputed case score")
        for field, val in score.items():
            counts[arm,repeat,field] += val
    for arm, repeats in summary["arms"].items():
        for record in repeats:
            check(all(counts[arm,record["repeat"],f] == record[f] for f in ("exact","tp","fp","fn")), "summary")
    for mode, baseline in summary["numerical_policy"].items():
        for case, stored in baseline["per_case"].items():
            policy = numerical_policy(healthy,references,candidates[case],adaptive=mode=="adaptive")
            check(policy["panels"] == stored["panels"] and policy["predicted"] == stored["predicted"], "numerical comparator")
    result = {"status":"passed", "model_calls_made_by_verifier":0, "cases":len(candidates),
              "diagnoses":len(spec["ordered_jobs"]), "validated_model_responses":len(answer_ids),
              "reconstructed_panel_outputs":probes, "checked": ["blinded inputs","acquired-only residuals",
              "common pressure observation","official API transcripts","scores","numerical baselines"]}
    save_json(run/"audit.json", result)
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("run", type=Path)
    print(json.dumps(audit(p.parse_args().run.resolve())))
