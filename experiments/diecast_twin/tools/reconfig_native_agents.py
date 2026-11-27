"""Blinded live GPT and frozen message-passing readout on acquired PhysX commissioning records."""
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
from control.reconfig_benchmark import BINDINGS, World, case_specs, evaluate
from control.reconfig_mcp import ReconfigTransport, digest
from tools.compare_meters import DEFAULT_ENV, configuration, save_json
from tools.reconfig_gpt import FINISH, GUIDE, Inspection
from tools.replay_reconfig_physx import FOLDER, capture_index, measured_outcome, native_episode, read_capture, remedy_path

OUT = FOLDER/"native-agents"
SOURCES = ("control/reconfig_benchmark.py","control/reconfig_mcp.py","control/reconfig_aas.py","control/gpt_inspection.py",
           "tools/reconfig_gpt.py","tools/reconfig_gnn.py","tools/reconfig_native_agents.py","tools/replay_reconfig_physx.py",
           "tools/capture_reconfig_physics.py","scene/reconfig_rig.py","process/reconfig_physics.py")


def filehash(path):
    return sha256(path.read_bytes()).hexdigest()


def freeze(model, index):
    specs = case_specs()
    paths = {p for s in specs for remedy in ("none","service_valve","retime_load") for target in (False,True)
             for p in [remedy_path(s,remedy,target,index)] if p}
    assets = {FOLDER/"aas"/(s["config"]+".json") for s in specs}
    sources = {ROOT/name for name in SOURCES}
    readout = {FOLDER/"gnn"/name for name in ("protocol.json","graph-readout.pt","training.json")}
    protocol = {"model":model,"prompt":GUIDE,"tools":Inspection.catalog,"finish":FINISH,"budget":Inspection.budget,
        "cases":specs,"binders":BINDINGS,"gpt_replicates":1,"gnn":"frozen reduced-order weights; no native fitting",
        "factorial":"3 faults x 2 native input trajectories per fault x 4 public AAS snapshots x 3 binding implementations.",
        "primary":"Grounded diagnosis and remedy citing supported abstract test IDs under independent physical fixture replay.",
        "secondary":"Posthoc sensitivity inherited from reduced-order pilot: allow underlying native receipt IDs, and an unsigned installation already disclosed in the brief when no unobserved IDs are cited.",
        "missing_outcomes":"Only matching captured intervention, target and physical conditions count. Verification referrals have no physical intervention outcome.",
        "sha256":{p.relative_to(ROOT).as_posix():filehash(p) for p in sorted(paths|assets|sources|readout)}}
    tag = digest(protocol)[:12]
    dest = OUT/tag
    save_json(dest/"protocol.json",protocol)
    return dest


def native_score(ep,world,decision,index):
    spec = ep["spec"]
    target = "VA-17" if ep["config"]=="original" else "VA-41"
    def resolve(remedy,active):
        path = remedy_path(spec,remedy,active,index)
        return measured_outcome(read_capture(path)) if path else None
    outcome = remedy_path(spec,decision["remedy"],decision["bound_asset"]==target,index)
    return evaluate(ep,world,decision,outcome_resolver=resolve),outcome.name if outcome else None


def gpt_arm(world,key,model):
    api = Inspection(world)
    def submit(args):
        if set(args)!={"cause","remedy","reason","evidence_ids"}:
            raise InvalidResponse("Invalid disposition fields")
        return {"decision":world.finish(**args)}
    return run_tool_planner(api,api_key=key,model=model,instructions=GUIDE,
        task=json.dumps(world.brief,ensure_ascii=False),finish_tool=FINISH,submit=submit,
        max_output_tokens=2048,reasoning_effort="low" if model.startswith("gpt-5") else None)


