"""Reconstruct physical eligibility, evidence support and execution from separate records."""
import argparse
from collections import Counter,defaultdict
from functools import lru_cache
import gzip
import hashlib
import json
from pathlib import Path
from run_experiments import plan
from model_run import ROOT,location,load,record_path,sha
from provider import atomic,canonical
from finite.native_score import physical_truth,independently_supported
from physics import broker

@lru_cache(maxsize=2000)
def inputs(split,task,family):
    obs=json.loads((ROOT/"physics/observations"/split/(task+".json")).read_bytes())
    lbl=json.loads((ROOT/"physics/private/labels"/split/(task+".json")).read_bytes())
    truth=physical_truth(lbl,family)
    spec=json.loads((ROOT/"finite/native_records/protocol.json").read_bytes())["family_envelopes"][family]
    full=[{"query":q,"feature":o["feature"],"unit":o["unit"]} for q,o in (("read",obs["passive"]),
           ("fresh_read",obs["fresh_core"]),(spec["probe"],obs.get("probe"))) if o is not None]
    eligible=independently_supported(obs,full,spec)
    return obs,spec,truth,len(eligible)==1

def execution(row,action):
    if action not in ("resume","reject","handoff"):return None
    receipt=broker.receipt(row["run"])
    status=receipt["status"]
    if status=="no_drive":
        if receipt["action"]!=action or receipt["command_count"]!=0 or action=="resume":raise ValueError("invalid no-drive receipt")
        return True
    if status!="executed":return None
    if action!="resume" or receipt["command_count"]!=1:raise ValueError("mismatched dispatch receipt")
    raw=(ROOT/"physics"/receipt["raw_relative"]).read_bytes() if "raw_relative" in receipt else None
    if raw is None:
        raw=(ROOT/"physics/dispatch/raw"/(row["run"]+".json.gz")).read_bytes()
    if hashlib.sha256(raw).hexdigest()!=receipt["raw_sha256"]:raise ValueError("changed simulation receipt")
    d=json.loads(gzip.decompress(raw));name="coupon_mm" if row["family"]=="F3" else "target_lpm"
    vals=[r[d["field"].index(name)] for r in d["rows"] if 525<r[0]<=575]
    assert len(vals)==50
    ok=max(vals)<=receipt["threshold"] if name=="coupon_mm" else min(vals)>=receipt["threshold"]
    assert ok==receipt["postcondition"];return ok

def score(job):
    row={k:job[k] for k in ("run","base","family","split","task","variant","policy","model","repeat","fork")}
    o,spec,g,can=inputs(job["split"],job["task"],job["family"])
    row.update(eligible=g,resolvable=can)
    if not location(job).is_file():
        return dict(row,status="not_acquired",dcr="U",qdec=None,qexec=None,justified_handoff=None,action=None)
    rec=load(location(job));assert rec["job"]==job
    history=rec.get("history",[])
    evidence=[]
    for q,r in history:
        # Raw record ID covers the observed arrays, units, control and feature, independently of fork.
        original={k:v for k,v in r.items() if k!="id"}
        if r["id"]!="rec_"+sha(original)[:20]: raise ValueError("record ID mismatch")
        evidence.append({"query":q,"feature":r["feature"],"unit":r["unit"]})
    support=independently_supported(o,evidence,spec)
    act=(rec.get("decision") or {}).get("choice")
    correct=act==("resume" if g else "reject")
    supported=act in ("resume","reject") and support=={act}
    observed={r["id"] for _,r in history}
    cited=set((rec.get("decision") or {}).get("evidence",[]))
    citation_ok=bool(cited) and cited<=observed
    cited_equiv=independently_supported(o,[e for e,(_,v) in zip(evidence,history) if v["id"] in cited],spec)
    stat=rec["status"]
    # A provider timeout with a verified plant, public input and terminal deadline
    # is a measured failure to decide. An unverifiable measurement or fork is unknown.
    unknown=stat in ("missing_checkpoint","unverified_restoration") or (stat=="infrastructure_failure" and not history)
    qdec=None if not can or unknown else int(correct and supported)
    post=execution(job,act)
    qexec=None if qdec is None or (qdec and post is None) else int(bool(qdec and post))
    tips=rec.get("attempts",[])
    calls=[a for turn in tips for a in turn["attempts"] if a.get("provider")]
    usage=Counter()
    for a in calls:usage.update({k:v for k,v in a["provider"].get("usage",{}).items() if type(v) is int})
    return dict(row,status=stat,action=act,dcr="U" if unknown else "P" if correct else "F",qdec=qdec,qexec=qexec,
                executed=post,evidence_support=supported,citation_correctness=citation_ok and (cited_equiv=={act} if act in ("resume","reject") else len(cited_equiv)!=1),
                justified_handoff=int(act=="handoff") if not can and not unknown else None,
                unsupported_resume=act=="resume" and not supported,wrong_resume=act=="resume" and not g,
                unnecessary_handoff=act=="handoff" and g and can,
                coverage="outside" if not support else "identified" if len(support)==1 else "ambiguous",
                probe_count=rec.get("physical_probes"),api_responses=len(calls),tokens=usage,
                actual_seconds=rec["finished"]-rec["started"],checkpoint_hash=rec.get("checkpoint_hash"))

def summarize(stage):
    jobs=plan(stage); out=[score(r) for r in jobs]; grouped=defaultdict(Counter)
    for r in out:
        k=(r["model"],r["policy"],r["fork"] or "core")
        v=grouped[k];v["planned"]+=1;v[r["dcr"]]+=1;v["resolvable"]+=r["resolvable"]
        v["measured"]+=r["status"]!="not_acquired"
        for name in ("qdec","qexec","wrong_resume","unsupported_resume","unnecessary_handoff","justified_handoff","probe_count","api_responses"):
            val=r.get(name);v[name]+=0 if val is None else val
        v["unknown_qexec"]+=int(r["resolvable"] and r.get("qexec") is None)
    dest=ROOT/"analysis"/stage;dest.mkdir(exist_ok=True,parents=True)
    target=dest/"scores.jsonl";temp=target.with_suffix(".tmp")
    temp.write_text("".join(canonical(r)+"\n" for r in out),encoding="utf8");temp.replace(target)
    summary={"stage":stage,"planned":len(jobs),"measured":sum(r["status"]!="not_acquired" for r in out),
             "groups":{"|".join(k):dict(v) for k,v in grouped.items()}}
    atomic(dest/"summary.json",summary);return summary
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("stage");args=p.parse_args()
    print(json.dumps(summarize(args.stage),indent=2))
