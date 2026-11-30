"""Run fixed local-judge routes in one resident Python worker, without spawning other interpreters."""
import argparse
from pathlib import Path
import time

import main_judges as m
from export_main_aob import prep


def run(checkout,routes,interval,chunk,workers,stop_file):
    if m.read(m.BASE/"protocols/main_admission.json").get("admitted") is not True:
        raise ValueError("main has not been admitted")
    m.freeze()
    jobs=[j for j in m.schedule() if j["judge_family"] in routes]
    while not (stop_file and stop_file.is_file()):
        inv=prep(m.TOP,strict=False)
        unusable={r["id"] for r in inv["unscorable_agent_or_infra_failures"]}
        for route in routes:
            if stop_file and stop_file.is_file():break
            m.launch(checkout,route,chunk,workers)
        scored=sum(m.case_location(j).is_file() for j in jobs)
        failed=sum(j["run"] in unusable for j in jobs)
        pending_issue=sum(m.case_location(j).with_suffix(".issued").exists() and not m.case_location(j).is_file() for j in jobs)
        print("resident",routes,scored,"scored",failed,"unscorable",pending_issue,"unconfirmed of",len(jobs),flush=True)
        if scored+failed+pending_issue==len(jobs):
            break
        exported={r["run"] for r in inv["exported"]}
        awaiting=any(j["run"] in exported and not m.case_location(j).is_file() and not m.case_location(j).with_suffix(".issued").exists() for j in jobs)
        if not awaiting:
            time.sleep(interval)


if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--checkout",type=Path,required=True)
    p.add_argument("--routes",nargs="+",choices=sorted(m.PORTS),required=True)
    p.add_argument("--interval",type=int,default=30);p.add_argument("--chunk",type=int,default=8)
    p.add_argument("--workers",type=int,choices=(1,2),default=1)
    p.add_argument("--stop-file",type=Path)
    a=p.parse_args();run(a.checkout,a.routes,a.interval,a.chunk,a.workers,a.stop_file)
