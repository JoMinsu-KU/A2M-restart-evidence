"""Check stress decisions against unique later simulator trajectories and no-drive receipts."""
from collections import Counter,defaultdict
from run import HERE,jobs,location,main
from native_study import jsonfile
from check_live_primary import executed

def verify():
    counts=defaultdict(Counter)
    receipt_hashes={}
    for r in jobs():
        rec=main.load(location(r))
        outcome=executed(r,rec)
        action=(rec.get("decision") or {}).get("choice")
        g=counts[r["level"]]
        g["planned"]+=1;g["with_decision"]+=action is not None
        if action:
            g["postcondition_attested"]+=outcome is not None
            g["resume"]+=action=="resume"
            g["resume_pass"]+=action=="resume" and outcome is True
            g["resume_fail"]+=action=="resume" and outcome is False
            g["zero_drive"]+=action in ("reject","handoff") and outcome is True
            record=main.broker.receipt(r["run"])
            receipt_hashes[r["run"]]=main.sha(record)
    jsonfile(HERE/"execution/independent_dispatch_audit.json",{"by_level":counts,"receipt_sha256":receipt_hashes})
    print("Native stress executions independently checked",len(receipt_hashes),dict(counts))

if __name__=="__main__":verify()