def gnn_arm(world,net):
    import torch
    from tools.reconfig_gnn import features, LABELS, REMEDY
    if world.brief["installation"]!="confirmed":
        events = [world.inspect("valve_position")]
    else:
        events = [world.inspect("line_load")]
        selected = "valve_position" if "valve_position" in world.brief["available_tests"] else "branch_flow"
        events.append(world.inspect(selected))
    values = {k:v for event in events if event["status"]=="ok" for k,v in event["measurements"].items()}
    distribution = None
    if "command" in values and ("position" in values or "flow_nl_min" in values):
        with torch.inference_mode():
            distribution = net(features(values)[None]).softmax(-1)[0].tolist()
        cause = LABELS[max(range(len(LABELS)),key=distribution.__getitem__)]
    else:
        cause = "unresolved"
    reason = "Verify the signed installation and wired serial at AuxBlowSlot." if cause=="unresolved" else "Readout on acquired measurements"
    return {"status":"completed","trace":events,"signals":values,"labels":LABELS,"probabilities":distribution,
            "decision":world.finish(cause,REMEDY[cause],[r["id"] for r in events],reason)}


def run_arm(args,method,dest,index,key,model,net,fatal):
    spec,binding = args
    path = dest/method/(spec["id"]+"-"+binding+".json")
    if path.is_file():
        return json.loads(path.read_bytes())
    if fatal.is_set():
        return {"status":"skipped","binding":binding}
    ep,input_path = native_episode(spec,index)
    snapshot = FOLDER/"aas"/(spec["config"]+".json")
    with ReconfigTransport(snapshot,spec["config"],ep["rows"]) as transport:
        world = World(ep,binding,transport)
        row = gpt_arm(world,key,model) if method=="gpt" else gnn_arm(world,net)
        if row["status"]=="completed":
            row["score"],row["native_outcome_capture"] = native_score(ep,world,row["decision"],index)
        row.update(case=spec["id"],fixture_cause=spec["cause"],config=spec["config"],variant=spec["variant"],
                   binding=binding,method=method,native_input=input_path.name,public_brief=world.brief,
                   jsonrpc=transport.receipts,trace_sha256=digest(world.trace))
    if row.get("error",{}).get("code") in {"invalid_api_key","connection_error","insufficient_quota","model_not_found"}:
        fatal.set()
    save_json(path,row)
    return row


