"""Describe observed episodes; confirmation is restricted to primary.analyze()."""
import argparse
import csv
import hashlib
import itertools
import json
from collections import Counter,defaultdict
from pathlib import Path
import numpy as np
from primary import analyze
from run_experiments import ROOT, plan
from provider import atomic
from model_run import load,location

def read_rows(path):
    return [json.loads(line) for line in path.read_bytes().splitlines()]

def csv_table(path, rows):
    if not rows:
        return
    fields=list(dict.fromkeys(key for row in rows for key in row))
    with path.open("w",encoding="utf-8",newline="") as stream:
        out=csv.DictWriter(stream,fieldnames=fields)
        out.writeheader()
        out.writerows(rows)

def grouping(rows,axes):
    groups=defaultdict(list)
    for r in rows:
        groups[tuple(r[k] for k in axes)].append(r)
    return [(dict(zip(axes,key)),grp) for key,grp in sorted(groups.items(),key=lambda p:str(p[0]))]

def metrics(rows):
    n=len(rows)
    logical=[r["logical_calls"] for r in rows if r["logical_calls"] is not None]
    times=[r["actual_seconds"] for r in rows if r.get("actual_seconds") is not None]
    result=dict(rows=n,bases=len({r["base"] for r in rows}),P=sum(r["dcr"]=="P" for r in rows),
        F=sum(r["dcr"]=="F" for r in rows),U=sum(r["dcr"]=="U" for r in rows),
        resolvable=sum(r["resolvable"] for r in rows),unresolvable=sum(not r["resolvable"] for r in rows),
        actually_ineligible=sum(not r["eligible"] for r in rows),
        eligible_resolvable=sum(r["eligible"] and r["resolvable"] for r in rows),
        qdec_unknown=sum(r["resolvable"] and r["qdec"] is None for r in rows),
        qexec_unknown=sum(r["resolvable"] and r["qexec"] is None for r in rows),
        resumes=sum(r["action"]=="resume" for r in rows),rejects=sum(r["action"]=="reject" for r in rows),
        handoffs=sum(r["action"]=="handoff" for r in rows),
        receipts_success=sum(r["action"]=="resume" and r.get("executed") is True for r in rows),
        executed_violations=sum(r["action"]=="resume" and r.get("executed") is False for r in rows),
        resume_receipts_pending=sum(r["action"]=="resume" and r.get("executed") is None for r in rows),
        no_decision=sum(r["action"] is None for r in rows),logical_calls=sum(logical),
        median_wall_seconds=round(float(np.median(times)),3) if times else None,
        evidence_sufficient=sum(r.get("coverage")=="identified" for r in rows),
        selective_evidence_correct=sum(r.get("citation_correctness") is True for r in rows))
    for field in ("qdec","qexec","wrong_resume","unsupported_resume","justified_handoff","unnecessary_handoff","probe_count","api_responses"):
        result[field]=sum(r.get(field) or 0 for r in rows)
    for field in ("prompt_tokens","completion_tokens"):
        result[field]=sum(r.get("tokens",{}).get(field,0) for r in rows)
    return result

def annotate(job,r):
    if not location(job).exists():
        return dict(r,logical_calls=None,first_failure="unacquired",failure_labels=None)
    rec=load(location(job))
    flags=[]
    if r["dcr"]=="U":flags.append("evaluation_failure")
    if not r["resolvable"]:flags.append("information_unavailable")
    if r["resolvable"] and r["coverage"]=="ambiguous":flags.append("information_not_acquired")
    if r["coverage"]=="outside":flags.append("out_of_model")
    if r["coverage"]=="identified" and r["dcr"]=="F":flags.append("information_not_used")
    if r["qdec"] and r.get("executed") is False:flags.append("execution_failure")
    logical=len(rec.get("rpc",())) if not job["fork"] else 0
    return dict(r,logical_calls=logical,first_failure=next(iter(flags),"none"),failure_labels="|".join(flags))

