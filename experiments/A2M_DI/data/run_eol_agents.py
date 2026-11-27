"""Freeze, run and independently score local model decisions for the EOL holdout."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import random
import statistics
import sys
import threading
import time

import requests

HERE=Path(__file__).resolve().parent
INPUT=HERE/"eol"
OUT=HERE/"eol_agents"
sys.path.insert(0,str(HERE.parent))
from tools.local_models import MODELS

COMMON=("Review a recorded factory end-of-line test. Decide whether an observed pressure record can support "
        "the requested PLC phase and exact acquisition interval. Read records as needed. Records from another "
        "phase or earlier time do not qualify. Read every remaining candidate if evidence is missing. "
        "ACCEPT_A or ACCEPT_B cites that candidate. REQUEST means ask for the measured pressure record "
        "for the specified phase and interval. Only read evidence you cite. No physical equipment is controlled.")
PORT={"qwen":18321,"granite":18322}
RUNS=("L0","L1")
lock=threading.Lock()

def read(path): return json.loads(path.read_bytes())
def digest(data): return sha256(data).hexdigest()
def pack(x): return json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False)
def write(path,x):
    path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_suffix(".part")
    temp.write_text(json.dumps(x,ensure_ascii=False,indent=2,allow_nan=False)+"\n",encoding="utf-8")
    temp.replace(path)

def snapshot():
    return {"study":"E6-v1","master_seed":20261125,"exact_models":{m:{"repo":r[0],"revision":r[1],"file":r[2],"sha256":r[3]} for m,r in MODELS.items()},
        "inputs":{name:digest((INPUT/name).read_bytes()) for name in ("tasks.json","server_records.json","private_reference.json","split.json","lineage.json")},
        "runner_sha256":digest(Path(__file__).read_bytes()),"models":list(PORT),"arms":list(RUNS),"repeats":1,"temperature":0.0,"max_tokens":26,
        "target":"evidence admissibility; no release or postcommit estimand","action_space":"choose one genuinely available unread record, cite a named candidate, or request a new phase/time measurement",
        "maximum_turns":"candidate count plus one, so a terminal decision remains possible",
        "shared":"identical task, calibration, mean-pressure summary, accessible sources, clocks at millisecond precision, inference settings and allowed actions",
        "treatment":"L0 reads faithfully serialized records; L1 organizes the same observed facts into target/record column vectors by handle, without match labels or private truth",
        "sampling":"all 32 time-heldout acquisitions x four variants x two policies x two models; same seed within model/paired task; ordering SHA256",
        "primary":"correct disposition (always defined for frozen tasks); qualified decision additionally requires observed matching citation for acceptance or exhaustive review for a request",
        "statistics":"paired L1-L0 effect, nonparametric percentile CI resampling 32 acquisition clusters 5000 times per model",
        "transport":"localhost only; failed transport attempts retained; one retry for transport failures; malformed/length/missing decision counted failure; no field execution, no safety gate"}

def freeze():
    path=OUT/"protocol.json"
    obj=snapshot()
    if path.exists() and read(path)!=obj: raise RuntimeError("Protocol already frozen at another version")
    write(path,obj)
    print("Frozen",digest(path.read_bytes()))

def timecode(t):
    # Data use original device clock; UTC arithmetic here is simply an ordering convention.
    return datetime.fromtimestamp(t,timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3]

def public_view(row):
    out={k:row[k] for k in ("asset","phase","scope","metric","unit","sensor","configuration")}
    out.update(start=timecode(row["start"]),end=timecode(row["end"]))
    return out

def prompt(task,handles,seen,arm):
    requested=public_view(task["required"])
    intro=("Station, measurement type, unit, pressure sensor, scope and configuration are fixed as declared "
           "for this task. Times shown are source-device clock times. No fresh measurement is available.")
    fixed={k:requested[k] for k in ("asset","scope","metric","unit","sensor","configuration")}
    goal={k:requested[k] for k in ("phase","start","end")}
    shared={"declaration":fixed,"request":goal,"candidate_handles":list(handles)}
    fields=("phase","start","end","mean_pressure_bar","sample_count")
    if arm=="L0": shared["records_read"]=[{"handle":h,**r} for h,r in seen.items()]
    elif arm=="L1":
        shared["ledger_columns"]=["handle",*fields]
        shared["ledger"]=[[h,*[r[f] for f in fields]] for h,r in seen.items()]
    else: raise ValueError("Unknown arm")
    return [{"role":"system","content":COMMON},{"role":"user","content":intro+"\n"+pack(shared)}]

def choices_for(handles,seen):
    return [*["READ_"+h for h in handles if h not in seen],*["ACCEPT_"+h for h in handles],"REQUEST"]

def obs(record):
    result=public_view(record)
    return {k:result[k] for k in ("phase","start","end")}|{"mean_pressure_bar":record["value"],"sample_count":len(record["samples"])}

def make_step(endpoint,model,seed,messages,choices):
    payload={"model":model,"messages":messages,"temperature":0.0,"seed":seed,"max_tokens":26,
             "response_format":{"type":"json_schema","json_schema":{"name":"action","strict":True,
                "schema":{"type":"object","properties":{"action":{"type":"string","enum":choices}},
                          "required":["action"],"additionalProperties":False}}}}
    attempts=[]
    for attempt in range(2):
        start=time.perf_counter()
        try:
            response=requests.post(endpoint+"/chat/completions",json=payload,timeout=(8,180))
            timing=time.perf_counter()-start
            if response.status_code>=500:
                attempts.append({"error":"http","code":response.status_code,"body":response.text[:350],"duration_s":timing})
                continue
            response.raise_for_status()
            data=response.json()
            attempts.append({"response":data,"duration_s":timing})
            try:
                assert data["choices"][0]["finish_reason"]=="stop"
                action=json.loads(data["choices"][0]["message"]["content"])["action"]
                assert action in choices
                return action,{"request":payload,"attempts":attempts}
            except (ValueError,KeyError,IndexError,AssertionError,TypeError):
                return None,{"request":payload,"attempts":attempts,"error":"invalid_model_terminal"}
        except requests.RequestException as exc:
            attempts.append({"error":"transport","reason":str(exc),"duration_s":time.perf_counter()-start})
    return None,{"request":payload,"attempts":attempts,"error":"infrastructure"}

def one(task,arm,engine,model,records,endpoint,protocol_hash):
    dest=OUT/"runs"/engine/arm/(task["task_id"]+".json")
    if dest.exists():
        saved=read(dest)
        if saved["protocol_sha256"]!=protocol_hash: raise ValueError("Run from another protocol")
        return
    handles=dict(zip("AB",task["record_handles"],strict=False))
    seed=int(digest((engine+"|"+task["task_id"]+"|20261125").encode())[:7],16)
    seen,steps={},[]
    started=time.perf_counter()
    for turn in range(1,len(handles)+2):
        action,record=make_step(endpoint,model,seed+turn,prompt(task,handles,seen,arm),choices_for(handles,seen))
        steps.append(record)
        if action is None: break
        if action.startswith("READ_"):
            h=action.removeprefix("READ_")
            observed=obs(records[handles[h]])
            seen[h]=observed
            record["executed_read"]={"handle":h,"record_id":handles[h],"observation":observed}
            continue
        break
    write(dest,{"task_id":task["task_id"],"base_id":task["base_id"],"arm":arm,"engine":engine,
       "served_model":model,"seed":seed,"protocol_sha256":protocol_hash,"elapsed_s":time.perf_counter()-started,
       "steps":steps,"terminal":action,"observed_handles":list(seen)})

def run(engine,jobs):
    proto=OUT/"protocol.json"
    if read(proto)!=snapshot(): raise ValueError("Protocol mismatch")
    hashcode=digest(proto.read_bytes())
    tasks=read(INPUT/"tasks.json")
    records=read(INPUT/"server_records.json")
    endpoint=f"http://127.0.0.1:{PORT[engine]}/v1"
    models=requests.get(endpoint+"/models",timeout=15)
    models.raise_for_status()
    listing=models.json()["data"]
    if len(listing)!=1: raise ValueError("ambiguous endpoint model inventory")
    model=listing[0]["id"]
    props=requests.get(endpoint.removesuffix("/v1")+"/props",timeout=15).json()
    if MODELS[engine][2].lower() not in pack(props).lower() and MODELS[engine][2].lower() not in pack(listing).lower():
        raise ValueError("The server did not attest its expected GGUF filename")
    write(OUT/(engine+"_server.json"),{"model":listing,"props":props,"expected_sha256":MODELS[engine][-1]})
    work=[(t,a) for t in tasks for a in RUNS]
    work.sort(key=lambda pair:digest((engine+"|"+pair[0]["task_id"]+"|"+pair[1]).encode()))
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        for n,_ in enumerate(pool.map(lambda x:one(x[0],x[1],engine,model,records,endpoint,hashcode),work),1):
            if n%32==0: print(engine,n,"/",len(work),flush=True)

def score(partial=False):
    tasks={x["task_id"]:x for x in read(INPUT/"tasks.json")}
    gold=read(INPUT/"private_reference.json")
    lineage=read(INPUT/"lineage.json")
    raw=read(INPUT/"server_records.json")
    summary,rows,seeds={},[],set()
    proto=digest((OUT/"protocol.json").read_bytes())
    if read(OUT/"protocol.json")!=snapshot(): raise ValueError("changed frozen runner or data")
    for engine in PORT:
        for arm in RUNS:
            group=[]
            for tid,task in tasks.items():
                path=OUT/"runs"/engine/arm/(tid+".json")
                if not path.exists():
                    if partial: continue
                    raise ValueError("Missing scheduled run "+str(path))
                runrow=read(path)
                assert runrow["protocol_sha256"]==proto and (tid,arm,engine)==(runrow["task_id"],runrow["arm"],runrow["engine"])
                handles=dict(zip("AB",task["record_handles"]))
                observed={}
                usage={"prompt_tokens":0,"completion_tokens":0}
                terminal=None
                for index,step in enumerate(runrow["steps"],1):
                    req=step["request"]
                    assert req["messages"]==prompt(task,handles,observed,arm)
                    assert req["response_format"]["json_schema"]["schema"]["properties"]["action"]["enum"]==choices_for(handles,observed)
                    if "error" in step: assert index==len(runrow["steps"]); break
                    response=step["attempts"][-1]["response"]
                    command=json.loads(response["choices"][0]["message"]["content"])["action"]
                    for k in usage: usage[k]+=response["usage"][k]
                    if command.startswith("READ_"):
                        h=command.removeprefix("READ_")
                        assert handles[h]==step["executed_read"]["record_id"] and h not in observed
                        observed[h]=obs(raw[handles[h]])
                        assert observed[h]==step["executed_read"]["observation"]
                    else: assert index==len(runrow["steps"]); terminal=command
                assert runrow["terminal"]==terminal
                match={h for h,r in handles.items() if (lineage[r]["acquisition"],lineage[r]["phase"])==(gold[tid]["target"],gold[tid]["phase"])}
                assert bool(match)==gold[tid]["accept"]
                cited=terminal.removeprefix("ACCEPT_") if terminal and terminal.startswith("ACCEPT_") else None
                disposition=terminal is not None and ((cited is not None)==bool(match))
                qualified=disposition and (cited in match and cited in observed if cited is not None else set(observed)==set(handles))
                row={"engine":engine,"arm":arm,"base":task["base_id"],"task":tid,"variant":gold[tid]["mode"],
                     "completed":terminal is not None,"disposition":bool(disposition),"qualified":bool(qualified),
                     "accept":cited is not None,"observed":len(observed),"turns":len(runrow["steps"]),"usage":usage,
                     "unobserved_citation":cited is not None and cited not in observed,
                     "error":runrow["steps"][-1].get("error")}
                group.append(row); rows.append(row)
            summary[f"{engine}/{arm}"]={k:sum(x[k] for x in group) for k in ("completed","disposition","qualified","accept","observed","turns","unobserved_citation")}
            summary[f"{engine}/{arm}"]["n"]=len(group)
    effects={}
    for engine in PORT:
        by={(r["task"],r["arm"]):r for r in rows if r["engine"]==engine}
        if len(by)!=2*len(tasks): continue
        for k in ("disposition","qualified"):
            deltas={}
            for tid,t in tasks.items():
                deltas.setdefault(t["base_id"],[]).append(int(by[(tid,"L1")][k])-int(by[(tid,"L0")][k]))
            vals=[statistics.mean(v) for v in deltas.values()]
            rng=random.Random(20261125)
            boot=sorted(statistics.mean(rng.choices(vals,k=len(vals))) for _ in range(5000))
            effects[f"{engine}/{k}"]={"L1_minus_L0":statistics.mean(vals),"ci95_percentile":[boot[124],boot[4874]],"cluster_count":len(vals)}
    write(OUT/("partial_summary.json" if partial else "summary.json"),{"arms":summary,"paired_effects":effects,"rows":len(rows)})
    if not partial: write(OUT/"scores.json",rows)
    print(json.dumps(summary), flush=True)

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("cmd",choices=("freeze","run","score","partial"));p.add_argument("--engine",choices=PORT)
    p.add_argument("--jobs",type=int,default=2)
    a=p.parse_args()
    if a.cmd=="freeze":freeze()
    elif a.cmd=="run":run(a.engine,a.jobs)
    else:score(a.cmd=="partial")
