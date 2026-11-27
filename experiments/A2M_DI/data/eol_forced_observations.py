"""Post hoc E6 positive control. Externally reveal all genuine candidate records."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import statistics
import time

import requests
import run_eol_agents as base

OUT=base.HERE/"eol_control"

def contract():
    tasks=base.read(base.INPUT/"tasks.json")
    ids=sorted({t["base_id"] for t in tasks},key=lambda x:sha256(("E6-positive-control/20261125/"+x).encode()).digest())[:8]
    return {"scope":"post hoc positive control designed after autonomous E6 showed zero retrievals; excluded from its 512 observations",
        "analysis_before_this_control":"measure ability to use already-supplied authentic observations while preserving E6 model, screen, budget, decoding and terminal options",
        "n":8,"clusters":ids,"tasks":32,"models":list(base.PORT),"policies":list(base.RUNS),"rollouts":128,
        "treatment":"research harness, not agent, reads all candidate records in their original presentation order; retain same per-policy serialization and shared original prompt",
        "expected_exposure":"no unread records after externally delivered returns; only standard terminal actions remain",
        "interpretation":"paired difference from the frozen initial decisions on these same tasks; one intervention bundles exogenous information and removal of optional future reads",
        "frozen_main_sha256":base.digest((base.OUT/"protocol.json").read_bytes()),"script_sha256":base.digest(Path(__file__).read_bytes())}

def freeze():
    obj=contract();f=OUT/"protocol.json"
    if f.exists() and base.read(f)!=obj:raise ValueError("changed control contract")
    base.write(f,obj)
    return obj

def run(engine):
    proto=freeze()
    tasks=base.read(base.INPUT/"tasks.json"); records=base.read(base.INPUT/"server_records.json")
    endpoint=f"http://127.0.0.1:{base.PORT[engine]}/v1"
    model=requests.get(endpoint+"/models",timeout=8).json()["data"][0]["id"]
    config=base.read(base.OUT/(engine+"_server.json"))
    if model!=config["model"][0]["id"]:raise ValueError("Control model differs from E6")
    for task in tasks:
        if task["base_id"] not in proto["clusters"]:continue
        handles=dict(zip("AB",task["record_handles"]))
        for arm in base.RUNS:
            dest=OUT/"runs"/engine/arm/(task["task_id"]+".json")
            if dest.exists():continue
            tick=time.monotonic()
            seen={h:base.obs(records[rid]) for h,rid in handles.items()}
            seed=int(base.digest((engine+"|"+task["task_id"]+"|20261125").encode())[:7],16)
            action,step=base.make_step(endpoint,model,seed+1,base.prompt(task,handles,seen,arm),base.choices_for(handles,seen))
            base.write(dest,{"engine":engine,"arm":arm,"task":task["task_id"],"base":task["base_id"],"externally_observed":seen,
                "forced_read_ids":list(handles.values()),"terminal":action,"step":step,"seconds":time.monotonic()-tick})
    print(engine,"completed frozen schedule")

def score():
    proto=freeze();gold=base.read(base.INPUT/"private_reference.json")
    lineage=base.read(base.INPUT/"lineage.json");records=base.read(base.INPUT/"server_records.json")
    previous={(r["engine"],r["arm"],r["task"]):r for r in base.read(base.OUT/"scores.json")}
    groups={}; rows=[]
    for engine in base.PORT:
        for arm in base.RUNS:
            selected=[]
            for t in base.read(base.INPUT/"tasks.json"):
                if t["base_id"] not in proto["clusters"]:continue
                k=t["task_id"];f=OUT/"runs"/engine/arm/(k+".json");r=base.read(f)
                pairs=dict(zip("AB",t["record_handles"]))
                assert list(pairs.values())==r["forced_read_ids"]
                obs={h:base.obs(records[rid]) for h,rid in pairs.items()}
                assert obs==r["externally_observed"] and r["step"]["request"]["messages"]==base.prompt(t,pairs,obs,arm)
                actual={h for h,rid in pairs.items() if lineage[rid]["acquisition"]==gold[k]["target"] and lineage[rid]["phase"]==gold[k]["phase"]}
                assert bool(actual)==gold[k]["accept"]
                term=r["terminal"]
                if term is not None:assert term==json.loads(r["step"]["attempts"][-1]["response"]["choices"][0]["message"]["content"])["action"]
                ok=term is not None and (term=="REQUEST" and not actual or term.removeprefix("ACCEPT_") in actual)
                old=previous[engine,arm,k]
                z={"engine":engine,"arm":arm,"task":k,"base":t["base_id"],"variant":gold[k]["mode"],
                   "outcome":bool(ok),"prior_qualified":old["qualified"],"control_decision":term,"agent_selected_reads":0,
                   "observations_externally_sent":len(pairs)}
                selected.append(z);rows.append(z)
            groups[f"{engine}/{arm}"]={"n":len(selected),"previous_qualified":sum(r["prior_qualified"] for r in selected),
                "after_all_observations":sum(r["outcome"] for r in selected),
                "new_correct":sum(r["outcome"] and not r["prior_qualified"] for r in selected),
                "new_wrong":sum(not r["outcome"] and r["prior_qualified"] for r in selected)}
    assert len(rows)==128
    base.write(OUT/"scores.json",rows);base.write(OUT/"summary.json",groups)
    print(json.dumps(groups))

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("command",choices=["freeze","run","score"]);p.add_argument("--engine",choices=base.PORT)
    a=p.parse_args()
    if a.command=="freeze":freeze()
    elif a.command=="run":run(a.engine)
    else:score()
