"""Adjudicate all stress conditions, including observations outside commissioning support."""
import argparse
from collections import Counter,defaultdict
from functools import lru_cache
import json
from run import HERE,FINITE,ROOT,jobs,location,main,observation
from native_score import independently_supported,physical_truth
from native_study import jsonfile,jsonlines
from score_live import execution

@lru_cache(maxsize=None)
def truth(split,task,family):
    return physical_truth(json.loads((ROOT/"physics/private/labels"/split/(task+".json")).read_bytes()),family)

def model_coverage(s):
    return "outside" if not s else "identified" if len(s)==1 else "ambiguous"

def adjudicate(row,spec):
    rec=main.load(location(row))
    assert rec["job"]==row
    obs=json.loads(observation(row).read_bytes())
    hist=[]
    for query,record in rec["history"]:
        content={k:v for k,v in record.items() if k!="id"}
        assert record["id"]=="rec_"+main.sha(content)[:20]
        hist.append(dict(content,query=query))
    avail=[dict(r,query=q) for q,r in (("read",obs["passive"]),("fresh_read",obs["fresh_core"]),(spec["probe"],obs["probe"])) if r]
    assert hist[0]["query"]=="read"
    support=lambda history:independently_supported(obs,history,spec)
    supported,initial,full=map(support,(hist,hist[:1],avail))
    eligible=truth(row["split"],row["task"],row["family"])
    decision=(rec.get("decision") or {}).get("choice")
    correct=decision==("resume" if eligible else "reject")
    unknown=rec["status"] in ("missing_checkpoint","unverified_restoration","infrastructure_failure")
    identified=model_coverage(full)=="identified"
    qdec=int(correct and supported=={decision}) if identified and not unknown else None
    post=execution(row,decision)
    return dict({k:row[k] for k in ("task","base","family","split","level","policy","model","run","variant")},
                status=rec["status"],action=decision,physically_eligible=eligible,
                dcr="U" if unknown else ("P" if correct else "F"),
                initial_coverage=model_coverage(initial),available_coverage=model_coverage(full),selected_coverage=model_coverage(supported),
                probe_count=rec["physical_probes"],unsupported_decisive=decision in ("resume","reject") and supported!={decision},
                wrong_resume=decision=="resume" and not eligible,supported_actions=sorted(supported),
                qdr=qdec,postcondition=post,qer=(None if qdec is None or (qdec and post is None) else int(qdec and post)))

def run(split,require_execution):
    spec=json.loads((FINITE/"native_records/protocol.json").read_bytes())["family_envelopes"]
    planned=[r for r in jobs() if r["split"]==split]
    results=[adjudicate(r,spec[r["family"]]) for r in planned if location(r).is_file()]
    if len(results)!=len(planned):raise ValueError("not all scheduled LLM outputs captured")
    pending=sum(r["action"]=="resume" and r["postcondition"] is None for r in results)
    if require_execution and pending:raise ValueError(f"{pending} real simulator commands pending")
    counts=defaultdict(Counter)
    for r in results:
        c=counts["/".join(r[k] for k in ("level","model","policy"))]
        c.update(["n",r["dcr"],r["action"] or "no_decision","initial_"+r["initial_coverage"],
                  "available_"+r["available_coverage"],"selected_"+r["selected_coverage"]])
        for k in ("wrong_resume","unsupported_decisive","probe_count","qdr","qer"):c[k]+=r[k] or 0
        c["qdr_den"]+=r["qdr"] is not None
        c["qer_den"]+=r["qer"] is not None
    folder=HERE/("execution" if require_execution else "decision")/split
    if not require_execution:
        for row in results:
            row.pop("qer");row.pop("postcondition")
        for c in counts.values():del c["qer"];del c["qer_den"]
    jsonlines(folder/"scores.jsonl",results)
    jsonfile(folder/"summary.json",{"scheduled":len(planned),"captured":len(results),"by_condition":counts,
             "scope":"Counterfactual action correctness counts covered and uncovered decisions. QDR is conditional on unique reference support."})
    print("E4 captured and scored",split,len(results),"pending dispatch",pending)

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("split",choices=["id","ood"])
    parser.add_argument("--require-execution",action="store_true")
    a=parser.parse_args();run(a.split,a.require_execution)
