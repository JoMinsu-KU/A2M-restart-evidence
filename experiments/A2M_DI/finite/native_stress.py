"""Preregistered sensor-bias intervention on recorded native signals, separate from the main."""
import argparse
from collections import Counter, defaultdict
from copy import deepcopy
import json
from pathlib import Path
from native_contract import (FAMILY, canonical, normalized, public_model, signature,
                             start_packet, tool_packet)
from native_study import METHODS, OUT, ROOT, STUDY, filehash, jsonfile, jsonlines
from policies import next_step
from native_score import independently_supported

STORE=OUT/"stress"
LEVELS={"mild":.04,"strong":.25}
FIELDS=("passive","fresh_core","fork_fresh")


def transform(observation,level):
    """Bias the entire original-channel time series; no private world/gold input."""
    delta=LEVELS[level]
    out=deepcopy(observation)
    for key in FIELDS:
        r=out[key]
        if r["unit"] not in ("L/min","bar"):
            raise ValueError("bias protocol covers only service-exposed alias-channel units")
        r["feature"]=round(r["feature"]+delta,4)
        r["observations"]=[[t,round(v+delta,4)] for t,v in r["observations"]]
    return out


def select_registry():
    all_tasks=[json.loads(l) for l in (STUDY/"registry"/"tasks.jsonl").read_bytes().splitlines()]
    selected=[]
    for family in FAMILY:
        for split in ("id","ood"):
            rows=[r for r in all_tasks if r["family"]==family and r["split"]==split]
            rank=lambda base:signature([20261125,"E4-bias-v1",family,split,base])
            bases=sorted({r["base"] for r in rows},key=rank)[:2]
            selected.extend(r for r in rows if r["base"] in bases and r["variant"] in ("V2","V3"))
    assert len(selected)==24
    return selected


def freeze():
    design={"design":"native-e4-sensor-bias-v1","native_protocol_sha":filehash(OUT/"protocol.json"),
            "implementation":filehash(Path(__file__)),"base_selection":select_registry(),
            "levels":LEVELS,"affected_packets":FIELDS,
            "units":"L/min for F1/F2; bar for F3; only reported channel affected. Independent probe unchanged.",
            "effect":"offline fault injection onto native measurements; does not change plant eligibility",
            "rationale":"Mild 0.04 is 20% of the published full-width normal alias band. Strong 0.25 exceeds its 0.20 width. No gain fitting.",
            "methods":METHODS,"primary":"coverage and action, always retain outcomes outside reference support",
            "scope":"secondary E4 probes. Sensor drift occurrence or hardware failure is unmeasured."}
    jsonfile(STORE/"protocol.json",design)
    return design


def run(split):
    design=freeze()
    ledger=[]; totals=defaultdict(Counter)
    for info in design["base_selection"]:
        if info["split"]!=split: continue
        tid=info["task"]; family=info["family"]
        old=json.loads((STUDY/"physics"/"observations"/split/(tid+".json")).read_bytes())
        for level in LEVELS:
            obs=transform(old,level)
            assert old["probe"]==obs["probe"] and old["permissions"]==obs["permissions"]
            input_hash=signature(obs)
            jsonfile(STORE/"inputs"/split/(tid+"-"+level+".json"),obs)
            for policy in METHODS:
                start=start_packet(obs,family)
                model=public_model(family,start["commissioning_valid_for_target"])
                permitted=start["allowed_tests"]
                hist=[("read",start["initial"])]
                if policy=="B0":hist.append(("fresh_read",tool_packet(obs,"fresh_read")))
                n=0
                while True:
                    measured=normalized(start,hist)
                    choice=next_step(policy,model,measured,permitted,permitted,8-n)
                    if choice in ("resume","reject","handoff"): break
                    if choice not in permitted or n>=8: raise ValueError("unauthorized native stress test")
                    hist.append((choice,tool_packet(obs,choice)))
                    n+=1
                raw=[dict(query=q,unit=r["unit"],feature=r["feature"],id=r["id"]) for q,r in hist]
                independent=independently_supported(obs,raw,design_from_native()[family])
                support=model.support(measured)
                assert bool(independent)==bool(support)
                covered=bool(support)
                if policy=="B5" and choice!="handoff" and independent!={choice}:choice="handoff"
                row={"task":tid,"base":info["base"],"level":level,"policy":policy,
                     "input_sha256":input_hash,"original_sha256":signature(old),"action":choice,
                     "coverage":"covered" if covered else "out_of_model","physical_probes":n,
                     "records":raw,"support":sorted(independent)}
                ledger.append(row)
                totals[level+"/"+policy].update({"n":1,"out_of_model":int(not covered),
                    "handoff":int(choice=="handoff"),"unsupported_decisive":int(choice!="handoff" and independent!={choice}),
                    "probes":n})
    assert len(ledger)==192
    jsonlines(STORE/split/"policy.jsonl",ledger)
    jsonfile(STORE/split/"summary.json",totals)
    print(split,len(ledger),dict(totals["mild/B4"]),dict(totals["strong/B4"]))


def design_from_native():
    return json.loads((OUT/"protocol.json").read_bytes())["family_envelopes"]


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage",choices=("freeze","id","ood"))
    mode=parser.parse_args().stage
    if mode=="freeze":
        print("E4 frozen",signature(freeze()))
    else: run(mode)
