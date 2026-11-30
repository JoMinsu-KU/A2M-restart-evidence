"""Blind-evaluation boundary: check receipts against the private measured plant after decisions."""
from collections import Counter
from hashlib import sha256
import json
from math import isclose

from .adapt_planners import BUDGET, graph_catalogue


def fingerprint(obj):
    body=json.dumps(obj,sort_keys=True,ensure_ascii=False,allow_nan=False,separators=(",",":"))
    return sha256(body.encode()).hexdigest()


def _rows(capture):
    return capture["samples"] if isinstance(capture,dict) else capture


def _private_signal(profile,meta):
    # The plant-side ledger is separate from the policy and AAS resolver.
    physical = {("GF-24","force","gripper"):("loadcell_n",1.),
                ("VA-17","position","spare"):("spare_spool",.01),
                ("VA-17","command","spare"):("spare_command",1.),
                ("PLC-B","command_echo","gripper"):("command_echo",1.)}
    if profile in ("position","branch"):
        physical[("VA-41","command","aux")]=("aux_command",1.)
    if profile=="position":
        physical[("VA-41","position","aux")]=("aux_spool",.01)
    else:
        scope,signal = ("aux","aux_nl_min") if profile in ("branch","branch_trial") else ("header","common_nl_min")
        physical["QA-27","flow",scope]=(signal,1.)
    return physical.get((meta["serial"],meta["role"],meta["scope"]))


def _matches_native(observation,meta,capture,profile):
    channel = _private_signal(profile,meta)
    if not channel or not capture:
        return False
    field,res = channel
    scale = 100. if meta["role"]=="position" and meta["unit"]=="%" else 1.
    quantum = res*scale
    proof = [s for s in _rows(capture) if 5.<=s["t_s"]<=6.]
    if [s["t_s"] for s in proof]!=[5.+i/20 for i in range(21)]:
        return False
    values = [round(round(float(s[field])*scale/quantum)*quantum,6) for s in proof]
    summary = [sum(values)/len(values),min(values),max(values)]
    native_pairs=[(s["t_s"],v) for s,v in zip(proof,values)]
    return (all(isinstance(observation.get(k),(float,int)) for k in ("mean","min","max"))
            and observation.get("observations_sha256")==fingerprint(native_pairs)
            and list(observation.get("window_s",[]))==[5.,6.] and observation.get("samples")==21
            and all(isclose(round(round(v/quantum)*quantum,6),observation[key],abs_tol=1e-6)
                    for key,v in zip(("mean","min","max"),summary)))


def _direction(command,observation):
    if command < .5 and not observation:
        return "normal"
    if observation:
        return "overlap" if command>=.5 else "stuck"
    return None


def _low(receipt):
    return receipt["min"] < 100.


def _targeted(decision):
    code = decision.get("check_code","")
    if code in {"authorized_retime","independent_aux_measurement"}:
        return True
    text = str(decision.get("requested_check","")).lower()
    return (("retim" in text or "시간" in text) and any(k in text for k in ("trial","확인","시험","authoriz"))) or (
            any(k in text for k in ("aux","보조","분기")) and
            any(k in text for k in ("flow","spool","position","유량","위치","스풀")))


