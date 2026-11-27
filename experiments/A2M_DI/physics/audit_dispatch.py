"""Independent raw operation/clock verification for named frozen intent batches."""
import argparse
from collections import Counter
import gzip
import hashlib
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parent


def read(path):
    return json.loads(gzip.decompress(path.read_bytes()) if path.suffix==".gz" else path.read_bytes())


def digest(obj):
    return hashlib.sha256(json.dumps(obj,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()


def inspect(ids):
    counts=Counter()
    directions=Counter()
    windows={}
    embedded=0
    for uid in ids:
        intent=read(ROOT/"dispatch/intents"/(uid+".json"))
        receipt_path=ROOT/"dispatch/receipts"/(uid+".json")
        if not receipt_path.is_file():
            counts["pending"]+=1
            continue
        rec=read(receipt_path)
        if rec["intent_sha256"]!=digest(intent) or rec["intent_id"]!=uid:raise ValueError("Foreign receipt")
        if intent["action"]!="resume":
            if rec["command_count"] or rec["postcondition"] is not None:raise ValueError("Non-drive policy actuated plant")
            counts["no_drive"]+=1
            continue
        path=ROOT/rec["raw_relative"]
        if path.stem.split(".")[0]!=uid or hashlib.sha256(path.read_bytes()).hexdigest()!=rec["raw_sha256"]:
            raise ValueError("Wrong published acquisition")
        raw=read(path)
        if raw.get("sim_dispatch_intent"):
            if raw["sim_dispatch_intent"]!=uid:raise ValueError("Native intent mismatch")
            embedded+=1
        n=intent["n"]
        if raw.get("canonical_origin_s",0)!=2*n or raw.get("prefix_count",0)!=n:
            raise ValueError("Incorrect physical pre-history")
        fields=raw["field"]
        native=raw["rows"]
        if len(native)!=575 or [r[0] for r in native]!=list(range(1,576)):
            raise ValueError("Noncanonical sampling")
        f3="coupon_mm" in fields
        p=raw["config"] if f3 else raw["params"]
        command=fields.index("applied_external_N" if f3 else "target_command")
        probe_level=p["preload"]+3 if f3 else .95
        run_level=p["preload"]+10 if f3 else .90
        idle_level=p["preload"] if f3 else 1.
        def checks(rows,start,end,val):
            window=[r for r in rows if start<r[0]<=end]
            return len(window)==end-start and all(abs(r[command]-val)<1e-5 for r in window)
        prefix=raw.get("global_prefix_rows",[])
        for k in range(n):
            if not checks(prefix,151+200*k,199+200*k,probe_level):
                raise ValueError("Missing actual precommit physical probe")
        rescue=(intent["arm"]!="core")
        if not checks(native,151,199,probe_level if rescue else idle_level):
            raise ValueError("Incorrect exogenous battery")
        if not checks(native,502,575,run_level):
            raise ValueError("Actual operating force/valve state failed to match action")
        obs=[r for r in native if 525<r[0]<=575]
        g=[r[1]+2*n for r in obs]
        if min(g)<=5.25+2*n or max(g)>5.75+2*n+1e-7:
            raise ValueError("Monitor window not part of actual operation")
        if rec["window_global_s"]!=[5.25+2*n,5.75+2*n]:
            raise ValueError("Wrong absolute operation interval")
        ix=fields.index("coupon_mm" if f3 else "target_lpm")
        xs=[r[ix] for r in obs]
        value=max(xs) if f3 else min(xs)
        expected=value<=2 if f3 else value>={"F1":1.5,"F2":1.1}[p["family"]]
        if expected!=rec["postcondition"] or value!=rec["measurement"]:raise ValueError("Independent monitor disagreement")
        counts["executed"]+=1
        directions[(p["family"],n,intent["arm"],expected)]+=1
        windows[n]=[min(g),max(g)]
    return {"counts":dict(counts),"monitors_by_family_prefix_arm_outcome":{str(k):v for k,v in sorted(directions.items())},
            "embedded_intent_ids_in_raw":embedded,"observed_operating_sample_time_ranges_s":windows}


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("inputs",type=Path)
    cli.add_argument("--name",required=True)
    opts=cli.parse_args()
    lines=opts.inputs.read_text(encoding="utf8").splitlines()
    ids=[json.loads(line)["intent_id"] if line.startswith("{") else line for line in lines]
    results=inspect(ids)
    results["input_sha256"]=hashlib.sha256(opts.inputs.read_bytes()).hexdigest()
    (ROOT/"audits"/("dispatch_"+opts.name+".json")).write_text(json.dumps(results,indent=2),encoding="utf8")
    print(json.dumps(results))
