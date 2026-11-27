"""Admitted-run scheduler. Feed sealed local actor outputs to the immutable scoring adapter."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess
import sys
import time

import main_judges as j
from export_main_aob import prep


def stream(checkout, routes, interval):
    admission = j.read(j.BASE / "protocols/main_admission.json")
    if admission.get("admitted") is not True:
        raise ValueError("main is not admitted")
    j.freeze()
    jobs = [r for r in j.schedule() if r["judge_family"] in routes]
    python = checkout / (".venv/Scripts/python.exe" if os.name=="nt" else ".venv/bin/python")
    runner = j.HERE / "main_judges.py"
    while True:
        fresh = [r for r in jobs if j.raw_location(r).is_file() and not j.case_location(r).is_file()
                 and not j.case_location(r).with_suffix(".issued").exists()]
        if fresh:
            inv = prep(j.TOP, strict=False)
            unscorable = {e["id"] for e in inv["unscorable_agent_or_infra_failures"]}
            ready = {r["judge_family"] for r in fresh if r["run"] not in unscorable}
            def call(route):
                return subprocess.run([str(python), "-B", str(runner),"run","--checkout",str(checkout),"--route",route,
                                       "--workers","1"],check=False).returncode
            with ThreadPoolExecutor(len(routes)) as executor:
                if any(code!=0 for code in executor.map(call, sorted(ready))):
                    raise SystemExit("judge adapter reported an error")
        inv = j.read(j.TOP / "export_ledger.json")
        unscorable = {e["id"] for e in inv["unscorable_agent_or_infra_failures"]}
        scored = sum(j.case_location(r).is_file() for r in jobs)
        unusable = sum(r["run"] in unscorable for r in jobs)
        issued = sum(j.case_location(r).with_suffix(".issued").is_file() and not j.case_location(r).is_file() for r in jobs)
        print("stream", routes, "scored", scored, "actor-unscorable", unusable, "issued-unconfirmed", issued, "planned",len(jobs),flush=True)
        if scored+unusable+issued==len(jobs):
            break
        time.sleep(interval)


if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--checkout",type=Path,required=True)
    p.add_argument("--routes",nargs="+",choices=sorted(j.PORTS),default=["qwen","granite"])
    p.add_argument("--interval",type=int,default=35);args=p.parse_args()
    stream(args.checkout,args.routes,args.interval)
