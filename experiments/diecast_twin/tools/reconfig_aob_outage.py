"""Replay native IBM telemetry availability only, on a separate twin historian stress test."""
from collections import Counter
from datetime import datetime, timedelta
from hashlib import sha256
import json
from pathlib import Path
import statistics
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from control.aob_replay import telemetry_window
from process.reconfig_physics import simulate, WINDOW
from tools.compare_meters import save_json

OUT = ROOT/"evidence/reconfiguration/assetopsbench"
CHANNEL = "Pneumatic_Panel_Pressure_bar"
# Fixed before replay. Both the completeness rule and backup recorder are study assumptions.
TARGET = 0.80


def daily_availability():
    start = datetime(2020,4,10)
    days = []
    for n in range(17):
        begin = start + timedelta(days=n)
        end = begin + timedelta(hours=21)
        data = telemetry_window("mp_1",begin,end,end,[CHANNEL])
        buckets = {int((datetime.fromisoformat(r["timestamp"]).replace(tzinfo=None)-begin).total_seconds()//3600)
                   for r in data["samples"] if CHANNEL in r["values"]}
        days.append({"source_date":begin.date().isoformat(), "present":[i in buckets for i in range(21)]})
    return days


def classify(command,physical,threshold):
    if statistics.median(physical) <= threshold:
        return "normal"
    return "overlap" if statistics.median(command) >= .5 else "stuck"


def run():
    masks = daily_availability()
    rows = []
    for cause in ("normal","stuck","overlap"):
        full = simulate(cause)
        proof = [r for r in full if WINDOW[0] <= r["t_s"] <= WINDOW[1]]
        assert len(proof)==21
        # Last confirmed reading before the diagnostic event when the valve was at rest.
        cache = next(r for r in full if r["t_s"]==1.9)
        for day in masks:
            seen = [r for keep,r in zip(day["present"],proof) if keep]
            fresh = len(seen)/len(proof) >= TARGET
            decisions = {}
            cmd,pos = [],[]
            previous = cache
            for valid,measurement in zip(day["present"],proof):
                if valid:
                    previous = measurement
                cmd.append(previous["aux_command"])
                pos.append(previous["aux_spool"])
            decisions["historian_forward_fill"] = [classify(cmd,pos,.5),fresh,"historian"]
            if fresh:
                current = classify([r["aux_command"] for r in seen],[r["aux_spool"] for r in seen],.5)
                for name in ("freshness_gate","alternate_independent_logger","alternate_shared_outage"):
                    decisions[name] = [current,True,"historian"]
            else:
                decisions["freshness_gate"] = ["unresolved",False,"request_live_recording"]
                decisions["alternate_shared_outage"] = ["unresolved",False,"request_live_recording"]
                backup = classify([r["aux_command"] for r in proof],[r["aux_nl_min"] for r in proof],5.)
                decisions["alternate_independent_logger"] = [backup,True,"edge_command_and_branch_flow"]
            for policy,(decision,supported,source) in decisions.items():
                rows.append({"cause":cause,"source_date":day["source_date"],"fresh_bins":len(seen),
                             "policy":policy,"decision":decision,"source":source,"grounded_correct":supported and decision==cause,
                             "unsupported_call":not supported and decision!="unresolved","deferred":decision=="unresolved",
                             "correct_cause":decision==cause})
    result = {}
    for policy in sorted({r["policy"] for r in rows}):
        records = [r for r in rows if r["policy"]==policy]
        result[policy] = dict(n=len(records), **{k:sum(r[k] for r in records) for k in
                                   ("correct_cause","grounded_correct","unsupported_call","deferred")})
    summary = {"coverage_threshold":TARGET,"source":"IBM AssetOpsBench mp_1, derived from UCI MetroPT-3",
               "input_csv_sha256":sha256((ROOT/"assets/aob/mp_1.csv").read_bytes()).hexdigest(),
               "method":"Presence of each of 21 hourly bins from midnight on each date masks one ordered 20 Hz proof sample. No pressure values or physical downtime durations transferred.",
               "backup_assumption":"Current valve command copy and branch flow have an independent edge logger in one arm, or share the historian outage in the other.",
               "domain":"commissioned serial and mapping known; stable three simulated states in diagnostic interval; no IBM fault labels used",
               "missing_bin_histogram":dict(Counter(21-sum(d["present"]) for d in masks)), "policies":result}
    save_json(OUT/"masks.json",masks)
    save_json(OUT/"results.json",rows)
    save_json(OUT/"summary.json",summary)
    print(json.dumps(summary,indent=2))


if __name__=="__main__":
    run()
