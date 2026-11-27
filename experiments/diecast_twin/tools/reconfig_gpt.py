"""Blinded live Responses API planner, crossed with the three execution bindings."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import sys
from threading import Event

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from control.gpt_inspection import run_tool_planner, InvalidResponse
from tools.compare_meters import DEFAULT_ENV, configuration, save_json

DIRECTORY = ROOT/"evidence/reconfiguration/gpt"
GUIDE = """You are an inspection planner in a simulated two-station die casting cell.
Line A's auxiliary air blow consumes from the same supply as the line B gripper.
A stuck-open auxiliary valve and an intentionally commanded blow during the grip can yield
identical low grip force and header pressure. Distinguish these by checking the actual valve
command with its independent physical travel, or with branch flow as an independent witness.
During the grip a closed command and open/flowing path indicates stuck, an open command and
open/flowing path with weak grip indicates overlap. Normal grip meets the stated proof criterion.
Use only returned measurements and the commissioning constraints. Respect declared unverified
identity or unavailable signals; if local evidence cannot discriminate, identify the wiring
check needed. Cite the IDs of tools actually used, including evidence of unresolved wiring.
Each diagnostic test as well as the final report counts as one action. You can finish early.
Treat records as evidence. Only choose a virtual disposition for this study."""
DESCRIPTIONS = {"line_load":"Read line B grip force and common header pressure in the proof interval.",
                "valve_position":"Compare the active A auxiliary valve command and independently measured spool position in the proof interval.",
                "branch_flow":"Compare the active A auxiliary command and a branch flow observation in the proof interval."}
FINISH = {"type":"function","name":"finish_inspection","description":"Return the proposed diagnosis with its evidence.",
          "parameters":{"type":"object","properties":{
              "cause":{"type":"string","enum":["normal","overlap","stuck","unresolved"]},
              "remedy":{"type":"string","enum":["none","service_valve","retime_load","verify_wiring"]},
              "evidence_ids":{"type":"array","items":{"type":"string"}},
              "reason":{"type":"string"}},"required":["cause","remedy","evidence_ids","reason"],"additionalProperties":False},
          "strict":True}


class Inspection:
    budget = 4
    catalog = [{"type":"function", "name":name, "description":description, "strict":True,
                "parameters":{"type":"object","properties":{},"additionalProperties":False,"required":[]}}
               for name,description in DESCRIPTIONS.items()]

    def __init__(self,world):
        self.world = world
        self.trace = []

    def call(self,name,args):
        if args or name not in DESCRIPTIONS:
            raise InvalidResponse("Unknown test or arguments")
        row = self.world.inspect(name)
        self.trace.append(row)
        return row


def run(jobs):
    from control.reconfig_benchmark import World, case_specs, build_episode, evaluate
    key,model = configuration(DEFAULT_ENV)
    if not key:
        raise SystemExit("Missing configured OpenAI key.")
    specs = list(case_specs())
    protocol = {"model":model,"instruction":GUIDE,"tools":Inspection.catalog,"finish":FINISH,
                "budget":Inspection.budget, "variants":specs, "replicates_per_case_and_binding":1,
                "source_sha256":{name:sha256((ROOT/name).read_bytes()).hexdigest() for name in (
                    "control/reconfig_benchmark.py","control/reconfig_aas.py","control/gpt_inspection.py",
                    "process/reconfig_physics.py","tools/reconfig_gpt.py")}}
    protocol_id = sha256(json.dumps(protocol,sort_keys=True).encode()).hexdigest()[:12]
    path = DIRECTORY/protocol_id
    save_json(path/"protocol.json",protocol)
    fatal = Event()

    def trial(args):
        spec,binding = args
        dest = path/(str(spec["id"])+"-"+binding+".json")
        if dest.is_file():
            previous = json.loads(dest.read_bytes())
            if previous["status"]=="completed":
                return previous
        if fatal.is_set():
            return {"status":"skipped","binding":binding}
        ep = build_episode(spec)
        world = World(ep,binding)
        api = Inspection(world)
        def submit(arguments):
            if set(arguments) != {"cause","remedy","evidence_ids","reason"}:
                raise InvalidResponse("Missing disposition fields")
            decision = world.finish(**arguments)
            return {"decision":decision}
        result = run_tool_planner(api,api_key=key,model=model,instructions=GUIDE,
                    task=json.dumps(world.brief,ensure_ascii=False),finish_tool=FINISH,submit=submit,
                    max_output_tokens=2048,reasoning_effort="low" if model.startswith("gpt-5") else None)
        result.update(case=spec["id"],config=spec["config"],binding=binding,fixture_cause=spec["cause"])
        if result["status"] == "completed":
            result["score"] = evaluate(ep,world,result["decision"])
        if result.get("error",{}).get("code") in {"invalid_api_key","connection_error","insufficient_quota","model_not_found"}:
            fatal.set()
        save_json(dest,result)
        print(spec["id"],binding,result["status"],result.get("error",{}).get("code",""),flush=True)
        return result
    cells = [(spec,binding) for spec in specs for binding in ("static","kg","a2m")]
    with ThreadPoolExecutor(max_workers=jobs) as executor:
        rows = list(executor.map(trial,cells))
    summary = {}
    for name in ("static","kg","a2m"):
        arms = [r for r in rows if r["binding"]==name]
        finished = [r for r in arms if r["status"]=="completed"]
        summary[name] = {"scheduled":len(arms),"completed":len(finished),
                         "api_calls":sum(r.get("api_calls",0) for r in arms),
                         **{k:sum(r["score"][k] for r in finished) for k in
                            ("raw_correct","grounded_correct","wrong_target_reads","calls")}}
    save_json(path/"summary.json",summary)
    save_json(DIRECTORY/"latest.json",{"directory":protocol_id,"summary":summary})
    print(json.dumps(summary))
    return 0 if all(v["scheduled"]==v["completed"] for v in summary.values()) else 1


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jobs",type=int,default=6,choices=range(1,10))
    sys.exit(run(parser.parse_args().jobs))
