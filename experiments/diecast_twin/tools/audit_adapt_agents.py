"""Reproduce both LLMs' actual readings and quantify paired planning and replay effort."""
from collections import Counter
from itertools import product
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from control.adapt_agent import ARMS, selector
from control.adapt_contract import environment
from control.adapt_tools import Stand, NativeTransport
from control.adapt_replay import save_procedure, execute_procedure
from control.adapt_planners import score_trial
from tools.compare_adapt_agents import HOME, cases, physical
from tools.compare_meters import save_json


def decode(file):
    return json.loads(file.read_bytes())


def judge(spec,trace,decision):
    p,c,v = (spec[k] for k in ("profile","cause","variant"))
    baseline = decode(physical(p,c,v))["samples"]
    after = decode(physical(p,c,v,"retime"))["samples"] if p=="aggregate_trial" else None
    return score_trial(spec,environment(p,v),trace,decision,baseline,after)


def fresh(spec):
    return Stand.from_case(spec["profile"],spec["cause"],spec["variant"])


def label(op,trial):
    if op["kind"]=="trial":
        return op["role"]
    return f"{op['scope']}.{op['role']}@{trial}"


def totals(rows):
    counts = Counter()
    for row in rows:
        counts.update({key:int(row[key]) for key in ("raw_correct","grounded_correct","enough_data_acquired","grounded_without_invalid","invalid_attempts",
                         "physical_cost","api_calls","physical_calls","human_actions","input_tokens","output_tokens")})
    return {"n":len(rows),**counts}


def replay_locked_plan(row,mode):
    """Only the selected procedure is reused; never carry a cached diagnosis or measurement."""
    old_spec = row["spec"]
    new_spec = dict(old_spec,variant=1)
    stand = fresh(new_spec)
    old = {o["name"]:o for o in row["raw_catalogue"]["operations"]}
    new = {o["name"]:o for o in stand.call("get_catalogue",{})["operations"]}
    actions, edits, events = [],{},[]
    trial_ids = {"baseline":"baseline"}
    complete = True
    if mode=="typed_rebind":
        plan = save_procedure(row["raw_catalogue"],row["physical_trace"])
        with NativeTransport(new_spec["profile"],new_spec["cause"],1) as wire:
            complete,actions,events = execute_procedure(plan,wire.call,wire.call("get_catalogue",{}))
    for e in ([] if mode=="typed_rebind" else row["physical_trace"]):
        args = dict(e["arguments"])
        name = e["name"]
        old_addr = args["operation"]
        intent = selector(old[old_addr])
        if mode=="patch_raw_runbook":
            matches = [o for o in new.values() if selector(o)==intent and o["status"]=="current"]
            if len(matches)!=1:
                complete = False
                actions.append({"intent":intent,"error":"unavailable or ambiguous"})
                break
            replacement = matches[0]["name"]
            if old_addr!=replacement:
                edits[old_addr] = replacement
            args["operation"] = replacement
        if "trial" in args:
            args["trial"] = trial_ids[args["trial"]]
        try:
            receipt = stand.call(name,args)
            if not receipt.get("receipt_id"):
                raise ValueError("No accepted observation or action receipt")
        except (ValueError,KeyError,RuntimeError) as exc:
            actions.append({"intent":intent,"address":args["operation"],"error":str(exc)})
            complete = False
            break
        if name=="run_trial":
            trial_ids[e["result"]["trial"]] = receipt["trial"]
        events.append({"name":name,"arguments":args,"result":receipt})
        actions.append({"intent":intent,"address":args["operation"],"receipt":receipt["receipt_id"]})
    # This is an evidence sufficiency test. Using the target label here is an evaluator oracle,
    # not a claim about a newly predicted diagnosis. Reads and decisions remain distinct.
    expected = "unresolved" if new_spec["profile"]=="aggregate_locked" and new_spec["cause"]!="normal" else new_spec["cause"]
    allids = [e["result"]["receipt_id"] for e in events]
    decision = {"cause":expected,"evidence_ids":allids,"check_code":"independent_aux_measurement" if expected=="unresolved" else "none",
                "requested_check":"Install an independent auxiliary-branch sensor and compare with the current valve command." if expected=="unresolved" else ""}
    witness = judge(new_spec,events,decision)
    return {"mode":mode,"origin":row["arm"],"source_id":old_spec["id"],"profile":old_spec["profile"],
            "cause":old_spec["cause"],"actions":actions,"executed_complete":complete and bool(actions),
            "sufficient_evidence":complete and witness["grounded_correct"],"raw_runbook_address_edits":edits,
            "model_calls":0,"human_actions":0}