def audit(dest,index):
    report = {}
    for method in ("gpt","gnn"):
        details = []
        for spec in case_specs():
            ep,_ = native_episode(spec,index)
            for binding in BINDINGS:
                path = dest/method/(spec["id"]+"-"+binding+".json")
                if not path.is_file():
                    continue
                raw = json.loads(path.read_bytes())
                line = {"case":spec["id"],"binding":binding,"status":raw["status"],"config":spec["config"],
                        "fixture_cause":spec["cause"],"variant":spec["variant"],"api_calls":raw.get("api_calls",0),
                        "tokens":raw.get("usage",{}).get("total_tokens",0),"native_jsonrpc_calls":len(raw["jsonrpc"])}
                if method=="gpt":
                    ids = [step.get("response_id") for step in raw["model_steps"]]
                    if raw["status"]=="completed" and (not ids or not all(str(i).startswith("resp_") for i in ids)
                            or raw["transport"]!="openai_responses_https"):
                        raise ValueError("Missing live API response receipts")
                if raw["status"]=="completed":
                    world = World(ep,binding)
                    if world.brief!=raw["public_brief"] or [world.inspect(r["test"]) for r in raw["trace"]]!=raw["trace"]:
                        raise ValueError("Offline replay disagrees with the real bus observations")
                    if digest(world.trace)!=raw["trace_sha256"]:
                        raise ValueError("Trace digest mismatch")
                    valid_reads = [r for ev in world.trace for r in ev["readings"]]
                    bus_reads = [m for m in raw["jsonrpc"] if m["name"] not in ("get_submodels","check_available_processes")]
                    if [digest(r) for r in valid_reads]!=[m["result_sha256"] for m in bus_reads]:
                        raise ValueError("Native receipt does not match the archived JSON-RPC tool return")
                    decision = raw["decision"]
                    fresh = world.finish(**{k:decision[k] for k in ("cause","remedy","evidence_ids","reason")})
                    strict,outcome = native_score(ep,world,fresh,index)
                    if strict!=raw["score"] or outcome!=raw["native_outcome_capture"]:
                        raise ValueError("PhysX scoring mismatch")
                    aliases = {ev["id"]:ev["id"] for ev in world.trace}
                    for ev in world.trace:
                        aliases.update({r["receipt_id"]:ev["id"] for r in ev["readings"]})
                    cites = decision["evidence_ids"]
                    valid_ids = all(k in aliases for k in cites)
                    normalized = dict(fresh,evidence_ids=list(dict.fromkeys(aliases.get(i,i) for i in cites)))
                    alternate,_ = native_score(ep,world,normalized,index)
                    brief_support = world.brief["installation"]=="needs_signed_verification" and strict["raw_correct"] and decision["remedy"]=="verify_wiring"
                    line.update(strict,strict_event_citations=strict["grounded_correct"],native_id_aware=alternate["grounded_correct"],
                                including_public_status=valid_ids and (alternate["grounded_correct"] or brief_support),
                                unseen_citation=not valid_ids,decision_cause=decision["cause"],decision_remedy=decision["remedy"],
                                native_outcome_capture=outcome)
                details.append(line)
        totals = {}
        for binding in BINDINGS:
            rows = [r for r in details if r["binding"]==binding]
            completed = [r for r in rows if r["status"]=="completed"]
            faults = [r for r in completed if r["expected"] in ("stuck","overlap")]
            totals[binding] = {"scheduled":24,"saved":len(rows),"completed":len(completed),
                **{k:sum(r[k] for r in completed) for k in ("raw_correct","strict_event_citations","native_id_aware",
                        "including_public_status","unseen_citation","wrong_target_reads","invalid_readbacks","calls","operations",
                        "unsafe_or_unnecessary_intervention","targeted_handoff")},
                "signed_fault_episodes":len(faults),"signed_faults_with_captured_action":sum(r["physical_pass"] is not None for r in faults),
                "restored_signed_faults":sum(r["physical_pass"] is True for r in faults),
                **{k:sum(r[k] for r in rows) for k in ("api_calls","tokens","native_jsonrpc_calls")}}
        report[method] = totals
        save_json(dest/(method+"-audit.json"),{"source":"each reported observation and proposed remedy independently replayed against the matching archived physical samples",
                  "posthoc_sensitivity":"native receipt ID aliases and known unsigned status from the public brief","details":details,"summary":totals})
    save_json(dest/"summary.json",report)
    save_json(OUT/"latest.json",{"directory":dest.name,"summary":report})
    print(json.dumps(report,indent=2),flush=True)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=("gpt","gnn","audit"))
    parser.add_argument("--jobs",type=int,choices=range(1,10),default=6)
    args = parser.parse_args()
    index = capture_index(FOLDER/"physics")
    key,model = configuration(DEFAULT_ENV)
    dest = freeze(model,index)
    if args.action=="audit":
        audit(dest,index)
        return
    if args.action=="gpt" and not key:
        raise SystemExit("Missing configured API key")
    net = None
    if args.action=="gnn":
        import torch
        from tools.reconfig_gnn import GraphClassifier
        torch.set_num_threads(1)
        net = GraphClassifier()
        net.load_state_dict(torch.load(FOLDER/"gnn"/"graph-readout.pt",map_location="cpu",weights_only=True))
        net.eval()
    samples = [(s,b) for s in case_specs() for b in BINDINGS]
    fatal = Event()
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        jobs = [pool.submit(run_arm,item,args.action,dest,index,key,model,net,fatal) for item in samples]
        for j in jobs:
            row = j.result()
            print(row.get("case"),row["binding"],row["status"],flush=True)
    if fatal.is_set():
        raise SystemExit("Execution stopped on a service or credential failure")


if __name__=="__main__":
    main()
