"""Freeze and replay B0–B5, handoff and finite DP on the native measurement service.

The decision runner never reads private qualification files. The separate
native_score.py audit joins measurements to independent qualification afterwards.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path

from native_contract import (FAMILY, canonical, limited_record, normalized, public_model,
                             signature, start_packet, tool_packet)
from policies import exact_reference, next_step


ROOT = Path(__file__).resolve().parent
STUDY = ROOT.parent
OUT = ROOT/"native_records"
METHODS = ("B0","B1","B2","B3","B4","B5","C0","C1")
SIZES = {"dev":192,"pilot":96,"id":240,"ood":240}


def write_once(path, content):
    path.parent.mkdir(parents=True,exist_ok=True)
    if path.exists():
        if path.read_bytes()!=content:
            raise ValueError(f"existing artifact differs: {path}")
    else:
        with path.open("xb") as f: f.write(content)


def jsonfile(path, payload):
    write_once(path, (json.dumps(payload,indent=2,ensure_ascii=False,sort_keys=True,
                                 allow_nan=False)+"\n").encode())


def jsonlines(path, payload):
    write_once(path,b"".join(canonical(r)+b"\n" for r in payload))


def filehash(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def protocol():
    code={name:filehash(ROOT/name) for name in (
        "native_study.py","native_score.py","native_contract.py","policies.py")}
    files={}
    for name in ("config.py","hydraulic_capture.py","isaac_capture.py","verify_physics.py"):
        snapshot=OUT/"development_source"/name
        if not snapshot.exists():
            write_once(snapshot,(STUDY/"physics"/name).read_bytes())
        files[name]=filehash(snapshot)
    spec={"design":"native-classical-v1","master_seed":20261125,"family_envelopes":FAMILY,
          "cores":METHODS,"eligible_responder":"admissible records only; actual source hidden",
          "weights":"uniform public candidate priors across loads, scope and irrelevant adjacent geometry",
          "budgets":{"physical_probes":8,"logical_calls":20},
          "logical_account":"one common start (task, metadata, permissions, initial), each additional tool read/probe, one terminal submit",
          "split_counts":SIZES,"rule":"B0 reads a fresh sample. B1/B3/B4/B5/C1 use a probe if needed. B2 uses every permitted probe.",
          "notes":"Each family has one independently recorded physical test. Classical comparisons cannot discriminate ranking multiple native tests.",
          "execution":"Persist intents first. No equality of decision and QER is assumed.",
          "public_code":code,"physical_source_at_freeze":files,
          "registry_sha256":filehash(STUDY/"registry"/"tasks.jsonl")}
    jsonfile(OUT/"protocol.json",spec)
    return signature(spec)


def tasks_in(split):
    return [r for r in map(json.loads,(STUDY/"registry"/"tasks.jsonl").read_bytes().splitlines())
            if r["split"]==split]


def run_task(info, proto):
    tid=info["task"]
    # No variant, actual connection, postcondition or world ID goes into a policy.
    path=STUDY/"physics"/"observations"/info["split"]/(tid+".json")
    capture=json.loads(path.read_bytes())
    family=capture["family"]
    start=start_packet(capture,family)
    model=public_model(family,start["commissioning_valid_for_target"])
    permitted=tuple(start["allowed_tests"])
    results,intents=[],[]
    for method in METHODS:
        hist=[("read",start["initial"])]
        if method=="B0":
            hist.append(("fresh_read",tool_packet(capture,"fresh_read")))
        logical=1+int(method=="B0")
        probes=0
        while True:
            visible=normalized(start,hist)
            choice=next_step(method,model,visible,permitted,permitted,8-probes)
            if choice in ("resume","reject","handoff"):
                break
            if choice not in permitted or logical>=19 or probes>=8:
                raise ValueError("inadmissible policy action")
            if any(q==choice for q,_ in hist):
                raise ValueError("duplicate noninformative native probe")
            hist.append((choice,tool_packet(capture,choice)))
            logical+=1
            probes+=1
        group=model.support(visible)
        supported=model.decision(group)
        checked=False
        if method=="B5":
            checked=True
            if choice!="handoff" and choice!=supported:
                choice="handoff"
        evidence_ids=[r["id"] for _,r in hist]
        intent_id=signature([proto,tid,method,evidence_ids,choice])[:24]
        row={"task":tid,"policy":method,"intent_id":intent_id,
             "action":choice,"history":[{"query":q,"record_id":r["id"],"feature":r["feature"],
                       "unit":r["unit"],"channel":r["channel"]} for q,r in hist],
             "probe_count":probes,"logical_calls":logical+1,"selected_support":supported,
             "model_coverage":"covered" if group else "out_of_model","enforcement_ran":checked,
             "public_start_sha256":signature(start),"public_source_sha256":filehash(path),"protocol":proto}
        results.append(row)
        intents.append({"intent_id":intent_id,"task":tid,"family":family,"base":info["base"],
                        "policy":method,"action":choice,"config_hash":signature(start),
                        "prefix_physical_tests":probes,"evidence_ids":evidence_ids})
    known=model.support(normalized(start,[("read",start["initial"])]))
    opt=exact_reference(model,known,permitted,8)
    opt={k:None if isinstance(v,float) and math.isinf(v) else v for k,v in opt.items()}
    full=[("read",start["initial"]),("fresh_read",tool_packet(capture,"fresh_read"))]
    for test in permitted: full.append((test,tool_packet(capture,test)))
    candidates=model.support(normalized(start,full))
    cert={"task":tid,"initial_candidates":len(known),"full_candidates":len(candidates),
          "resolution": ("out_of_model" if not candidates else
                         "identified" if model.decision(candidates) else "ambiguous"),
          "exact_bound_on_public_discrete_response_model":opt,
          "observation_class":"envelope_conditional; measured paired views audited separately"}
    return results,intents,cert


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage",choices=("freeze",*SIZES))
    stage=parser.parse_args().stage
    proto=protocol()
    if stage=="freeze":
        print("frozen",proto)
        return
    tasks=tasks_in(stage)
    if len(tasks)!=SIZES[stage]: raise ValueError("registry size mismatch")
    outputs,intents,references=[],[],[]
    for task in tasks:
        rows,decisions,certificate=run_task(task,proto)
        outputs.extend(rows)
        intents.extend(decisions)
        references.append(certificate)
    folder=OUT/stage
    jsonfile(folder/"capture_implementation.json",{name:filehash(STUDY/"physics"/name)
             for name in ("config.py","hydraulic_capture.py","isaac_capture.py","verify_physics.py")})
    jsonlines(folder/"policy.jsonl",outputs)
    jsonlines(folder/"intents.jsonl",intents)
    jsonlines(folder/"reference.jsonl",references)
    print(stage,len(tasks),"tasks",len(outputs),"method runs",proto)


if __name__=="__main__":
    main()
