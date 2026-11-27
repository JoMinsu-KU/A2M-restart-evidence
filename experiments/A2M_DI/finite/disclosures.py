"""Registered secondary matched contrasts and action/evidence transitions (spec §10.4)."""
import argparse
from collections import Counter,defaultdict
import hashlib
import json
import os
from pathlib import Path
import sys
os.environ["OPENBLAS_NUM_THREADS"]="1"
import numpy as np
from native_study import jsonfile

HERE=Path(__file__).resolve().parent
ROOT=HERE.parent
PACKS=("R0","R1","R2","R3")
PAIRS={"R1_minus_R0":(0,1),"R2_minus_R0":(0,2),"R2_minus_R1":(1,2),"R3_minus_R2":(2,3)}
MEASURES=("dcr","qdr","qer")
SCOPES=("all","M0","M1","F1","F2","F3",
        "M0_F1","M0_F2","M0_F3","M1_F1","M1_F2","M1_F3")
KEYS=("base","task","policy","model","repeat")

def read_snapshot(stage):
    p=ROOT/"analysis"/stage/"scores.jsonl";data=p.read_bytes()
    return list(map(json.loads,data.splitlines())),hashlib.sha256(data).hexdigest()

def point_state(row):
    if row["dcr"]=="U":return "unknown"
    if row["action"] in ("resume","reject"):
        return "correct" if row["dcr"]=="P" else "wrong"
    return "handoff" if row["action"]=="handoff" else "no_decision"

def official(row):
    return tuple((val==1,val is None) for val in
                 ({"P":1,"F":0,"U":None}[row["dcr"]],row["qdec"],row["qexec"]))

def scopes(row):
    return ("all",row["model"],row["family"],row["model"]+"_"+row["family"])

def prefix_status(core):
    if core["status"] in ("not_acquired","missing_checkpoint","unverified_restoration") or not core.get("coverage"):
        return "technical_unknown"
    return {"identified":"sufficient","ambiguous":"insufficient","outside":"out_of_model"}[core["coverage"]]

def switches(source,dest):
    before,after=map(point_state,(source,dest))
    same=source["action"]==dest["action"] and before in ("correct","wrong") and after in ("correct","wrong")
    gain=same and source.get("evidence_support") is False and dest.get("evidence_support") is True
    return {"planned":1,before+"_to_"+after:1,"same_decisive_action_new_support":int(gain),
            "same_correct_action_new_support":int(gain and after=="correct"),
            "changed_terminal_choice":int(source["action"]!=dest["action"] and "unknown" not in (before,after))}

def paired_values(success,uncertain,left,right):
    # Base × relation × arm × metric. The denominator is fixed before exposure.
    d=success[:,:,right,:]-success[:,:,left,:]
    lower=d-uncertain[:,:,left,:]
    upper=d+uncertain[:,:,right,:]
    result={}
    for idx,name in enumerate(("fixed","changed")):
        result[name]=(d[:,idx,:],lower[:,idx,:],upper[:,idx,:])
    result["changed_minus_fixed"]=(d[:,1,:]-d[:,0,:],lower[:,1,:]-upper[:,0,:],upper[:,1,:]-lower[:,0,:])
    return result

def bootstrap_weights(strata,nboot=10000):
    size=sum(map(len,strata.values()));weights=np.zeros((nboot,size),dtype=float)
    rng=np.random.default_rng(20261125)
    indexes=np.arange(nboot)[:,None]
    for s,indices in sorted(strata.items()):
        order=sorted(indices)
        draws=rng.choice(order,(nboot,len(order)))
        np.add.at(weights,(indexes,draws),1./size)
    return weights

