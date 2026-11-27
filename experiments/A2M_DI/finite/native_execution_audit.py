"""Join sealed terminal intents to independently decoded post-command simulator states."""
import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import gzip
import json

from native_score import ROOT, STORE, canonical, rows
from native_study import jsonfile


def audit(split,partial):
    folder=STORE/split
    repo=ROOT/"physics"/"dispatch"
    raw_policy={r["intent_id"]:r for r in rows(folder/"policy.jsonl")}
    reference={r["task"]:r for r in rows(folder/"reference.jsonl")}
    freezing=rows(folder/"intents.jsonl")
    registry={r["task"]:r for r in rows(ROOT/"registry"/"tasks.jsonl") if r["split"]==split}
    counts=defaultdict(Counter)
    manifest={}
    for i in freezing:
        uid=i["intent_id"]
        p=raw_policy[uid]
        ledger=repo/"intents"/(uid+".json")
        artifact=repo/"receipts"/(uid+".json")
        c=counts[i["policy"]]
        resolved=reference[i["task"]]["resolution"]=="identified"
        c["n"]+=1
        c["resolvable"]+=resolved
        if not artifact.exists():
            c["pending"]+=1
            continue
        intent=json.loads(ledger.read_bytes())
        receipt=json.loads(artifact.read_bytes())
        assert intent["task_id"]==i["task"] and intent["n"]==i["prefix_physical_tests"]
        assert intent["action"]==i["action"]==receipt["action"]
        assert receipt["intent_sha256"]==sha256(canonical(intent)).hexdigest()
        assert receipt["intent_id"]==uid and intent["arm"]=="core"
        l=ROOT/"physics"/"private"/"labels"/split/(i["task"]+".json")
        eligibility=json.loads(l.read_bytes())["eligible"]
        correct=i["action"]==("resume" if eligibility else "reject")
        qdec=bool(correct and resolved and p["selected_support"]==i["action"])
        if i["action"]=="resume":
            assert (receipt["command_count"],receipt["status"])==(1,"executed")
            artifact_data=(ROOT/"physics"/receipt["raw_relative"]).read_bytes()
            assert sha256(artifact_data).hexdigest()==receipt["raw_sha256"]
            trace=json.loads(gzip.decompress(artifact_data))
            f3=i["family"]=="F3"
            assert receipt["raw_relative"]=="dispatch/raw/"+uid+".json.gz"
            cfg=trace["config" if f3 else "params"]
            assert cfg["base"]==i["base"] and cfg["family"]==i["family"] and cfg["split"]==split
            v=int(registry[i["task"]]["variant"][1:])
            if f3:
                assert trace["profile"]==("fit","miss","fit","miss","fit","miss","irrelevant","other_fit")[v]
            else:
                assert trace["variant"]==v
            assert trace["prefix_count"]==intent["n"]
            if "sim_dispatch_intent" in trace:
                assert trace["sim_dispatch_intent"]==uid
                c["raw_embedded_intent"]+=1
            else:
                c["receipt_linked_raw_without_embedded_intent"]+=1
            column=trace["field"].index("coupon_mm" if f3 else "target_lpm")
            samples=[r[column] for r in trace["rows"] if 525<r[0]<=575]
            assert len(samples)==50==receipt["window_count"]
            threshold={"F1":1.5,"F2":1.1,"F3":2.0}[i["family"]]
            measured=max(samples) if f3 else min(samples)
            achieved=measured<=threshold if f3 else measured>=threshold
            if f3:
                contact_col=trace["field"].index("coupon_stop_events")
                events=sum(r[contact_col] for r in trace["rows"] if 525<r[0]<=575)
                assert events==receipt["contact_events"] and bool(events)==achieved
            assert achieved==receipt["postcondition"] and measured==receipt["measurement"]
            c["resume_commands"]+=1
            c["achieved_resume"]+=achieved
            c["executed_violations"]+=not achieved
            qexec=qdec and achieved
        else:
            assert receipt["command_count"]==0 and receipt["status"]=="no_drive"
            assert receipt["postcondition"] is None
            c["zero_drive_receipts"]+=1
            qexec=qdec and i["action"]=="reject"
        c["qdec_observed"]+=qdec
        c["qexec_observed"]+=qexec
        manifest[uid]=sha256(artifact.read_bytes()).hexdigest()
    missing=sum(d["pending"] for d in counts.values())
    out={"split":split,"pending_receipts":missing,"policy":counts,"receipt_sha256":manifest,
         "scope":"Only submitted resumes with separate newly executed traces and zero-drive receipts on reject contribute to QER."}
    if missing:
        if not partial:raise ValueError(f"{missing} pending handler receipts; full audit not written")
    elif not partial:
        jsonfile(folder/"execution_audit.json",out)
    print(split,"pending",missing,"rescored receipts",len(manifest),"B4",dict(counts["B4"]))
    return out


if __name__=="__main__":
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("split",choices=("dev","pilot","id","ood"))
    ap.add_argument("--partial",action="store_true")
    a=ap.parse_args()
    audit(a.split,a.partial)
