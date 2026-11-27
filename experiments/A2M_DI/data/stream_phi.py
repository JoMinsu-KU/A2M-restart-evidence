"""Separate J2 input snapshot so a J1 export cannot rewrite files under a running J2 reader."""
import argparse
from pathlib import Path
import subprocess
import sys
import time

import main_judges as m
from export_main_aob import prep

MAIN = m.TOP
SNAPSHOT = m.HERE / "aob/phi_inputs"


def shared_assessment(job):
    return MAIN / "assessments" / job["judge"] / job["judge_family"] / (job["run"]+".json")


def run(checkout, workers):
    if m.read(m.BASE / "protocols/main_admission.json").get("admitted") is not True:
        raise ValueError("main is not admitted")
    m.freeze()
    jobs = [j for j in m.schedule() if j["judge"]=="J2"]
    assert len(jobs)==384
    # Same byte-preserving exporter, evaluator, prompt, IDs and durable central receipts; only the input folder is private to this sequential producer.
    m.TOP=SNAPSHOT
    m.case_location=shared_assessment
    while True:
        inventory=prep(SNAPSHOT,strict=False)
        unusable={r["id"] for r in inventory["unscorable_agent_or_infra_failures"]}
        m.launch(checkout,"phi",None,workers)
        scored=sum(shared_assessment(j).is_file() for j in jobs)
        failed=sum(j["run"] in unusable for j in jobs)
        issued=sum(shared_assessment(j).with_suffix(".issued").exists() and not shared_assessment(j).exists() for j in jobs)
        print("J2 Phi",scored,"scored",failed,"actor-unscorable",issued,"unconfirmed of",len(jobs),flush=True)
        if scored+failed+issued==len(jobs):
            break
        time.sleep(40)


if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--checkout",type=Path,required=True);p.add_argument("--workers",default=1,type=int,choices=(1,2))
    a=p.parse_args();run(a.checkout,a.workers)