def summarize_scope(records):
    bybase=sorted({r["base"] for r in records});axis={k:i for i,k in enumerate(bybase)}
    den=np.zeros((len(axis),2,4),int);plus=np.zeros((*den.shape,3),int);unknown=np.zeros_like(plus)
    strata=defaultdict(set)
    for r in records:
        b=axis[r["base"]];j=0 if r["variant"] in ("V0","V1") else 1
        a=PACKS.index(r["fork"])
        den[b,j,a]+=1
        for k,(passing,ambiguous) in enumerate(official(r)):
            plus[b,j,a,k]+=passing;unknown[b,j,a,k]+=ambiguous
        strata[r["family"],r["split"]].add(b)
    if not np.all(den==den[0,0,0]) or den[0,0,0] not in (8,16):raise ValueError("unbalanced registered alternatives")
    success=plus/den[:,:,:,None];u=unknown/den[:,:,:,None]
    sample=bootstrap_weights(strata)
    contrasts={}
    headroom={}
    for j,rel in enumerate(("fixed","changed")):
        ar={}
        for a,arm in enumerate(PACKS):
            n=int(den[:,j,a].sum())
            ar[arm]={"planned":n,"P":int(plus[:,j,a,0].sum()),"U":int(unknown[:,j,a,0].sum()),
                     "F":int(n-plus[:,j,a,0].sum()-unknown[:,j,a,0].sum()),
                     "qdr_verified":int(plus[:,j,a,1].sum()),"qer_verified":int(plus[:,j,a,2].sum()),
                     "maximum_upward_from_verified_dcr":float(1-success[:,j,a,0].mean())}
        headroom[rel]=ar
    for pair,(left,right) in PAIRS.items():
        contrasts[pair]={}
        for rel,(delta,lower,upper) in paired_values(success,u,left,right).items():
            replicates=sample@delta
            ci=np.percentile(replicates,[2.5,97.5],axis=0)
            contrasts[pair][rel]={key:{"point":float(delta[:,m].mean()),"ci95":ci[:,m].tolist(),
                                      "planned_bounds":[float(lower[:,m].mean()),float(upper[:,m].mean())],
                                      "independent_bases":len(axis)} for m,key in enumerate(MEASURES)}
    return contrasts,headroom

def joined(core,rescues):
    mapping={tuple(r[k] for k in KEYS):r for r in core}
    bykey=defaultdict(dict)
    for r in rescues:
        key=tuple(r[k] for k in KEYS)
        if r["fork"] in bykey[key]:raise ValueError("repeated packet")
        bykey[key][r["fork"]]=r
    if len(bykey)!=1920 or len(mapping)!=5760:raise ValueError("expected full registered plans")
    arm_counts=defaultdict(Counter);transitions=defaultdict(Counter)
    for key,arms in bykey.items():
        if set(arms)!=set(PACKS):raise ValueError("missing registered branch")
        parent=mapping[key]
        if parent["variant"] not in ("V0","V1","V2","V3"):raise ValueError("unregistered branch target")
        rel="fixed" if parent["variant"] in ("V0","V1") else "changed"
        level=prefix_status(parent)
        for a,r in arms.items():
            if r.get("checkpoint_hash") and parent.get("checkpoint_hash") and r["checkpoint_hash"]!=parent["checkpoint_hash"]:
                raise ValueError("fork from different decision prefix")
            for scope in scopes(r):
                x=arm_counts[scope,rel,level,a]
                x["planned"]+=1;x[r["dcr"]]+=1;x["qdr_verified"]+=r["qdec"] or 0
        for pair,(a,b) in PAIRS.items():
            changes=switches(arms[PACKS[a]],arms[PACKS[b]])
            for scope in scopes(parent):
                for tag in ("all_prefixes",level):transitions[scope,rel,tag,pair].update(changes)
    return bykey,arm_counts,transitions

def nested(kv):
    out={}
    for keys,value in sorted(kv.items()):
        here=out
        for key in keys[:-1]:here=here.setdefault(key,{})
        here[keys[-1]]=dict(value)
    return out

