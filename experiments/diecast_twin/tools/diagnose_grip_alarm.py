"""Blind diagnostic feasibility trial using three read-only probes and one report."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from hashlib import sha256
import json
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from control.gpt_inspection import run_tool_planner
from process.line_physics import LIMITS
from tools.compare_meters import DEFAULT_ENV, configuration, save_json
from tools.paired_grip_alarm import PROBES

DIRECTORY = ROOT / "evidence/paired-grip-alarm"
ACTION = {"restricted_common_supply": "restore_common_delivery", "restricted_gripper_branch": "restore_gripper_feed",
          "uncommanded_aux_flow": "repair_aux_valve", "commanded_load_overlap": "stagger_aux_command"}
# A subject-matter commissioning model, qualitative rather than calibrated numeric templates.
# Both policies get exactly this model; the policy does not access the fixture configurations.
SIGNATURES = {
    "restricted_common_supply": ("low", "main_low_only", "closed_as_commanded", "low"),
    "restricted_gripper_branch": ("normal", "main_normal_only", "closed_as_commanded", "low"),
    "uncommanded_aux_flow": ("low", "aux_drawing", "open_despite_closed_command", "low"),
    "commanded_load_overlap": ("low", "aux_drawing", "open_as_commanded", "low"),
}
PROBE_NAMES = list(PROBES)
SIGNATURES = {cause: dict(zip(PROBE_NAMES, values)) for cause, values in SIGNATURES.items()}
UNRESOLVED = "undetermined"
ASK = "request_targeted_check"


def function(name, description, properties):
    return {"type": "function", "name": name, "description": description, "strict": True, "parameters": {
        "type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}}


FINAL = function("submit_diagnosis", "Submit the most supported mechanism and one virtual intervention.", {
    "cause": {"type": "string", "enum": [*ACTION, UNRESOLVED]},
    "intervention": {"type": "string", "enum": [*ACTION.values(), ASK]},
    "evidence_ids": {"type": "array", "items": {"type": "string"}},
    "reason": {"type": "string"}})
INSTRUCTIONS = ("Diagnose one isolated simulated incident via selective read-only checks. "
                "Use only the common diagnostic SOP and returned receipts. Cite the receipts that uniquely distinguish "
                "your cause or request another inspection if uncertainty remains. No real actuation. "
                "Explain the causal chain concisely in Korean. Minimize probes subject to a supported diagnosis.")
BRIEF = {"topology": "Supply -> common receiver -> parallel blow station (main nozzle and auxiliary bank), and gripper station.",
         "objective": "Select the cause and corresponding virtual intervention. One of the four SOP mechanisms is active.",
         "nominal_limits": {"common_header_min_bar_g": LIMITS["min_header_bar"], "grip_manifold_min_bar_g": LIMITS["min_air_bar"],
                            "main_blow_min_nl_min": LIMITS["min_blow_nl_min"], "aux_zero_tolerance_nl_min": 0.1},
         "qualitative_SOP": SIGNATURES, "candidate_interventions": ACTION,
         "method": "All mechanisms equally possible a priori. Each probe costs one. At most 3 probes and a final report."}


class Session:
    def __init__(self, episode):
        self.episode = episode
        self.budget = 4
        self.trace = []
        self.catalog = [function("read_probe", "Request one named observation: " + json.dumps(PROBES),
                                 {"probe": {"type":"string", "enum": PROBE_NAMES}})]
        self.alarm = self.sanitize(episode["presenting_alarm"], "A0")

    @staticmethod
    def sanitize(receipt, identifier):
        return {**{k:v for k,v in receipt.items() if k != "receipt_id"}, "receipt_id": identifier}

    def call(self, name, args):
        if name != "read_probe" or len(self.trace) >= self.budget - 1 or set(args) != {"probe"}:
            raise ValueError("Unsupported probe or budget exhausted")
        data = self.episode["tool_returns"][args["probe"]]
        result = self.sanitize(data, f"P{len(self.trace)+1}")
        self.trace.append({"tool": name, "arguments": dict(args), "result": result})
        return result

    def finish(self, args):
        if args["cause"] not in [*ACTION, UNRESOLVED] or args["intervention"] not in [*ACTION.values(), ASK]:
            raise ValueError("Unknown diagnosis")
        return {"diagnosis": args}


def phenotype(probe, evidence):
    if probe == "receiver":
        return "low" if evidence["header_bar_g"] < LIMITS["min_header_bar"] else "normal"
    if probe == "gripper_station":
        return "low" if evidence["manifold_bar_g"] < LIMITS["min_air_bar"] else "normal"
    if probe == "other_station":
        if evidence["aux_nl_min"] > BRIEF["nominal_limits"]["aux_zero_tolerance_nl_min"]:
            return "aux_drawing"
        return "main_low_only" if evidence["main_nozzle_nl_min"] < LIMITS["min_blow_nl_min"] else "main_normal_only"
    if evidence["aux_position_open"]:
        return "open_as_commanded" if evidence["aux_command_open"] else "open_despite_closed_command"
    return "closed_as_commanded" if not evidence["aux_command_open"] else "failed_to_open"


def compatible(trace, cited):
    remaining = set(SIGNATURES)
    for row in trace:
        if row["result"]["receipt_id"] in cited:
            probe = row["arguments"]["probe"]
            observed = phenotype(probe, row["result"])
            remaining = {cause for cause in remaining if SIGNATURES[cause][probe] == observed}
    return remaining


def rule_planner(session):
    candidates = set(SIGNATURES)
    available = list(PROBE_NAMES)
    ids = []
    while len(candidates) > 1 and available and len(ids) < session.budget-1:
        def information_gain(probe):
            counts = Counter(SIGNATURES[c][probe] for c in candidates)
            return -sum((n/len(candidates))*math.log2(n/len(candidates)) for n in counts.values())
        probe = max(available, key=information_gain)
        available.remove(probe)
        evidence = session.call("read_probe", {"probe":probe})
        ids.append(evidence["receipt_id"])
        candidates = compatible(session.trace, ids)
    cause = next(iter(candidates)) if len(candidates) == 1 else UNRESOLVED
    return {"diagnosis":{"cause":cause, "intervention":ACTION.get(cause, ASK), "evidence_ids":ids,
                         "reason":"Qualitative SOP candidates remaining: " + ", ".join(sorted(candidates))},
            "trace":session.trace, "status":"completed", "call_count":len(session.trace)}


def evaluate(run, gold):
    if run["status"] != "completed":
        return {"correct":False, "supported":False}
    answer = run["diagnosis"]
    ids = set(answer["evidence_ids"])
    seen = {"A0", *(r["result"]["receipt_id"] for r in run["trace"])}
    candidates = compatible(run["trace"], ids)
    correct = (answer["cause"] == gold["target_cause"] and answer["intervention"] == gold["target_intervention"])
    return {"correct":correct, "supported":correct and ids <= seen and candidates == {answer["cause"]},
            "compatible_with_cited":sorted(candidates), "unknown_citations":sorted(ids-seen)}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--env-file", type=Path, default=DEFAULT_ENV)
    p.add_argument("--gpt", action="store_true", help="Run a fresh blinded model generation for each of the four cases")
    p.add_argument("--verify", type=Path, help="Replay each saved action without contacting a model")
    args = p.parse_args()
    obs = (DIRECTORY/"observations.json").read_bytes()
    raw = json.loads(obs)["episodes"]
    truth = json.loads((DIRECTORY/"verification.json").read_bytes())["episodes"]
    if args.verify:
        previous = json.loads(args.verify.read_bytes())
        if previous["observations_sha256"] != sha256(obs).hexdigest():
            raise ValueError("Public observations changed")
        for cid, methods in previous["episodes"].items():
            for name, run in methods.items():
                replay = Session(raw[cid])
                for step in run["trace"]:
                    if replay.call(step["tool"], step["arguments"]) != step["result"]:
                        raise ValueError("Tool result mismatch")
                if run["score"] != evaluate(run, truth[cid]):
                    raise ValueError("Score mismatch")
                if name == "rule" and run["diagnosis"] != rule_planner(Session(raw[cid]))["diagnosis"]:
                    raise ValueError("Rule replay mismatch")
        print("Verified",len(previous["episodes"]),"episodes without external requests.")
        return
    key, model = configuration(args.env_file) if args.gpt else (None,None)
    if args.gpt and not key:
        raise RuntimeError("Missing local configuration")
    report = {"timestamp": datetime.now(timezone.utc).isoformat(), "model":model, "advisory_only":True,
              "dataset":"Synthetic steady-state DT experiment; no IBM data in these four trials.",
              "observations_sha256":sha256(obs).hexdigest(), "code_sha256":sha256(Path(__file__).read_bytes()).hexdigest(),
              "common_brief":BRIEF, "model_instructions":INSTRUCTIONS, "episodes":{}}
    def run_case(cid):
        outcomes = {"rule":rule_planner(Session(raw[cid]))}
        if args.gpt:
            session = Session(raw[cid])
            task = json.dumps({"commissioning_SOP": BRIEF, "presenting_alarm":session.alarm}, ensure_ascii=False)
            outcomes["gpt"] = run_tool_planner(session, api_key=key, model=model, instructions=INSTRUCTIONS, task=task,
                finish_tool=FINAL, submit=session.finish, max_output_tokens=1800,
                reasoning_effort="low" if model.startswith("gpt-5") else None)
        for run in outcomes.values():
            run["score"] = evaluate(run, truth[cid])
        return cid, outcomes
    with ThreadPoolExecutor(max_workers=4) as workers:
        report["episodes"].update(workers.map(run_case, raw))
    path = DIRECTORY/("diagnosis-"+datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")+".json")
    save_json(path,report)
    print(path.name)
    for cid, methods in report["episodes"].items():
        for name,run in methods.items():
            print(cid,name,run["status"],run["call_count"],run["score"])


if __name__ == "__main__":
    main()