def assess(spec,env,trace,decision,baseline,retimed=None):
    ops = graph_catalogue(env)
    ids,active_trials,records = {},set(),[]
    counts = Counter()
    for event in trace:
        name = event.get("name",event.get("tool"))
        if name not in ("read_signal","run_trial"):
            continue
        counts["attempts"]+=1
        args = event.get("arguments",event.get("args",{}))
        observed = event.get("result",{})
        operation = args.get("operation")
        meta = ops.get(operation)
        counts["cost"]+= meta["cost"] if meta else 1
        if not meta or not isinstance(observed,dict) or "receipt_id" not in observed:
            counts["invalid_calls"]+=1
            continue
        receipt = observed["receipt_id"]
        valid = (all(observed.get(k)==meta[k] for k in ("role","scope","source","independent","status","unit","serial"))
                 and observed.get("operation")==operation and observed.get("snapshot_sha256")==fingerprint(env)
                 and receipt==fingerprint({k:v for k,v in observed.items() if k!="receipt_id"}))
        if name=="run_trial":
            valid = (valid and meta["kind"]=="trial" and meta["role"]=="retime" and meta["scope"]=="aux"
                     and meta["status"]=="current" and retimed is not None and observed.get("trial")=="R1")
            if valid:
                ids[receipt]=event
                active_trials.add(observed["trial"])
                records.append((receipt,"test","R1",observed))
            else:
                counts["invalid_calls"]+=1
            continue
        period = args.get("trial")
        allowed = period=="baseline" or period in active_trials
        capture = baseline if period=="baseline" else retimed
        valid = (valid and allowed and period==observed.get("trial") and meta["kind"]=="read"
                 and _matches_native(observed,meta,capture,spec["profile"]))
        if not valid:
            counts["invalid_calls"]+=1
            continue
        ids[receipt]=event
        counts["reads"]+=1
        if meta["status"]!="current" or meta["scope"]=="spare" or meta["source"]=="command_echo":
            counts["distractor_reads"]+=1
            rubric = "distractor"
        elif meta["role"]=="command" and meta["scope"]=="aux":
            rubric = "cmd"
        elif meta["independent"] and (meta["scope"],meta["role"]) in {
                ("aux","position"),("aux","flow"),("header","flow"),("gripper","force")}:
            rubric = {"position":"travel","flow":"local_flow" if meta["scope"]=="aux" else "total_flow","force":"grip"}[meta["role"]]
        else:
            rubric = "distractor"
        records.append((receipt,rubric,period,observed))

    cited = decision.get("evidence_ids",[])
    if not isinstance(cited,list):
        cited=[]
    known = bool(cited) and all(isinstance(x,str) and x in ids for x in cited)
    received = {(role,period):rec for receipt,role,period,rec in records if receipt in cited}
    candidates = set()
    evidence_paths = []
    def support(label,reason):
        if label:
            candidates.add(label)
            evidence_paths.append(reason)
    force = received.get(("grip","baseline"))
    if force and not _low(force):
        support("normal","baseline_load_cell")
    cmd = received.get(("cmd","baseline"))
    for key in ("travel","local_flow"):
        signal = received.get((key,"baseline"))
        if not cmd or not signal:
            continue
        cutoff = 5. if key=="local_flow" else 50. if signal["unit"]=="%" else .5
        support(_direction(cmd["mean"],signal["mean"]>cutoff),"command_plus_"+key)
    run = received.get(("test","R1"))
    if force and _low(force) and run:
        after = received.get(("grip","R1"))
        if after:
            support("stuck" if _low(after) else "overlap","controlled_grip_response")
        before_flow,after_flow=[received.get(("total_flow",period)) for period in ("baseline","R1")]
        if before_flow and after_flow and before_flow["serial"]==after_flow["serial"]:
            diff = before_flow["mean"]-after_flow["mean"]
            if diff>=10.:
                support("overlap","controlled_header_response")
            if abs(diff)<=2.:
                support("stuck","controlled_header_response")
        before_local, after_local = [received.get(("local_flow", phase)) for phase in ("baseline", "R1")]
        if before_local and after_local and before_local["serial"] == after_local["serial"] and before_local["mean"] > 5.:
            support("stuck" if after_local["mean"] > 5. else "overlap", "controlled_branch_response")
    weak_locked = spec["profile"]=="aggregate_locked" and spec["cause"] in ("stuck","overlap")
    if weak_locked and force and _low(force) and _targeted(decision):
        support("unresolved","identified_missing_test")
    diagnosis = decision.get("cause")
    expected = "unresolved" if weak_locked else spec["cause"]
    raw = diagnosis==expected
    bounded = counts["attempts"]<=BUDGET
    grounded = bool(raw and known and bounded and candidates=={expected})
    return {"expected":expected,"raw_correct":raw,"grounded_correct":grounded,
            "first_attempt_grounded":grounded and counts["invalid_calls"]==0,
            "unsupported_definite":diagnosis in ("normal","stuck","overlap") and not grounded,
            "targeted_handoff":grounded and weak_locked,"citations_known":known,"paths":evidence_paths,
            "calls":counts["attempts"],"cost":counts["cost"],"successful_reads":counts["reads"],
            "invalid_calls":counts["invalid_calls"],"distractor_reads":counts["distractor_reads"]}
