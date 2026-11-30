"""Retain the exact model-stage denominator and independently audit all emitted actuator decisions."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys
import time

HERE=Path(__file__).resolve().parent
sys.path[:0]=[str(HERE),str(HERE.parent),str(HERE.parent/"tools")]
from audit_dispatch import inspect
from compare_postconditions import compare
from model_run import load,location
from physics import broker
from physics.config import save
from run_experiments import plan


def audit(stage):
    if stage=="s14":
        ledger=HERE.parent/"analysis/scale_control/jobs.jsonl"
        if not ledger.exists():return False
        jobs=[json.loads(row) for row in ledger.read_bytes().splitlines()]
        if len(jobs)!=240 or any(j["model"]!="S14" for j in jobs):
            raise ValueError("Secondary scale ledger must stay separate from confirmatory policy runs")
    else:
        jobs=plan(stage)
    absent=[j for j in jobs if not location(j).is_file()]
    if absent:return False
    statuses=Counter()
    terminal=[]
    for j in jobs:
        rec=load(location(j))
        act=(rec.get("decision") or {}).get("choice")
        statuses[rec["status"]]+=1
        if act not in ("resume","reject","handoff"):continue
        u=j["run"]
        receipt=broker.receipt(u)
        if receipt["status"] in ("unknown","queued"):return False
        if receipt["action"]!=act:raise ValueError("Execution bound to a different policy decision")
        terminal.append(u)
    terminal.sort()
    proof={"stage":stage,"planned":len(jobs),"acquired":len(jobs),"statuses":dict(statuses),
           "emitted_terminal":len(terminal),"without_terminal":len(jobs)-len(terminal),
           "terminal_id_sha256":sha256("\n".join(terminal).encode()).hexdigest(),
           "period_and_command_checks":inspect(terminal),"comparison":compare(terminal)}
    save(HERE/"audits"/f"live_operations_{stage}.json",proof)
    print(stage,"verified executions",proof["period_and_command_checks"]["counts"],flush=True)
    return True


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("stage",nargs="+",choices=["dev","dev2","dev3","pilot","pilot_rescue","main","main_rescue","s14"])
    cli.add_argument("--hours",type=int,default=9)
    args=cli.parse_args()
    due=list(args.stage);deadline=time.monotonic()+args.hours*3600
    while due and time.monotonic()<deadline:
        for stage in list(due):
            if audit(stage):due.remove(stage)
        if due:time.sleep(45)
    if due:raise SystemExit(f"Awaiting complete episode/operation ledgers: {due}")
