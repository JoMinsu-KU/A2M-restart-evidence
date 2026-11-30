"""Run an explicitly bounded local language-model planner over the A2M MCP tools.

Reads model weights in a separate CPU worker. The model sees only facts
returned by selected tools and chooses among grounded, still available calls.
The initial registry lookup is mandatory. It never sees the scenario label.
"""
import argparse
import asyncio
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from . import aas
from .client import PROJECT, StdioClient, upstream_client
from .cooling import CIRCUITS, DEFAULT_DURATION, PROCESS, SCENARIOS, CoolingRun
from .evaluate import record_capture, write_json
from .review import CHECK, EXPECTED, HOLD, RESTART, assess, decision


class Worker:
    def __init__(self, python, model, threads):
        self.command = [str(python), "-m", "control.llm_worker", "--model", str(model), "--threads", str(threads)]

    def __enter__(self):
        self.process = subprocess.Popen(self.command, cwd=PROJECT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        encoding="utf-8", errors="strict", text=True)
        try:
            self.identity = self.receive()
            if not self.identity.get("ready"):
                raise RuntimeError("Language model initialization failed")
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self

    def receive(self):
        line = self.process.stdout.readline()
        if not line:
            raise RuntimeError(f"Language model worker exited ({self.process.poll()}); see stderr.")
        return json.loads(line)

    def choose(self, prompt, options):
        self.process.stdin.write(json.dumps({"prompt": prompt, "options": options}) + "\n")
        self.process.stdin.flush()
        return self.receive()

    def __exit__(self, *args):
        self.process.stdin.close()
        try:
            self.process.wait(timeout=12)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        self.process.stdout.close()


def summarize_readings(instrument):
    rows = sorted(instrument["records"], key=lambda r: aas.instant(r["observed_at"]))
    items = [{"at": row["observed_at"], "context": row["context"], "valid": row["valid"],
              "flow_L_min": row["flow_lpm"]} for row in rows[-3:]]
    return {"branch": instrument["circuit"], "records_found": len(rows), "newest_three": items}


def supervised_action(candidate, evidence_action):
    if HOLD in (candidate, evidence_action):
        return HOLD
    if CHECK in (candidate, evidence_action):
        return CHECK
    return RESTART


def score(rows, field):
    return {"cases": len(rows),
            "reference_matches": sum(row[field] == EXPECTED[row["scenario"]] for row in rows),
            "unsupported_restart_recommendations": sum(row[field] == RESTART and EXPECTED[row["scenario"]] != RESTART
                                                       for row in rows)}


async def execute(client, worker, recover_target=False):
    trace, model_steps = [], []
    async def call(name, **arguments):
        result = await client.call(name, arguments)
        trace.append({"tool": name, "arguments": arguments, "result": result})
        return result
    def choose(prompt, options):
        reply = worker.choose(prompt, options)
        selected = reply["index"]
        model_steps.append({"prompt": prompt, "options": options, "selected_index": selected,
                            "candidate_logits": reply["candidate_logits"]})
        return selected

    registry = await call("check_available_processes")
    if not any(x["aas_name"] == PROCESS for x in registry["available"]):
        raise ValueError("Die-casting process is not registered")
    names = ["get_submodels", "get_maintenance"]
    index = choose("You operate an industrial maintenance assistant. The registry confirms a die casting cell. "
        "Before reviewing its return to production, choose which reference you will read first.",
        ["Read its manufacturing-process AAS and review policy", "Read the maintenance work order and identify the serviced branch"])
    if index == 1:
        names.reverse()
    references = {name: await call(name, process_name=PROCESS) for name in names}
    process, job = references["get_submodels"], references["get_maintenance"]
    policy = aas.child(process, "ReviewPolicy")
    lower, upper = aas.val(policy, "LowerFlow"), aas.val(policy, "UpperFlow")
    count, max_age = aas.val(policy, "RequiredConsecutiveSamples"), aas.val(policy, "MaxAgeSeconds")
    target = job["target_circuit"]
    channels = list(CIRCUITS)
    index = choose(f"Work order {job['work_order']} serviced cooling branch {target}. "
        "Which tool call retrieves measurements from that branch?",
        [f"Call get_circuit_observations for {c}" for c in channels])
    observed = {}
    branch = channels.pop(index)
    observed[branch] = await call("get_circuit_observations", circuit=branch)
    outcomes = [RESTART, CHECK, HOLD]
    options = ["Recommend restart for operator confirmation: valid target test samples all within the band.",
               "Request a new measurement: evidence for the serviced branch is missing, stale, or unreliable.",
               "Hold and inspect: recent valid measurements show the serviced branch outside its permitted flow band."]
    while True:
        evidence = [summarize_readings(v) for v in observed.values()]
        query = (f"The work order on {target} closed at {job['completed_at']}. Time now: {aas.val(process, 'EvaluatedAt')}. "
                 f"Chiller ready: {aas.val(process, 'ChillerReady')}. Require {count} consecutive post-maintenance circulation_test "
                 f"samples on {target} no older than {max_age} seconds, flow {lower} to {upper} L/min. "
                 f"Available sensor evidence: {json.dumps(evidence, separators=(',', ':'))}. Choose the next action.")
        menu = list(options)
        if channels:
            menu.append(f"Call get_circuit_observations for {channels[0]} before deciding.")
        selected = choose(query, menu)
        if selected < len(outcomes):
            raw = outcomes[selected]
            break
        branch = channels.pop()
        observed[branch] = await call("get_circuit_observations", circuit=branch)
    guard = assess(process, job, observed[target]) if target in observed else decision(CHECK, "TARGET_NOT_RETRIEVED")
    final = supervised_action(raw, guard["action"])
    result = {"model": worker.identity, "model_action": raw, "independent_evidence_guard": guard,
            "operator_recommendation": final, "guard_changed_model_action": final != raw,
            "trace": list(trace), "model_steps": list(model_steps), "production_command_sent": False,
            "final_authority": "operator", "evidence_source": "MCP tool responses to this planner"}
    if recover_target and target not in observed:
        # A separate, explicitly labelled repair attempt. Preserve the complete
        # uncued model trajectory and apply the declared target-binding guard.
        repaired = await call("get_circuit_observations", circuit=target)
        info = summarize_readings(repaired)
        prompt = (f"Your original selection omitted the serviced branch {target}. Its authoritative records were "
                  f"retrieved by following the work order relationship. Work closed {job['completed_at']}; "
                  f"review time {aas.val(process, 'EvaluatedAt')}. Require {count} valid circulation_test readings after closure, "
                  f"within {max_age} seconds, flow {lower}–{upper} L/min. Evidence: {json.dumps(info)}. Select a recommendation.")
        amended = outcomes[choose(prompt, options)]
        bound = assess(process, job, repaired)
        repaired_final = supervised_action(amended, bound["action"])
        result["recovery"] = {
            "trigger": "TARGET_NOT_RETRIEVED", "target_resolved_from_work_order": target,
            "remedial_tool_call": trace[-1], "model_step": model_steps[-1], "model_action": amended,
            "evidence_guard": bound, "operator_recommendation": repaired_final,
            "production_command_sent": False,
        }
    return result


