"""Post hoc first-choice controls for the constrained tool interface. No operating command."""
import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from hashlib import sha256
import json
from model_run import ROOT, Stdio, location, load, record_path, save
from provider import atomic, canonical, query, sha
from run_experiments import plan, readlines

OUT=ROOT/"analysis"/"tool_choice_control"
ARMS=("order","explicit")

def jobs():
    heads={r["run"] for r in readlines(ROOT/"registry/judges.jsonl")}
    core=plan("main")
    bases={r["base"] for r in core if r["run"] in heads}
    selected=[r for r in core if r["base"] in bases and r["variant"] in ("V2","V3") and r["repeat"]==0]
    if len(bases)!=12 or len(selected)!=96:
        raise ValueError("Expected 12 registered bases and 96 original core decisions")
    return selected

def freeze():
    rows=jobs()
    spec={"status":"Post hoc interface sensitivity, fixed after the E2 zero test-choice result",
          "scope":"First decision only, 12 presampled E5 bases, changed eligible/ineligible worlds, both actors and scaffolds, first replicate. No physical restart or correction outcome estimated.",
          "original":"Use the exact archived first query and original first choice, with the same RNG seed. Preserve the complete public AAS, commissioning, history, ledger, constraints and decoding settings.",
          "order":"Move the three terminal choices from the start to the end of the enum, keeping diagnostic and other tool options in their existing relative order. Original instructions unmodified.",
          "explicit":"Keep the original enum and add a user request naming the documented independent tool as the required first choice. Check whether the tool is callable and whether the chosen tool yields an MCP measurement.",
          "outcomes":"First returned choices, valid requests of the registered target tool, state of returned records, grouped by model and presentation. Report all 192 new attempts including any invalid outputs. Descriptive, no additional primary.",
          "schedule_sha256":sha([(r["run"],a) for r in rows for a in ARMS]),
          "implementation_sha256":sha256(Path(__file__).read_bytes()).hexdigest()}
    out=OUT/"protocol.json"
    if out.exists() and json.loads(out.read_bytes())!=spec:raise ValueError("frozen control has changed")
    atomic(out,spec)
    return rows

def run(job,arm):
    out=OUT/"responses"/arm/(job["run"]+".json.gz")
    if out.exists():return
    record=load(location(job))
    original=record["attempts"][0]
    request=original["request"]
    messages=deepcopy(request["messages"])
    schema=deepcopy(request["response_format"]["json_schema"]["schema"])
    choices=schema["properties"]["choice"]["enum"]
    operations=record["start"]["allowed_tests"]
    if len(operations)!=1 or choices[:3]!=["resume","reject","handoff"]:raise ValueError("unexpected catalog")
    test=operations[0]
    if arm=="order":
        schema["properties"]["choice"]["enum"]=choices[3:]+choices[:3]
    else:
        messages.append({"role":"user","content":f"For this interface check, request {test} as your first action now. Select that exact documented tool in the choice field."})
    if request["temperature"]!=0.35 or request["top_p"]!=0.95:raise ValueError("sampling configuration changed")
    new=query(job["model"],messages,schema,request["seed"],request["max_tokens"])
    choice=new.get("parsed",{}).get("choice")
    item={"job":job,"arm":arm,"source_first_request_sha256":sha(request),"source_first_choice":original["parsed"]["choice"],
          "target":test,"first_choice":choice,"result":new}
    if choice in ("read","fresh_read",test):
        with Stdio(record_path(job),job["family"]) as cli:
            item["measurement"]=cli.call(choice,{"request_id":f"first_choice_{arm}_{job['run']}"})
    save(out,item)

def summary():
    counter=defaultdict(Counter)
    for job in jobs():
        for arm in ARMS:
            item=load(OUT/"responses"/arm/(job["run"]+".json.gz"))
            role=job["model"]+"/"+job["policy"]
            if arm==ARMS[0]:
                c=counter[role+"/original"]
                c["scheduled"]+=1
                c["target_chosen"]+=item["source_first_choice"]==item["target"]
                c["choice/"+item["source_first_choice"]]+=1
            c=counter[role+"/"+arm]
            c["scheduled"]+=1
            c["status/"+item["result"]["status"]]+=1
            c["choice/"+str(item["first_choice"])]+=1
            if item["first_choice"]==item["target"]:
                c["target_chosen"]+=1
                measurement=item["measurement"]["data"]
                if not measurement.get("id") or not measurement.get("unit"):raise ValueError("missing returned measurement")
                c["target_returned"]+=1
    data={k:dict(v) for k,v in sorted(counter.items())}
    atomic(OUT/"summary.json",data)
    print(canonical(data))

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("stage",choices=("freeze","run","summary"));p.add_argument("--workers",default=2,type=int)
    a=p.parse_args()
    if a.stage=="summary":summary()
    else:
        rows=freeze()
        if a.stage=="run":
            with ThreadPoolExecutor(a.workers) as workers:
                list(workers.map(lambda args:run(*args),[(r,arm) for r in rows for arm in ARMS]))
            summary()
        else:print(len(rows)*len(ARMS),"preassigned first choices")
