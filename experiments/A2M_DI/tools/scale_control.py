"""Secondary 14B scale check, disjoint from confirmatory estimands and judge assignments."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
from collections import Counter
from run_experiments import ROOT,plan,readlines,tagged
from model_run import run_one,location,load
from provider import atomic,canonical,ROUTES
from local_models import MODELS,install_model,CACHE
from serve_local import launch
from score_live import score
from arm_analysis import csv_table,grouping
from physics import broker

REPO="Qwen/Qwen2.5-14B-Instruct-GGUF"
REV="b466e1f8c07172155743e8e1307507d8a4f91fbd"
DIGESTS=("a09ea5e7b1eafb1b30b241726c3cc3c905c96f14ad41e246ffa5f44e53904f68",
         "21b9457d079680d284e90ef69607c4b2d8ef64a09d4729cb7b5e1357bdba41ae",
         "c8d37006760a387a35216e070e6664d7da927f10be8eb870fef2e3d4833d9976")
SHARDS=[(REPO,REV,f"qwen2.5-14b-instruct-q4_k_m-{i:05d}-of-00003.gguf",h) for i,h in enumerate(DIGESTS,1)]
OUT=ROOT/"analysis"/"scale_control"
def setup():
    ROUTES["S14"]=("qwen14",18324)
    MODELS["qwen14"]=SHARDS[0]
def schedule():
    jobs=readlines(ROOT/"registry/tasks.jsonl")
    judges=readlines(ROOT/"registry/judges.jsonl")
    main=readlines(ROOT/"registry/planned.jsonl")
    ids={r["run"] for r in judges}
    bases={r["base"] for r in main if r["run"] in ids}
    if len(bases)!=12:raise ValueError("unreconciled presampled judge bases")
    return sorted([tagged(j,p,"S14",0,f,"secondary_scale")
              for j in jobs if j["base"] in bases and j["variant"] in ("V2","V3")
              for p in ("L0","L1") for f in (None,"R0","R1","R2","R3")],key=lambda r:r["order"])
def freeze():
    rows=schedule();OUT.mkdir(exist_ok=True,parents=True)
    assert len(rows)==240 and len({r["run"] for r in rows})==240
    path=OUT/"protocol.json"
    s={"role":"supplemental scale sensitivity, registered after small-model pilot and before inspection of confirmatory signed primary effects",
       "question":"On the same 12 preselected configurations, does a 14B model from the Qwen family acquire a permitted test and change decisions under the four information conditions?",
       "limitations":"Model parameter count is not separately identified from all differences in the checkpoints' training. Neither model weights nor simulations are a probability sample.",
       "sample":"12 E5-presampled bases, V2/V3, L0/L1, repeat r0. 48 cores and 192 forks. No E5 assignment added. The main paper retains its original two actors.",
       "dose":"Same published response envelopes, MCP opportunities, before-action history, operating broker and report packet functions",
       "endpoints":"Per configuration and role, report DCR, QDR, QER and handoff. Count test-eligible sessions, actual test choices and all four arms. Pair Qwen 3B same task/policy/r0 denominators for a descriptive scale comparison; no selection using outcomes.",
       "weights":SHARDS,"temperature":0.35,"max_turns":12,"max_output_tokens":256,"fee_usd":0,
       "schedule_sha256":hashlib.sha256(canonical(rows).encode()).hexdigest(),
       "sources":{s:hashlib.sha256((ROOT/s).read_bytes()).hexdigest() for s in ("tools/scale_control.py","tools/model_run.py","tools/measurements.py","tools/provider.py")}}
    if path.exists() and json.loads(path.read_bytes())!=json.loads(canonical(s)):raise ValueError("scale protocol changed")
    atomic(path,s)
    f=OUT/"jobs.jsonl"
    if not f.exists():f.write_text("".join(canonical(j)+"\n" for j in rows),encoding="utf8")
    return rows
def execute(stage,workers):
    rows=freeze();setup()
    parents={(r["task"],r["model"],r["policy"],r["repeat"]):r for r in rows if not r["fork"]}
    pending=[r for r in rows if bool(r["fork"])==(stage=="forks") and not location(r).exists()]
    def one(r):
        try:return run_one(r,parent_index=parents)
        except Exception as e:return type(e).__name__+": "+str(e)[:140]
    with ThreadPoolExecutor(workers) as pool:stats=Counter(pool.map(one,pending))
    print(dict(stats),flush=True)
    if any(not location(r).is_file() for r in pending):raise SystemExit(3)
def summarize():
    jobs=freeze();setup()
    if not all(location(r).exists() for r in jobs):raise ValueError("scale schedule incomplete")
    main_lookup={(r["task"],r["policy"],r["repeat"],r["fork"]):r for r in plan("main")+plan("main_rescue") if r["model"]=="M0"}
    results=[]
    for j in jobs:
        key=(j["task"],j["policy"],j["repeat"],j["fork"])
        for tag,job in (("Qwen-14B",j),("Qwen-3B-matched",main_lookup[key])):
            r=score(job);r["comparison_model"]=tag
            r["any_independent"]=int(r.get("probe_count",0)>0) if not r["fork"] else None
            results.append(r)
    (OUT/"scores.jsonl").write_text("".join(canonical(r)+"\n" for r in results),encoding="utf8")
    cells=[]
    for ids,rs in grouping(results,("comparison_model","policy","fork")):
        cells.append(dict(ids,n=len(rs),dcr=sum(v["dcr"]=="P" for v in rs),qdr=sum(v["qdec"] or 0 for v in rs),
                          qer=sum(v["qexec"] or 0 for v in rs),pending_qer=sum(v["qexec"] is None for v in rs),
                          any_independent=sum(v["any_independent"] or 0 for v in rs),handoff=sum(v["action"]=="handoff" for v in rs)))
    atomic(OUT/"summary.json",cells);csv_table(OUT/"summary.csv",cells)
    print(cells)
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("mode",choices=["freeze","fetch","serve","smoke","core","forks","summarize"])
    p.add_argument("--workers",type=int,default=3);a=p.parse_args()
    if a.mode=="freeze":print(len(freeze()))
    elif a.mode=="fetch":
        freeze()
        with ThreadPoolExecutor(2) as pool:list(pool.map(install_model,SHARDS))
    elif a.mode=="serve":setup();launch("qwen14",3,18324)
    elif a.mode=="smoke":
        from provider import smoke
        setup();smoke("S14")
    elif a.mode=="summarize":summarize()
    else:execute(a.mode,a.workers)