async def run(args, worker):
    captures = []
    if args.run:
        captures.append(json.loads(args.run.read_text(encoding="utf-8-sig")))
    elif args.captures:
        for case in SCENARIOS:
            path = args.captures / case / "isaac-evidence.json"
            capture = json.loads(path.read_text(encoding="utf-8-sig"))
            if capture.get("scenario") != case:
                raise ValueError(f"Capture identity differs from folder name: {path}")
            captures.append(capture)
    else:
        for case in SCENARIOS:
            sim = CoolingRun(case)
            sim.advance(DEFAULT_DURATION)
            captures.append(sim.evidence())
    with tempfile.TemporaryDirectory(prefix="a2m-model-review-") as td:
        summary = []
        for index, evidence in enumerate(captures):
            model = Path(td) / f"snapshot-{index}.json"
            write_json(model, aas.build(evidence))
            factory = upstream_client(model, args.upstream) if args.upstream else StdioClient(model)
            async with factory as client:
                report = await execute(client, worker, args.recover_target)
            report.update({"scenario": evidence.get("scenario"), "evaluated_at": evidence["evaluated_at"],
                           "capture_source": evidence["source"], "transport": "MCP stdio",
                           "a2m_client": "upstream" if args.upstream else "portable"})
            folder = args.out if args.run else args.out / evidence["scenario"]
            report["capture_id"] = record_capture(folder, {"evidence.json": evidence, "model_review.json": report})
            write_json(folder / "model_review.json", report)
            item = {k: report[k] for k in ("scenario", "model_action", "operator_recommendation", "guard_changed_model_action", "capture_id")}
            item["queried_branches"] = [s["arguments"]["circuit"] for s in report["trace"] if s["tool"] == "get_circuit_observations"]
            item["guard_reason"] = report["independent_evidence_guard"]["reason"]
            if "recovery" in report:
                item["recovery_model_action"] = report["recovery"]["model_action"]
                item["recovery_evidence_guard"] = report["recovery"]["evidence_guard"]["action"]
                item["recovery_operator_recommendation"] = report["recovery"]["operator_recommendation"]
            summary.append(item)
            print(summary[-1], flush=True)
        summary_doc = {"model": worker.identity, "runs": summary}
        if not args.run:
            summary_doc["reference_matches"] = sum(s["model_action"] == EXPECTED[s["scenario"]] for s in summary)
            summary_doc["target_read_count"] = sum(c["maintenance"]["circuit"] in row["queried_branches"]
                                                     for c, row in zip(captures, summary))
            summary_doc["raw_model"] = score(summary, "model_action")
            repaired = [row for row in summary if "recovery_model_action" in row]
            if repaired:
                summary_doc["recovery_model"] = score(repaired, "recovery_model_action")
                summary_doc["recovery_with_guard"] = score(repaired, "recovery_operator_recommendation")
        write_json(args.out / "model_summary.json", summary_doc)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True, help="Local SmolVLM-family checkpoint directory")
    parser.add_argument("--model-python", type=Path, default=Path(sys.executable))
    parser.add_argument("--threads", type=int, default=4)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--run", type=Path, help="A captured Isaac evidence JSON; default runs four synthetic cases")
    source.add_argument("--captures", type=Path, help="Isaac output with CASE/isaac-evidence.json for each reference case")
    parser.add_argument("--upstream", type=Path, help="Original A2M checkout with FastMCP 2.2 in current Python")
    parser.add_argument("--recover-target", action="store_true",
                        help="Record a separate AAS-guided evidence recovery and model retry on wrong-branch traces")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    with Worker(args.model_python.resolve(), args.model.resolve(), args.threads) as worker:
        asyncio.run(run(args, worker))


if __name__ == "__main__":
    main()