def run(partial=False):
    core,core_sha=read_snapshot("main");rescues,rescue_sha=read_snapshot("main_rescue")
    if not partial:
        if any(r["status"]=="not_acquired" for r in core+rescues):raise ValueError("scheduled decisions still being acquired")
        if any(r["action"]=="resume" and r.get("executed") is None for r in rescues):
            raise ValueError("later command receipts still being verified")
    _,arms,changes=joined(core,rescues)
    summary={"scores_sha256":{"main":core_sha,"main_rescue":rescue_sha},
             "unit":"within each base, fixed or changed = 2 worlds × 2 policies × 2 repeats × selected models",
             "design":"Fixed and changed share base, model, policy and repeat. Changed minus fixed is the difference of the two paired contrasts, before resampling. No additional primary.",
             "inference":"Descriptive 95% percentile intervals from 10,000 stratified base cluster resamples; no familywise adjustment for these secondary contrasts. Point = difference of verified successes on all planned rows; planned_bounds cover unknown outcomes.",
             "registered_scopes":"Pooled comparisons prescribed in §10.4. Model/family breakouts are descriptive checks on scope.",
             "pretreatment_definition":"Classification of the original core history, before the common battery; counts may differ between fixed and changed. No subgroup is substituted for primary.",
             "all_endpoints":all(r["status"]!="not_acquired" for r in core+rescues),
             "contrasts":{},"headroom":{},"pretreatment":nested(arms),"switches":nested(changes)}
    for s in SCOPES:
        rows=[r for r in rescues if s in scopes(r)]
        summary["contrasts"][s],summary["headroom"][s]=summarize_scope(rows)
    suffix=("_asof_crossed_"+rescue_sha[:12]+"_"+core_sha[:12]) if partial else ""
    jsonfile(HERE/"native_records"/("main_disclosures"+suffix+".json"),summary)
    print("Secondary matched contrasts",len(rescues),"planned across",len(SCOPES),"scopes; completed",sum(r["status"]!="not_acquired" for r in rescues))

def self_test():
    s=np.zeros((2,2,4,3));u=np.zeros_like(s)
    s[0,1,2,:]=1;s[1,1,2,:]=.5;s[:,0,1,:]=.25
    u[:,:,:,0]=.125
    p=paired_values(s,u,1,2)
    assert np.allclose(p["changed_minus_fixed"][0][:,0],[1.25,.75])
    assert np.allclose(p["changed_minus_fixed"][1][:,0],[1.0,.5])
    assert np.allclose(p["changed_minus_fixed"][2][:,0],[1.5,1.0])
    assert np.allclose(bootstrap_weights({("F1","id"):{0},("F2","id"):{1}},37),.5)
    hand={"action":"handoff","dcr":"F","evidence_support":False}
    right={"action":"resume","dcr":"P","evidence_support":True}
    wrong={"action":"reject","dcr":"F","evidence_support":False}
    assert switches(hand,right)["handoff_to_correct"]==1
    assert switches(wrong,right)["wrong_to_correct"]==1
    assert switches(right,wrong)["correct_to_wrong"]==1
    assert switches(dict(right,evidence_support=False),right)["same_correct_action_new_support"]==1
    assert prefix_status({"status":"not_acquired"})=="technical_unknown"
    fixture=[]
    for family in ("F1","F2","F3"):
        for split in ("id","ood"):
            for i in range(10):
                for v in ("V0","V1","V2","V3"):
                    for a in PACKS:
                        correct=v in ("V0","V1") or a in ("R2","R3")
                        row={"family":family,"split":split,"base":family+split+str(i),"variant":v,
                             "fork":a,"dcr":"P" if correct else "F","qdec":int(correct),"qexec":int(correct)}
                        fixture.extend(row.copy() for _ in range(8))
    contrasts,headroom=summarize_scope(fixture)
    assert headroom["changed"]["R2"]["planned"]==960
    assert headroom["changed"]["R1"]["maximum_upward_from_verified_dcr"]==1.
    probe=contrasts["R2_minus_R1"]
    assert np.isclose(probe["changed_minus_fixed"]["qdr"]["point"],1)
    assert np.allclose(probe["changed_minus_fixed"]["dcr"]["ci95"],[1.,1.])
    assert np.allclose(probe["fixed"]["qer"]["ci95"],[0.,0.])
    print("Paired interaction sign, partial bounds, clusters and transition classification verified")

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--test",action="store_true");p.add_argument("--snapshot",action="store_true")
    a=p.parse_args()
    if a.test:self_test()
    else:run(a.snapshot)
