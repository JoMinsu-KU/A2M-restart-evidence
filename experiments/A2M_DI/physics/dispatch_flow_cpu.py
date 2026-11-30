"""Dispatch queued F1/F2 simulation intents without starting the GPU-based contact engine."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
import sys

HERE=Path(__file__).resolve().parent
sys.path[:0]=[str(HERE),str(HERE.parent)]
from physics import broker
from physics.config import load,parameters,save
from dispatch import dispatch_lock,record_result
from hydraulic_capture import acquire


def execute(uid):
    if broker.receipt(uid)["status"]!="queued":return False
    job=load(broker.OUT/"intents"/(uid+".json"))
    desc=broker.case(job["task_id"],job["split"],job["n"],job["arm"])
    f=desc["family"]
    if f=="F3":return False
    raw=broker.OUT/"raw"/(uid+".json.gz")
    if not raw.is_file():
        nominal=broker.private_raw(desc,0,"R0")
        graph=load(nominal)["sampling_operator_from_usd"]
        p=parameters(desc["split"],f,desc["index"])
        variant=int(desc["variant"][1:])
        data=acquire(p,variant,graph,240,"R0" if job["arm"]!="core" else "counterfactual",job["n"],dispatch=True)
        data["sim_dispatch_intent"]=uid
        data["native_survey_sha256"]=sha256(nominal.read_bytes()).hexdigest()
        save(raw,data)
    record_result(job,raw)
    return True


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--workers",type=int,default=2)
    cli.add_argument("--split",default="pilot")
    cli.add_argument("--ids-file",type=Path)
    args=cli.parse_args()
    if args.ids_file: ids=args.ids_file.read_text(encoding="utf8").splitlines()
    else:
        ids=[p.stem for p in (broker.OUT/"intents").glob("*.json") if
             not (broker.OUT/"receipts"/p.name).is_file() and load(p)["split"]==args.split]
    with dispatch_lock(),ThreadPoolExecutor(max_workers=args.workers) as pool:
        print("New independent simulated flow operations:",sum(pool.map(execute,ids)))