def audit(documented=False):
    index = "latest-documented.json" if documented else "latest.json"
    dest = HOME/"agents"/decode(HOME/"agents"/index)["directory"]
    protocol = decode(dest/"protocol.json")
    rows, transfers = [],[]
    for spec,arm,rep in product(cases(),ARMS,range(1,protocol["model_repeats"]+1)):
        row = decode(dest/arm/f"{spec['id']}-{rep}.json")
        if row["status"]!="completed" or row["transport"]!="openai_responses_https":
            raise ValueError("Expected a genuine completed live session")
        stand = fresh(spec)
        ops = {o["name"]:o for o in row["raw_catalogue"]["operations"]}
        if row["raw_catalogue"]!=stand.call("get_catalogue",{}):
            raise ValueError("Archived catalogue changed")
        steps = []
        for e in row["physical_trace"]:
            if stand.call(e["name"],e["arguments"])!=e["result"]:
                raise ValueError("A physical receipt from the live run did not reproduce")
            steps.append(label(ops[e["arguments"]["operation"]],e["arguments"].get("trial")))
        result = judge(spec,row["physical_trace"],row["decision"])
        probe_only = {"cause":result["expected"],"check_code":"independent_aux_measurement" if result["expected"]=="unresolved" else "none",
                      "evidence_ids":[e["result"]["receipt_id"] for e in row["physical_trace"]]}
        enough = judge(spec,row["physical_trace"],probe_only)["grounded_correct"]
        failed = sum("error" in a for a in row["attempts"])
        from control.adapt_agent import AgentClient
        client = AgentClient(arm,fresh(spec).call,row["raw_catalogue"],documented)
        for historical in row["trace"]:
            if client.call(historical["name"],historical["arguments"])!=historical["result"]:
                raise ValueError("Current client gives different model-visible observations from the frozen experiment")
        rows.append({"id":spec["id"],"profile":spec["profile"],"cause":spec["cause"],"variant":spec["variant"],
                     "arm":arm,"rep":rep,"procedure":steps,"decision":row["decision"],"score":result,
                     "raw_correct":result["raw_correct"],"grounded_correct":result["grounded_correct"],"enough_data_acquired":enough,
                     "grounded_without_invalid":result["grounded_correct"] and not failed,
                     "physical_cost":sum(ops[e["arguments"]["operation"]]["cost"] for e in row["physical_trace"]),
                     "physical_calls":len(steps),"invalid_attempts":failed,
                     "api_calls":row["api_calls"],"input_tokens":row["usage"]["input_tokens"],
                     "output_tokens":row["usage"]["output_tokens"],"human_actions":row["human_actions"]})
        if spec["variant"]==0 and rep==1:
            for mode in ("literal_addresses","typed_rebind","patch_raw_runbook"):
                transfers.append(replay_locked_plan(row,mode))
    summary = {arm:totals([r for r in rows if r["arm"]==arm]) for arm in ARMS}
    per_profile = {p:{arm:totals([r for r in rows if r["profile"]==p and r["arm"]==arm]) for arm in ARMS}
                   for p in {s["profile"] for s in cases()}}
    transfer_counts = {}
    for arm,mode in product(ARMS,("literal_addresses","typed_rebind","patch_raw_runbook")):
        trials = [r for r in transfers if r["origin"]==arm and r["mode"]==mode]
        transfer_counts[f"{arm}/{mode}"] = {"n":len(trials),"ran":sum(r["executed_complete"] for r in trials),
                    "sufficient":sum(r["sufficient_evidence"] for r in trials),
                    "per_procedure_address_edits":sum(len(r["raw_runbook_address_edits"]) for r in trials),
                    "distinct_registry_replacements":len({k for r in trials for k in r["raw_runbook_address_edits"]})}
    save_json(dest/"scores.json",rows)
    save_json(dest/"transfer.json",{"design":"Prespecified repeat 1; same underlying cause, different physical nuisance, registry addresses and position units; replay checks procedure execution and new evidence sufficiency, not blind diagnosis in a different fault. Identical caching controls applied to both source planners. The patch is applied by code, not timed human labor.","rows":transfers})
    save_json(HOME/"agents"/("summary-documented.json" if documented else "summary.json"),
              {"run":dest.name,"results":summary,"by_profile":per_profile,"transfer":transfer_counts})
    print(json.dumps({"results":summary,"transfer":transfer_counts},indent=2))


if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument("--documented",action="store_true")
    audit(parser.parse_args().documented)
