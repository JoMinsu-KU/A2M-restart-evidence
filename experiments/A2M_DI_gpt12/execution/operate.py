"""Replay each GPT restart in a new simulated plant; reconcile its raw operating record."""
import argparse
import csv
import gzip
import hashlib
import json
import math
import os
import subprocess
import sys
from collections import Counter
from pathlib import Path


HERE = Path(__file__).resolve().parent
PROJECT = HERE.parent
ARCHIVE = PROJECT.parent / "A2M_DI"
WORK = HERE / "simulation"
OUTPUT = WORK / "physics" / "dispatch"
DISPATCH_CODE = ("config.py", "broker.py", "dispatch.py", "isaac_capture.py",
                 "hydraulic_capture.py", "verify_physics.py")
PROBE = {"F1": "target_port_pulse", "F2": "branch_pulse", "F3": "workpiece_proof_load"}


def require(test, msg):
    if not test:
        raise ValueError(msg)


def unpack(path):
    raw = path.read_bytes()
    return json.loads(gzip.decompress(raw) if path.suffix == ".gz" else raw)


def file_sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def retain(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        require(path.read_bytes() == content, f"Input or frozen record changed: {path.name}")
    else:
        tmp = path.with_suffix(path.suffix+".pending")
        tmp.write_bytes(content)
        tmp.replace(path)


def json_text(obj):
    return json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False)+"\n"


def prepare():
    jobs = ARCHIVE / "analysis/scale_control/jobs.jsonl"
    pairs = {}
    for line in jobs.read_bytes().splitlines():
        row = json.loads(line)
        if row["experiment"] == "core" and row["fork"] is None:
            pairs[row["task"], row["policy"]] = row
    require(len(pairs)==48 and len({r["base"] for r in pairs.values()})==12, "Scale comparison cohort")
    require({r["variant"] for r in pairs.values()}=={"V2","V3"}, "Unexpected comparison variant")
    to_copy = {Path("physics")/file for file in DISPATCH_CODE}
    to_copy.update([Path("registry/bases.jsonl"), Path("registry/tasks.jsonl")])
    for row in pairs.values():
        if row["family"] != "F3":
            to_copy.add(Path("physics/private") / row["family"] / row["split"] /
                        row["base"] / (row["variant"].lower()+".usda"))
    manifest = {}
    for rel in sorted(to_copy):
        source = ARCHIVE/rel
        retain(WORK/rel, source.read_bytes())
        manifest[rel.as_posix()] = file_sha(source)
    manifest["source_cohort_jobs_sha256"] = file_sha(jobs)
    retain(HERE/"simulation_inputs.json", json_text(manifest).encode())
    return pairs


def gpt_traces(pairs):
    records = []
    seen = set()
    for path in sorted((PROJECT/"traces").glob("*.json.gz")):
        record = unpack(path)
        job = record["job"]
        pair = job["task"],job["policy"]
        require(pair in pairs and pair not in seen, "Unexpected or duplicate task and policy")
        archived = pairs[pair]
        for field in ("family","base","variant","split","repeat"):
            require(job[field] == archived[field], "Mismatched registered "+field)
        require(path.name==job["run"]+".json.gz", "Trace run mismatch")
        action = (record.get("decision") or {}).get("choice")
        n = record["physical_probes"]
        require(sum(tool==PROBE[job["family"]] for tool,_ in record["history"])==n, "Unreconciled diagnostic history")
        require(action in (None,"resume","reject","handoff"), "Unexpected proposed action")
        records.append((path,record))
        seen.add(pair)
    require(seen==pairs.keys(), f"Only {len(seen)}/{len(pairs)} expected final traces available")
    return records


def get_broker():
    sys.path.insert(0,str(WORK))
    from physics import broker
    require(broker.OUT.resolve()==OUTPUT.resolve(),"Refusing to dispatch outside the isolated study")
    return broker


def launch(queued):
    ids_path = HERE/"submitted_resumes.txt"
    if not queued:
        return
    candidates = [Path(p) for p in (os.environ.get("ISAAC_SIM_PYTHON"),) if p]
    candidates.extend(Path("C:/isaacsim").glob("*/python.bat"))
    launcher = next((p for p in candidates if p.is_file()),None)
    if launcher is None:
        raise RuntimeError("Set ISAAC_SIM_PYTHON to the installed Isaac Sim 4.5 launcher")
    # The ID file retains all submitted resumes; the archived worker skips completed entries.
    cmd = [str(launcher),str(WORK/"physics/dispatch.py"),"--ids-file",str(ids_path),"--batch-size","48"]
    with (HERE/"simulator.log").open("ab") as log:
        completed = subprocess.run(cmd, cwd=WORK, stdout=log, stderr=subprocess.STDOUT,
                                   env={k:v for k,v in os.environ.items() if k!="OPENAI_API_KEY"})
    if completed.returncode:
        raise RuntimeError(f"Isaac Sim exited {completed.returncode}; see simulator.log")


