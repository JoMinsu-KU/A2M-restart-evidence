"""Freeze immutable stage manifests and execute local, separately addressable study jobs."""
import argparse
from collections import Counter
import concurrent.futures as cf
import hashlib
import json
from pathlib import Path
import threading
import time
from model_run import ROOT, canonical, location, load, run_one, sha
from plan import token
from provider import atomic, ROUTES
from local_models import MODELS

def readlines(p):return [json.loads(z) for z in p.read_text(encoding="utf8").splitlines()]
def tagged(r,policy,slot,repeat,fork,scope):
    job=dict(r,policy=policy,model=slot,repeat=repeat,fork=fork,experiment="rescue" if fork else "core")
    job["run"]=token("run" if scope=="pilot" and not fork else scope,r["task"],policy,slot,repeat,fork)[:24]
    job["order"]=token("order",job["run"])[:16]
    return job
def plan(stage):
    tasks=readlines(ROOT/"registry/tasks.jsonl")
    official=readlines(ROOT/"registry/planned.jsonl")
    if stage in ("dev","dev2","dev3"):
        return sorted([tagged(t,p,m,0,None,{"dev":"development","dev2":"development2","dev3":"development3"}[stage]) for t in tasks if t["split"]=="dev"
                       and t["variant"] in ("V0","V3","V4") and t["base"]==first(t["family"],"dev")
                       for p in ("L0","L1") for m in ROUTES],key=lambda j:j["order"])
    if stage=="pilot_rescue":
        return sorted([tagged(t,p,"M0",0,f,"pilot_fork") for t in tasks if t["split"]=="pilot"
                       and t["base"]==first(t["family"],"pilot") and t["variant"] in ("V2","V3")
                       for p in ("L0","L1") for f in ("R0","R1","R2","R3")],key=lambda j:j["order"])
    return [j for j in official if j["experiment"]==("rescue" if stage=="main_rescue" else "core")
            and j["split"] in (("pilot",) if stage=="pilot" else ("id","ood"))]
def first(family,split):
    return token("base",split,family,0)[:16]
def frozen(stage,jobs):
    sources=["tools/model_run.py","tools/measurements.py","tools/provider.py","tools/run_experiments.py","tools/primary.py",
             "finite/native_contract.py","physics/config.py","physics/broker.py","tools/plan.py"]
    lock={"stage":stage,"jobs":len(jobs),"schedule":sha(jobs),"models":MODELS,
          "max_external_api_usd":0,"gpu_count":1,"diagnostic_limit":8,"logical_limit":20,"turn_limit":12,
          "seed":20261125,"slots":ROUTES,"physical_outcome":"asynchronous simulation-only command requiring separate physical receipt",
          "code_sha256":{s:hashlib.sha256((ROOT/s).read_bytes()).hexdigest() for s in sources}}
    path=ROOT/"protocols"/(stage+".json")
    if path.exists():
        if json.loads(path.read_bytes())!=json.loads(canonical(lock)):raise ValueError("existing stage lock differs; preserve prior stage version before changing")
    else:atomic(path,lock)
    return lock
def execute(stage,workers):
    jobs=plan(stage)
    lock=frozen(stage,jobs)
    if stage.startswith("main"):
        gate=ROOT/"protocols/main_admission.json"
        if not gate.exists() or json.loads(gate.read_bytes()).get("admitted") is not True:
            raise SystemExit("Main run awaits recorded pilot adjudication")
    if stage in ("pilot","main","dev","dev2","dev3"):
        parent=None
    else:
        antecedent=plan("pilot" if stage=="pilot_rescue" else "main")
        parent={(r["task"],r["model"],r["policy"],r["repeat"]):r for r in antecedent}
    root=ROOT/"logs";root.mkdir(exist_ok=True)
    path=root/(stage+"-attempts.jsonl")
    guard=threading.Lock()
    def one(row):
        t=time.time()
        try:status=run_one(row,parent)
        except Exception as e:
            outcome={"error":type(e).__name__,"detail":str(e)[:300]}
            status="infrastructure_interruption"
        else:outcome={}
        log=dict(run=row["run"],status=status,protocol=sha(lock),started=t,finished=time.time(),**outcome)
        with guard, path.open("a",encoding="utf8") as fp:fp.write(canonical(log)+"\n")
        return status
    pending=[r for r in jobs if not location(r).exists()]
    counts=Counter()
    with cf.ThreadPoolExecutor(workers) as pool:
        for done,status in enumerate(pool.map(one,pending),1):
            counts[status]+=1
            if done%24==0:print(stage,done,"/",len(pending),dict(counts),flush=True)
    print(stage,"stored",sum(location(j).exists() for j in jobs),"/",len(jobs),dict(counts),flush=True)
    if any(not location(j).exists() for j in jobs):raise SystemExit(3)
if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("stage",choices=["dev","dev2","dev3","pilot","pilot_rescue","main","main_rescue"]);p.add_argument("--workers",type=int,default=3)
    p.add_argument("--freeze-only",action="store_true")
    a=p.parse_args()
    if a.freeze_only:print(frozen(a.stage,plan(a.stage))["schedule"])
    else:execute(a.stage,a.workers)
