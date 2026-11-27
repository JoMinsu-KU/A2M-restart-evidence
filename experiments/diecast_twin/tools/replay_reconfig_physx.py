"""Replay all policies through native MCP using archived PhysX spring and body readbacks."""
import argparse
from collections import defaultdict
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from control.reconfig_aas import environment
from control.reconfig_benchmark import BINDINGS, WINDOW, case_specs
from control.reconfig_mcp import ReconfigTransport, digest
from process.reconfig_physics import MIN_FORCE_N
from tools.compare_reconfig import aggregate, run_one, save

FOLDER = ROOT/"evidence"/"reconfiguration"


@lru_cache(maxsize=64)
def read_capture(path):
    return json.loads(path.read_bytes())


def key(cause, source, load, spare, remedy):
    return (cause,source,load,spare,remedy)


def capture_index(folder):
    result = {}
    for path in sorted(folder.glob("*.json")):
        capture = read_capture(path)
        cfg = capture.get("config")
        if not cfg or "samples" not in capture or cfg.get("probe_target") or cfg.get("challenge_target") or cfg["hz"]!=240:
            continue
        physkey = key(cfg["cause"],cfg["source_scale"],cfg["load_scale"],cfg["spare_phase"],cfg["remedy"])
        if physkey in result:
            raise ValueError(f"Multiple acquisitions for {physkey}: {result[physkey].name}, {path.name}")
        result[physkey] = path
    return result


def trajectory_key(spec, remedy):
    return key(spec["cause"],spec["source_scale"],spec["load_scale"],spec["spare_phase"],remedy)


def measured_outcome(capture):
    proof = [r for r in capture["samples"] if WINDOW[0]<=r["t_s"]<=WINDOW[1]]
    if [r["t_s"] for r in proof]!=[5.+i/20 for i in range(21)]:
        raise ValueError("Invalid measured force proof support")
    if sum(r["contact_reports"] for r in proof)==0:
        raise ValueError("PhysX proof has no native contact event")
    passes = all(r["loadcell_n"] >= MIN_FORCE_N for r in proof)
    if passes != capture["physics"]["measured_pass"]:
        raise ValueError("Archived force proof disagrees with raw load-cell observation")
    return passes


def native_episode(spec, index):
    path = index[trajectory_key(spec,"none")]
    capture = read_capture(path)
    cfg = spec["config"]
    measured_outcome(capture)
    # Native body travel already occupies aux_spool/spare_spool. Replace the pressure-
    # derived piston force with the independent spring transducer observed on the rig.
    observed = [dict(row,grip_force_n=row["loadcell_n"]) for row in capture["samples"]]
    return {"id":spec["id"], "spec":dict(spec), "config":cfg, "cause":spec["cause"],
            "expected":"unresolved" if cfg=="unsigned" else spec["cause"],"env":environment(cfg),
            "rows":observed},path


def remedy_path(spec, remedy, on_active, index):
    if remedy=="verify_wiring":
        return None
    if not on_active and remedy!="none":
        remedy = {"service_valve":"service_spare","retime_load":"retime_spare"}[remedy]
    return index.get(trajectory_key(spec,remedy))


def run(folder, out):
    index = capture_index(folder)
    baseline = {(r["episode"],r["binding"],r["planner"]):r for r in
                json.loads((out.parent/"comparison.json").read_bytes())["rows"]}
    trials, sources = [],{}
    def remember(path):
        if path not in sources:
            sources[path] = sha256(path.read_bytes()).hexdigest()
        return path.name
    for spec in case_specs():
        ep, path = native_episode(spec,index)
        snapshot = FOLDER/"aas"/(spec["config"]+".json")
        if json.loads(snapshot.read_bytes())!=ep["env"]:
            raise ValueError("Mismatched AAS snapshot for PhysX replay")
        def resolver(proposed,on_active):
            cap = remedy_path(spec,proposed,on_active,index)
            return measured_outcome(read_capture(cap)) if cap else None
        with ReconfigTransport(snapshot,spec["config"],ep["rows"]) as transport:
            for binding in BINDINGS:
                for planner in ("information_gain","fixed_checklist","prescribed"):
                    before = len(transport.receipts)
                    trial = run_one(ep,binding,planner,transport,resolver)
                    prior = baseline[spec["id"],binding,planner]
                    target = "VA-17" if spec["config"]=="original" else "VA-41"
                    action_path = remedy_path(spec,trial["decision"]["remedy"],trial["decision"]["bound_asset"]==target,index)
                    trial.update(native_trace=remember(path), native_remedy_trace=remember(action_path) if action_path else None,
                                 jsonrpc=transport.receipts[before:],
                                 decision_matches_reduced=trial["decision"]==prior["decision"],
                                 grounding_matches_reduced=trial["score"]["grounded_correct"]==prior["score"]["grounded_correct"],
                                 physical_pass_matches_reduced_when_observed=(trial["score"]["physical_pass"]==prior["score"]["physical_pass"]
                                     if trial["score"]["physical_pass"] is not None else None))
                    trials.append(trial)
    by_arm = defaultdict(list)
    for trial in trials:
        by_arm[trial["binding"],trial["planner"]].append(trial)
    summary = aggregate(trials)
    for group in summary:
        arm = by_arm[group["binding"],group["planner"]]
        faults = [r for r in arm if r["score"]["expected"] in ("overlap","stuck")]
        group.update(signed_fault_outcomes_with_native_capture=sum(r["score"]["physical_pass"] is not None for r in faults),
                     signed_fault_handoffs=sum(r["decision"]["remedy"]=="verify_wiring" for r in faults),
                     missing_signed_fault_native_remedy=sum(r["decision"]["remedy"]!="verify_wiring"
                         and r["score"]["physical_pass"] is None for r in faults),
                     native_remedy_files_for_signed_faults=sorted({r["native_remedy_trace"] for r in faults if r["native_remedy_trace"]}),
                     decisions_matching_reduced=sum(r["decision_matches_reduced"] for r in arm),
                     grounded_scores_matching_reduced=sum(r["grounding_matches_reduced"] for r in arm))
    save(out,{"fixture":"Isaac Sim constrained body/contact rig, PhysX displacement-coupled lumped pneumatic system",
         "engine":json.loads((folder/"physics-audit.json").read_bytes())["isaac_version"],
         "native_inputs":"aux_spool/spare_spool = observed normalized stroke, grip_force_n = loadcell_n spring readback, flow/pressure = pneumatic states driven by observed spool",
         "support":"5-6 s inclusive, 21 physical measurements at 20 Hz. Only a captured matching cause, scales, phase and proposed target remedy contributes a physical-pass outcome.",
         "design":"Four public AAS manifests replayed against 3 causes x 2 physical settings; manifests sharing a trace are repeated scorings, not independent PhysX runs.",
         "baseline_native_files":sorted({r["native_trace"] for r in trials}),
         "artifact_sha256":{p.name:h for p,h in sources.items()},"summary":summary,"runs":trials})
    print(json.dumps(summary,indent=2))


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--physics",type=Path,default=FOLDER/"physics")
    parser.add_argument("--out",type=Path,default=FOLDER/"benchmark"/"physx-replay.json")
    opts = parser.parse_args()
    run(opts.physics,opts.out)
