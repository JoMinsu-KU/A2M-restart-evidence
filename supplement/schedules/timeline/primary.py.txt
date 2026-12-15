"""Pre-specified E3 estimand. Takes independent post hoc DCR labels, never forecasts scores."""
import argparse
from collections import Counter
import json
from pathlib import Path
import numpy as np
from plan import ROOT, SEED, AGENTS, MODELS

def analyze(plans, labels, nboot=10000):
    rows=[j for j in plans if j["experiment"]=="rescue" and j["variant"] in {"V2","V3"}]
    planned_ids={j["run"] for j in rows}
    if not planned_ids or len(planned_ids)!=len(rows):
        raise ValueError("empty or duplicate planned primary entries")
    data={}
    for row in labels:
        if row["run"] not in planned_ids: continue
        if row["run"] in data or row["dcr"] not in {"P","F","U"}:
            raise ValueError("duplicate or invalid adjudication")
        data[row["run"]]=row["dcr"]
    if not data:
        return {"status":"NOT_TESTED","expected":len(rows),"observed":0,"primary":None}
    bases=sorted({row["base"] for row in rows})
    axis={b:i for i,b in enumerate(bases)}
    counts=np.zeros((len(bases),4,3),dtype=int)
    keys=set()
    for row in rows:
        b=row["base"]
        key=(b,row["variant"],row["policy"],row["model"],row["repeat"],row["fork"])
        if key in keys or row["policy"] not in AGENTS or row["model"] not in MODELS or row["repeat"] not in (0,1):
            raise ValueError("unbalanced factor")
        keys.add(key)
        index={"P":0,"F":1,"U":2}[data.get(row["run"],"U")]
        counts[axis[b],int(row["fork"][1:]),index]+=1
    if len(bases)!=60 or not (counts.sum(axis=2)==16).all():
        raise ValueError("expected sixty complete base plans with 16 observations per fork")
    strata={}
    for row in rows:
        strata.setdefault((row["family"],row["split"]),set()).add(axis[row["base"]])
    if len(strata)!=6 or any(len(v)!=10 for v in strata.values()):
        raise ValueError("expected six strata of ten configurations")
    rng=np.random.default_rng(SEED)
    draws=np.concatenate([rng.choice(sorted(v),(nboot,len(v))) for _,v in sorted(strata.items())],axis=1)
    success=counts[:,:,0]/16
    possible=(counts[:,:,0]+counts[:,:,2])/16
    output={}
    for tag,left,right in (("probe",1,2),("witness",2,3)):
        verified=success[:,right]-success[:,left]
        lower=success[:,right]-possible[:,left]
        upper=possible[:,right]-success[:,left]
        output[tag]={"verified_difference":float(verified.mean()),
                     "verified_difference_ci_97_5":np.percentile(verified[draws].mean(1),[1.25,98.75]).tolist(),
                     "identification_bounds":[float(lower.mean()),float(upper.mean())],
                     "cluster_sensitivity_outer_endpoints":[float(np.percentile(lower[draws].mean(1),1.25)),
                                                           float(np.percentile(upper[draws].mean(1),98.75))]}
    return {"status":"ADJUDICATED" if len(data)==len(rows) else "PARTIAL",
            "expected":len(rows),"observed":len(data),"unrecorded":len(rows)-len(data),
            "bases":len(bases),"by_fork_P_F_U":counts.sum(0).tolist(),"primary":output}

def self_test():
    from plan import rows
    p=rows()["planned"]
    core=[r for r in p if r["experiment"]=="rescue" and r["variant"] in {"V2","V3"}]
    assert analyze(p,[])["primary"] is None
    labels=[{"run":r["run"],"dcr":"P" if r["fork"] in {"R2","R3"} else "F"} for r in core]
    out=analyze(p,labels,100)
    assert out["primary"]["probe"]["verified_difference_ci_97_5"]==[1.0,1.0]
    assert out["primary"]["witness"]["identification_bounds"]==[0.0,0.0]
    for label in labels: label["dcr"]="U"
    assert analyze(p,labels,100)["primary"]["probe"]["identification_bounds"]==[-1.0,1.0]

if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--labels",type=Path)
    cli.add_argument("--test",action="store_true")
    args=cli.parse_args()
    if args.test:
        self_test()
        print("Synthetic fixtures pass. No empirical effect was estimated.")
    else:
        plans=[json.loads(line) for line in (ROOT/"registry/planned.jsonl").read_text().splitlines()]
        labels=[] if args.labels is None else [json.loads(line) for line in args.labels.read_text().splitlines()]
        print(json.dumps(analyze(plans,labels),indent=2))
