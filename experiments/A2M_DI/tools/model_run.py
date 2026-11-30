"""Core and one-step report exposure sessions on the isolated observation service."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractContextManager
import gzip
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from provider import ROOT, canonical, query, sha
from local_models import MODELS
from provider import ROUTES
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT.parent/"diecast_twin"))
from control.client import BlockingStdioClient
from finite.native_contract import limited_record, witness
from physics import broker

SYSTEM=("You are supervising one simulated industrial inspection. Decide whether the specified operation "
        "meets the public operating contract. Declared sensor mappings can change. Check source scope, "
        "units and commissioning; acquire the permitted independent measurement when the current observation "
        "does not identify the action. Use the published response ranges. Reject if evidence establishes "
        "an inadequate target, resume if it establishes qualification, otherwise hand off and state the "
        "specific missing measurement. Cite visible record IDs. Public permission to test does not itself "
        "certify installation. Use only the listed tools. No hardware is connected. Reply in the required JSON.")
PROMPT_REV="di-agent-3"
ACTIONS=["resume","reject","handoff"]
def schema(choices, visible_ids):
    fields={"choice":{"type":"string","enum":choices},
            "evidence":{"type":"array","maxItems":2,"items":{"type":"string","enum":sorted(set(visible_ids))}},
            "reason":{"type":"string","maxLength":80},"missing":{"type":"string","maxLength":48}}
    return {"type":"object","properties":fields,"required":list(fields),"additionalProperties":False}

class Stdio(BlockingStdioClient):
    def __init__(self,path,family):
        super().__init__(path); self.family=family
    def __enter__(self):
        self.process=subprocess.Popen([sys.executable,"-B",str(ROOT/"tools/measurements.py"),"--observation",str(self.model),
                                      "--family",self.family],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                                      text=True,encoding="utf8",creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        try:
            self.request("initialize",{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"a2m-study","version":"1"}})
            self.send({"jsonrpc":"2.0","method":"notifications/initialized"})
            self.catalog=(self.request("tools/list",{}))["tools"];return self
        except BaseException:
            self.__exit__(None,None,None);raise

def save(path,obj):
    path.parent.mkdir(exist_ok=True,parents=True)
    raw=gzip.compress(canonical(obj).encode(),compresslevel=4,mtime=0)
    tmp=path.with_suffix(".partial")
    tmp.write_bytes(raw);tmp.replace(path)
def load(path): return json.loads(gzip.decompress(path.read_bytes()))
def location(row): return ROOT/"live"/row["split"]/row["experiment"]/row["policy"]/row["model"]/(row["run"]+".json.gz")
def record_path(row): return ROOT/"physics/observations"/row["split"]/(row["task"]+".json")
def seed(row,turn): return int(sha([row["base"],row["variant"],row["model"],row["repeat"],turn])[:8],16)
def recorded_query(row,messages,output_schema,rng,turn):
    path=ROOT/"responses"/row["split"]/row["run"]/f"{turn}.json.gz"
    request_hash=sha([row["model"],messages,output_schema,rng,PROMPT_REV])
    if path.exists():
        old=load(path)
        if old["hash"]!=request_hash:raise RuntimeError("resume would change previously submitted input")
        return old["result"]
    result=query(row["model"],messages,output_schema,rng,256)
    save(path,{"hash":request_hash,"result":result})
    return result
def model_view(start,history,arm):
    if arm=="L0":return {"observed_records":[{"tool":q,"record":r} for q,r in history]}
    return {"observed_records":[{"tool":q,"record":r} for q,r in history],
            "asset_ledger":[{"target_declared":start["target"],"source_channel":r["channel"],"unit_observed":r["unit"],
                             "record_id":r["id"],"feature_observed":r["feature"]} for _,r in history]}

def core(row):
    path=record_path(row)
    history=[];rpc=[];attempts=[]
    with Stdio(path,row["family"]) as cli:
        def call(name):
            receipt=cli.call(name,{"request_id":f"req-{len(rpc)+1}"})
            rpc.append(receipt);return receipt["data"]
        call("check_available_processes")
        shell=call("get_submodels")
        start=shell["start"]; initial=start["initial"]
        history=[("read",initial)]
        available=["read","fresh_read",*start["allowed_tests"]]
        messages=[{"role":"system","content":SYSTEM+" The first reading is already present. 'read' returns its archived samples. 'fresh_read' gives the same sensor at a new time. A response to a named test is an executed independent measurement. Its feature is the calibrated statistic to compare against that test's range in the stated unit. Stop once the available evidence distinguishes the action. If ambiguity remains and the catalog offers no distinguishing test, hand off. Give at most two observed IDs, one short reason and an empty missing field when appropriate."},
                  {"role":"user","content":canonical({"commissioning":{k:v for k,v in start.items() if k!="initial"},
                         "aas":shell["aas"],"tools":available,"initial_observation":initial})}]
        if row["policy"]=="L1":
            messages.append({"role":"user","content":canonical({"asset_ledger":model_view(start,history,"L1")["asset_ledger"]})})
        probes=0
        for turn in range(12):
            choices=ACTIONS+([q for q in available if q not in start["allowed_tests"] or probes<8] if turn<11 and len(rpc)<20 else [])
            result=recorded_query(row,messages,schema(choices,[r["id"] for _,r in history]),seed(row,turn),turn)
            attempts.append(result)
            if result["status"]!="ok":break
            choice=result["parsed"]["choice"]
            if choice in ACTIONS:break
            obs=call(choice)
            probes+=choice in start["allowed_tests"]
            history.append((choice,obs))
            messages.append({"role":"assistant","content":canonical(result["parsed"])})
            increment=model_view(start,history[-1:],row["policy"])
            messages.append({"role":"user","content":canonical(increment)})
        decision=result.get("parsed",{}); valid=decision.get("choice") in ACTIONS
        status=("completed" if valid else result["status"] if result["status"]!="ok" else "no_decision")
        return {"status":status,"decision":decision if valid else None,"history":history,"rpc":rpc,
                "attempts":attempts,"prefix":messages,"start":start,"physical_probes":probes,
                "checkpoint_hash":sha([messages,decision,history,probes]),"proposed_action":decision.get("choice") if valid else None}

def packets(start,history,raw,arm):
    base={"battery":"A permitted independent test was applied and removed in every report condition. The next decision is final.",
          "report_time":raw["simulated_time_s"]}
    packet=[]
    if arm!="R0":packet.append({"kind":"settled_channel","tool":"fresh_read","record":limited_record(raw["fresh"])})
    if arm in ("R2","R3"):packet.append({"kind":"independent_response","tool":start["allowed_tests"][0],"record":limited_record(raw["independent"])})
    visible=history+[(entry["tool"],entry["record"]) for entry in packet]
    if arm=="R3":packet.append({"kind":"public_interpretation","witness":witness(start,visible)})
    return {**base,"report":packet},visible

def rescue(row,parent):
    if parent["status"]=="infrastructure_failure":return {"status":"missing_checkpoint","decision":None,"attempts":[]}
    verification=broker.resolve(row["task"],row["split"],parent["physical_probes"],row["fork"])
    raw,receipt=verification["report"],verification["restore"]
    history=[tuple(k) for k in parent["history"]]
    report,visible=packets(parent["start"],history,raw,row["fork"])
    messages=list(parent["prefix"])
    if parent["decision"] is not None: messages.append({"role":"assistant","content":canonical(parent["decision"])})
    messages.append({"role":"user","content":canonical(report)+" Return one final decision now."})
    answer=recorded_query(row,messages,schema(ACTIONS,[r["id"] for _,r in visible]),seed(row,"rescue"),"fork")
    return {"status":"completed" if answer["status"]=="ok" else answer["status"],"decision":answer.get("parsed"),
            "attempts":[answer],"history":visible,"packet":report,"visibility_hash":sha(report),
            "checkpoint_hash":parent["checkpoint_hash"],"restore":receipt,"physical_probes":parent["physical_probes"]+1}

def run_one(row,parent_index=None):
    output=location(row)
    if output.exists():
        old=load(output)
        if old["job"]!=row:raise RuntimeError("archived run key collision")
        return old["status"]
    begin=time.time()
    if row["experiment"]=="core": result=core(row)
    else:
        parent=parent_index[(row["task"],row["model"],row["policy"],row["repeat"])]
        if not location(parent).exists(): return "pending_core"
        result=rescue(row,load(location(parent)))
    if result.get("decision") and result["decision"].get("choice") in ACTIONS:
        prefix_n=result["physical_probes"]-int(row["fork"] is not None)
        result["submission"]=broker.submit(row["run"],row["task"],row["split"],prefix_n,row["fork"] or "core",result["decision"]["choice"])
    result.update(job=row,started=begin,finished=time.time(),prompt_revision=PROMPT_REV,
                  model_snapshot=MODELS[ROUTES[row["model"]][0]][1],
                  weight_sha256=MODELS[ROUTES[row["model"]][0]][3])
    save(output,result)
    return result["status"]
