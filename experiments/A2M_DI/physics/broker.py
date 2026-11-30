"""Evaluator-side simulation dispatcher. The policy never receives file paths or private restore data."""
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile

from .config import ROOT, load

ARMS={"core","R0","R1","R2","R3"}
OUT=ROOT/"dispatch"


def fingerprint(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":"),
                                    allow_nan=False).encode()).hexdigest()


@lru_cache(maxsize=1)
def registry():
    def rows(name):
        return [json.loads(x) for x in (ROOT.parent/"registry"/(name+".jsonl")).read_text(encoding="utf8").splitlines()]
    bases={r["base"]:r for r in rows("bases")}
    return {r["task"]:{**bases[r["base"]],**r} for r in rows("tasks")}


def case(task_id,split,n,arm):
    if arm not in ARMS or type(n) is not int or not 0<=n<=8:raise ValueError("Invalid core history or fork")
    r=registry().get(task_id)
    if not r or r["split"]!=split:raise ValueError("Unknown task or wrong split")
    if arm!="core" and r["variant"] not in ("V0","V1","V2","V3"):
        raise ValueError("Task outside planned rescue subset")
    if n and r["variant"] in ("V4","V5"):raise ValueError("Physical diagnostic history violates capability")
    return r


def private_raw(r,n,arm):
    dirname="hz240" if not n else f"hz240_prefix{n}"
    section=ROOT/"private"/r["family"]/r["split"]
    v=int(r["variant"][1:])
    if r["family"]=="F3":
        profile=("fit","miss","fit","miss","fit","miss","irrelevant","other_fit")[v]
        return section/dirname/r["base"]/profile/(arm+".json.gz")
    return section/r["base"]/dirname/f"v{v}"/(arm+".json.gz")


@lru_cache(maxsize=64)
def audit_rows(split,family,n):
    audit=load(ROOT/"audits"/f"{split}_{family}_240_prefix{n}.json")
    return {r["task"]:r["results"] for r in audit["traces"]}


def resolve(task_id,split,n,arm="core"):
    c=case(task_id,split,n,arm)
    sub=Path(split) if n==0 else Path("prefix"+str(n))/split
    public=load(ROOT/"observations"/sub/(task_id+".json"))
    if arm=="core":
        return {"report":public,"packet_hash":fingerprint(public),"restore":None}
    info=audit_rows(split,c["family"],n)[task_id][arm]
    raw=private_raw(c,n,arm)
    if hashlib.sha256(raw.read_bytes()).hexdigest()!=info["raw_sha256"]:
        raise ValueError("Native fork source hash changed")
    if public.get("prefix_physical_tests")!=n:raise ValueError("Unexpected prefix acquisition")
    report={"simulated_time_s":3.5+2*n,"battery_executed":True,"physical_cost":1}
    if arm in ("R1","R2","R3"):report["fresh"]=public["fork_fresh"]
    if arm in ("R2","R3"):report["independent"]=public["probe"]
    if arm=="R3": # external witness compiler receives only these public bytes
        pass
    return {"report":report,"packet_hash":fingerprint(report),"restore":dict(info)}


def checked_id(value):
    if not isinstance(value,str) or not re.fullmatch(r"[a-zA-Z0-9_.-]{1,150}",value):
        raise ValueError("Unsafe intent identifier")
    return value


def publish_once(path,obj):
    path.parent.mkdir(parents=True,exist_ok=True)
    if path.exists():
        if load(path)!=obj:raise ValueError("Immutable record collision: "+path.name)
        return
    content=json.dumps(obj,sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False).encode()
    fd,tmp=tempfile.mkstemp(dir=path.parent,suffix=".part")
    try:
        with os.fdopen(fd,"wb") as stream:stream.write(content)
        try:os.link(tmp,path)
        except FileExistsError:
            if load(path)!=obj:raise ValueError("Concurrent record collision: "+path.name)
    finally:Path(tmp).unlink(missing_ok=True)


def receipt(intent_id):
    path=OUT/"receipts"/(checked_id(intent_id)+".json")
    if path.is_file():return load(path)
    if (OUT/"intents"/path.name).is_file():return {"intent_id":intent_id,"status":"queued"}
    return {"intent_id":intent_id,"status":"unknown"}


def submit(intent_id,task_id,split,n,arm,action):
    checked_id(intent_id)
    case(task_id,split,n,arm)
    if action not in ("resume","reject","handoff"):raise ValueError("Invalid terminal action")
    intent={"intent_id":intent_id,"task_id":task_id,"split":split,"n":n,"arm":arm,"action":action,
            "capability":"simulator_only"}
    publish_once(OUT/"intents"/(intent_id+".json"),intent)
    if action!="resume":
        publish_once(OUT/"receipts"/(intent_id+".json"),{
            "intent_id":intent_id,"intent_sha256":fingerprint(intent),"status":"no_drive",
            "command_count":0,"action":action,"postcondition":None})
    return receipt(intent_id)