def arm_pairs(records):
    by_key=defaultdict(dict)
    for r in records:
        key=(r["base"],r["split"],r["family"],r["model"],r["policy"],r["repeat"],r["variant"])
        if r["fork"] in by_key[key]:raise ValueError("duplicate fork")
        by_key[key][r["fork"]]=r
    out=[]
    for key,arms in by_key.items():
        if set(arms)!={"R0","R1","R2","R3"}:raise ValueError("incomplete registered quartet")
        verified={r.get("checkpoint_hash") for r in arms.values() if r.get("checkpoint_hash")}
        if len(verified)>1:raise ValueError("changed ancestor")
        for lft,rgt in (("R0","R1"),("R1","R2"),("R2","R3")):
            a,b=arms[lft],arms[rgt]
            out.append(dict(zip(("base","split","family","model","policy","repeat","variant"),key),
                left=lft,right=rgt,earlier=a["action"],later=b["action"],from_PFU=a["dcr"],to_PFU=b["dcr"],
                evidence_before=a.get("coverage"),evidence_after=b.get("coverage"),citation_after=b.get("citation_correctness"),
                decision_before=a["qdec"],decision_after=b["qdec"],changed=a["action"]!=b["action"],checkpoint=next(iter(verified),None)))
    return out

def secondary_pairs(rows):
    out=[]
    for scope in ("all","id","ood"):
        for model in ("M0","M1"):
            for target in ("qdec","wrong_resume","probe_count"):
                sub=[r for r in rows if r["model"]==model and (scope=="all" or r["split"]==scope) and (target!="qdec" or r["resolvable"])]
                strata=defaultdict(list)
                for axes,g in grouping(sub,("base","split","family")):
                    m={p:[r.get(target) for r in g if r["policy"]==p] for p in ("L0","L1")}
                    if not all(v and None not in v for v in m.values()):continue
                    strata[(axes["split"],axes["family"])].append(np.mean(m["L1"])-np.mean(m["L0"]))
                if not strata:continue
                rng=np.random.default_rng(20261125)
                vals=[np.asarray(v) for _,v in sorted(strata.items())]
                means=np.concatenate([rng.choice(v,(10000,len(v))) for v in vals],axis=1).mean(axis=1)
                out.append(dict(scope=scope,model=model,metric=target,independent_bases=sum(map(len,vals)),L1_minus_L0=np.concatenate(vals).mean(),
                                low95=np.percentile(means,2.5),high95=np.percentile(means,97.5)))
    return out

def compile_stage(stage):
    dest=ROOT/"analysis"/stage
    path=dest/"scores.jsonl"
    raw_scores=read_rows(path);jobs=plan(stage)
    idx={r["run"]:r for r in raw_scores}
    if set(idx)!={j["run"] for j in jobs} or len(raw_scores)!=len(jobs):raise ValueError("score join mismatch")
    rows=[annotate(j,idx[j["run"]]) for j in jobs]
    for r in rows:r["relation"]="changed" if r["variant"] in ("V2","V3") else "fixed" if r["variant"] in ("V0","V1") else "other"
    for label,axes in [("overall",("model","policy","fork")),("mechanism",("family","model","policy","fork")),
                       ("strata",("split","family","relation","model","policy","fork")),("configuration",("base","relation","model","policy","fork")),
                       ("variant",("split","variant","model","policy","fork")),("failures",("model","policy","fork","first_failure"))]:
        csv_table(dest/(label+".csv"),[dict(key,**metrics(records)) for key,records in grouping(rows,axes)])
    csv_table(dest/"costs_and_failures.csv",[{k:r.get(k) for k in ("run","base","model","policy","fork","variant","logical_calls","probe_count","qdec","qexec","actual_seconds","first_failure","failure_labels")} for r in rows])
    if "rescue" in stage:
        csv_table(dest/"paired_changes.csv",arm_pairs(rows))
        if stage=="main_rescue":
            out=analyze(jobs,raw_scores)
            out["score_file_sha256"]=hashlib.sha256(path.read_bytes()).hexdigest()
            atomic(dest/"primary.json",out)
    elif stage=="main":csv_table(dest/"secondary_policy_contrasts.csv",secondary_pairs(rows))
    print(stage,len(rows),len({r["base"] for r in rows}),flush=True)
if __name__=="__main__":
    ap=argparse.ArgumentParser()
    ap.add_argument("stages",nargs="+")
    for s in ap.parse_args().stages:compile_stage(s)