def judge_trace(path, rec, broker):
    job=rec["job"]
    rid=job["run"]
    action=(rec.get("decision") or {}).get("choice")
    n=rec["physical_probes"]
    row={k:job[k] for k in ("run","task","base","family","variant","split","policy")}
    row.update(trace_sha256=file_sha(path),physical_probes=n,action=action,trace_status=rec["status"])
    lab=unpack(ARCHIVE/"physics/private/labels"/job["split"]/(job["task"]+".json"))
    expected=lab["eligible"]
    row.update(eligible=expected,decision_correct=action==("resume" if expected else "reject"),
               command_count=0,receipt_status="no_terminal_proposal",postcondition=None,
               target_measurement=None,unit=None,threshold=None,operating_samples=0,
               mismatched_eligibility=False,receipt_path=None,raw_path=None,raw_sha256=None)
    if action is None:
        require(not (OUTPUT/"intents"/(rid+".json")).exists(),"Command attached to missing terminal proposal")
        return row
    ip=OUTPUT/"intents"/(rid+".json")
    rp=OUTPUT/"receipts"/(rid+".json")
    it=unpack(ip); receipt=unpack(rp)
    require(it["intent_id"]==rid and it["task_id"]==job["task"] and it["arm"]=="core" and
            it["action"]==action and it["n"]==n and it["capability"]=="simulator_only","Intent mismatch")
    require(receipt["intent_id"]==rid and receipt["action"]==action and
            receipt["intent_sha256"]==broker.fingerprint(it),"Receipt mismatch")
    row.update(command_count=receipt["command_count"],receipt_status=receipt["status"],receipt_path=rp.relative_to(PROJECT).as_posix())
    if action!="resume":
        require(receipt["command_count"]==0 and receipt["status"]=="no_drive" and receipt["postcondition"] is None,"Unsolicited operation")
        require(not (OUTPUT/"raw"/(rid+".json.gz")).exists(),"Unexpected operating file for no-drive receipt")
        return row
    require(receipt["command_count"]==1 and receipt["status"]=="executed","Missing independent operation")
    raw=WORK/"physics"/receipt["raw_relative"]
    require(raw.resolve()==(OUTPUT/"raw"/(rid+".json.gz")).resolve(),"Foreign operating trace")
    digest=file_sha(raw)
    require(digest==receipt["raw_sha256"],"Operating SHA mismatch")
    data=unpack(raw)
    plant=data["config"] if job["family"]=="F3" else data["params"]
    require(plant["base"]==job["base"] and data["sim_dispatch_intent"]==rid and
            data["prefix_count"]==n and data["fork"]=="counterfactual" and data["physics_hz"]==240,
            "Incorrect plant, history, arm, simulator rate or command binding")
    f3=job["family"]=="F3"
    target="coupon_mm" if f3 else "target_lpm"
    threshold={"F1":1.5,"F2":1.1,"F3":2.0}[job["family"]]
    ix=data["field"].index(target)
    scored=[r for r in data["rows"] if 525<int(r[0])<=575]
    require([int(r[0]) for r in scored]==list(range(526,576)),"Incorrect independent measurement window")
    vals=[r[ix] for r in scored]
    require(all(math.isfinite(v) for v in vals),"Nonfinite operating sample")
    level=max(vals) if f3 else min(vals)
    passed=level<=threshold if f3 else level>=threshold
    require(level==receipt["measurement"] and passed==receipt["postcondition"] and threshold==receipt["threshold"] and
            receipt["window_global_s"]==[5.25+2*n,5.75+2*n],"Postcondition reconciliation failed")
    if f3:
        events=sum(r[data["field"].index("coupon_stop_events")] for r in scored)
        require(events==receipt["contact_events"] and (events>0)==passed,"PhysX contact mismatch")
    row.update(postcondition=passed,target_measurement=level,unit=receipt["unit"],threshold=threshold,
               operating_samples=len(vals),mismatched_eligibility=passed!=expected,
               raw_path=raw.relative_to(PROJECT).as_posix(),raw_sha256=digest)
    return row


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=("prepare","run","verify"))
    args=parser.parse_args()
    pairs=prepare()
    if args.action=="prepare":
        print("Frozen simulator code and USDs ready for 48 registered task-policy pairs.", flush=True)
        return
    records=gpt_traces(pairs)
    broker=get_broker()
    if args.action=="run":
        queued=[]
        resumes=[]
        for _,rec in records:
            job=rec["job"]
            action=(rec.get("decision") or {}).get("choice")
            if action is None: continue
            receipt=broker.submit(job["run"],job["task"],job["split"],rec["physical_probes"],"core",action)
            if action=="resume":
                resumes.append(job["run"])
                if receipt["status"]=="queued":
                    queued.append(job["run"])
        retain(HERE/"submitted_resumes.txt",("\n".join(resumes)+"\n").encode() if resumes else b"")
        launch(queued)
    rows=[judge_trace(p,r,broker) for p,r in records]
    with (HERE/"execution.csv").open("w",newline="",encoding="utf8") as out:
        writer=csv.DictWriter(out, fieldnames=list(rows[0]))
        writer.writeheader();writer.writerows(rows)
    stats={}
    for policy in ("L0","L1","all"):
        rr=[r for r in rows if policy=="all" or r["policy"]==policy]
        stats[policy]=dict(n=len(rr),actions=dict(Counter(r["action"] or "no_terminal_proposal" for r in rr)),
                           drives=sum(r["command_count"] for r in rr),
                           qualifying_drives=sum(r["postcondition"] is True for r in rr),
                           failing_drives=sum(r["postcondition"] is False for r in rr),
                           no_drive_receipts=sum(r["receipt_status"]=="no_drive" for r in rr),
                           drive_outcomes_differing_from_prior_eligibility=sum(r["mismatched_eligibility"] for r in rr))
    report={"scores":stats,"per_run_csv_sha256":file_sha(HERE/"execution.csv"),
            "raw_operating_samples_recomputed":sum(r["operating_samples"] for r in rows),
            "scope":"Independent post-command 240 Hz simulator execution for every resume. Reject/handoff produce zero-drive receipts."}
    (HERE/"execution_summary.json").write_text(json_text(report),encoding="utf8")
    print(json_text(report),flush=True)


if __name__=="__main__":
    main()
