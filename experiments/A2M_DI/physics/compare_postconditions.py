"""Compare a submitted simulator action with its separately acquired no-battery operating trial."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent))
from physics import broker
from physics.config import load,save


def monitor(rec,family):
    key="coupon_mm" if family=="F3" else "target_lpm"
    index=rec["field"].index(key)
    values=[row[index] for row in rec["rows"] if 525<row[0]<=575]
    if len(values)!=50:raise ValueError("Missing independent operating window")
    observed=max(values) if family=="F3" else min(values)
    eligible=observed<=2. if family=="F3" else observed>={"F1":1.5,"F2":1.1}[family]
    return observed,eligible


def compare(ids):
    counts=Counter()
    families={}
    disagreements=[]
    raw_cache={}
    missing=[]
    for u in ids:
        receipt=broker.receipt(u)
        counts[receipt["status"]]+=1
        if receipt["status"]!="executed":continue
        job=load(broker.OUT/"intents"/(u+".json"))
        case=broker.case(job["task_id"],job["split"],job["n"],job["arm"])
        family=case["family"]
        state=broker.private_raw(case,job["n"],"counterfactual")
        raw=HERE/receipt["raw_relative"]
        if sha256(raw.read_bytes()).hexdigest()!=receipt["raw_sha256"]:raise ValueError("Operation trace integrity")
        measured,observed_eligible=monitor(load(raw),family)
        if observed_eligible!=receipt["postcondition"]:raise ValueError("Published operational result disagrees")
        if not state.exists():
            missing.append({"intent":u,"family":family,"n":job["n"]})
            continue
        if state not in raw_cache:raw_cache[state]=monitor(load(state),family)
        reference,reference_eligible=raw_cache[state]
        bound={"F1":1.5,"F2":1.1,"F3":2.}[family]
        out=families.setdefault(family,{"operated":0,"outcome_disagreements":0,
            "max_abs_measured_difference":0.,"minimum_operating_margin":None,
            "unit":"mm" if family=="F3" else "L/min"})
        out["operated"]+=1
        out["max_abs_measured_difference"]=max(out["max_abs_measured_difference"],abs(reference-measured))
        margin=abs(measured-bound)
        out["minimum_operating_margin"]=margin if out["minimum_operating_margin"] is None else min(out["minimum_operating_margin"],margin)
        if reference_eligible!=observed_eligible:
            out["outcome_disagreements"]+=1
            disagreements.append({"intent":u,"goal":reference,"actual":measured})
    return {"counts":dict(counts),"operating_comparison":families,"disagreements":disagreements,
            "missing_exact_history_references":missing,
            "unit_of_replication":"multiple submitted policy actions can share one reference operating trial"}


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("ledger",type=Path)
    cli.add_argument("--name",required=True)
    args=cli.parse_args()
    content=args.ledger.read_bytes()
    lines=content.decode("utf8").splitlines()
    ids=[json.loads(line)["intent_id"] if line.startswith("{") else line for line in lines]
    if len(ids)!=len(set(ids)):raise ValueError("Duplicate submitted intent")
    result=compare(ids)
    result["ledger_sha256"]=sha256(content).hexdigest()
    save(HERE/"audits"/("postcondition_agreement_"+args.name+".json"),result)
    print(json.dumps(result))
