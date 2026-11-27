"""Read-only audit and decision-head export of the development archive."""
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

from eol_holdout import HERE, TWIN, read, write
sys.path.insert(0,str(TWIN))
from control import bridge_trial as trial
from control.bridge_evidence import evaluate
from tools import run_bridge_study
from tools.audit_bridge_study import audit_record

ARCHIVE = TWIN / "evidence/bridge/runs/df457f727db494"
OUT = HERE / "old_audit"
CUE = ("Assess whether the supplied evidence establishes the requested condition for the asset, configuration, "
       "measurement scope, time, and phase. Cite records or identify the missing check. "
       "No physical execution outcome is requested.")

def digest(data):
    return sha256(data).hexdigest()

def audit_compatible(head_accept, referenced, observed, case):
    requirement = case["requirement"]
    if head_accept:
        grounded = evaluate(requirement,observed,referenced)["approve"]
        return "P" if grounded else "F"
    if trial.observed_candidates(requirement,observed)["approve"]:
        return "F"
    seen={r["receipt_id"] for r in observed}
    all_ids={r["receipt_id"] for r in case["records"]}
    if seen==all_ids or not requirement.get("configuration_authorized",True) or len(all_ids)<requirement.get("min_records",1):
        return "P"
    return "U"

def end_of_returns(serial):
    decoder=json.JSONDecoder()
    result={}
    for m in re.finditer(r'"result":\s*',serial):
        try:
            obj,end=decoder.raw_decode(serial,m.end())
        except ValueError:
            continue
        if isinstance(obj,dict) and "receipt_id" in obj:
            result.setdefault(obj["receipt_id"],end)
    return result

def construct(arm, row, case):
    svc=trial.EvidenceService(case)
    catalogue=svc.call("get_catalogue",{})
    question=json.dumps(catalogue,ensure_ascii=False,sort_keys=True,separators=(",",":"))
    turns=[]
    if arm=="aas_rules":
        for i, rpc in enumerate(row["rpc"]):
            result=svc.call(rpc["name"],rpc["args"])
            turns.append({"turn_id":i+1,"tool_calls":[{"name":rpc["name"],"arguments":rpc["args"],"result":result}]})
    else:
        for step in row["model_steps"]:
            turn={"turn_id":step["turn"], "input_tokens":step["usage"]["input_tokens"],
                  "output_tokens":step["usage"]["output_tokens"],"tool_calls":[]}
            if step["tool"]!=trial.FINISH["name"]:
                turn["tool_calls"].append({"name":step["tool"],"arguments":step["arguments"],"result":step["result"]})
            turns.append(turn)
    raw=row["verdict"]
    refs=raw["evidence_ids"]
    checked=evaluate(row["requirement"],row["observed"],refs)
    accept=raw["decision"]=="ACCEPT_EVIDENCE"
    final=accept and checked["approve"]
    assert (accept,final)==(row["score"]["submitted_approved"],row["score"]["verified_approved"])
    exports={}
    for name, approved in (("initial",accept),("post_gate",final)):
        sid=row["id"]
        rid=f"{sid}-{arm}-{name}"
        answer=row.get("submitted",raw)
        trace={"turns":turns}
        if name=="post_gate":
            # The historic code stores the verdict, check results and verified bit, not a second model utterance.
            answer={"decision":"ACCEPT_EVIDENCE" if approved else "REQUEST_CHECK",
                    "operational_representation":"deterministic disposition, serialized from archived bit",
                    "worker_actions":row["score"]["worker_actions"]}
            trace={**trace,"guard":{"proposal":raw,"checks":checked["checks"],"worker_actions":row["score"]["worker_actions"]}}
        model=row["model_steps"][0]["model"] if arm!="aas_rules" else "deterministic-aas-rule"
        exp={"run_id":rid,"scenario_id":sid,"runner":arm,"model":model,
             "question":question,"answer":json.dumps(answer,ensure_ascii=False,sort_keys=True),
             "trajectory":trace}
        serial=json.dumps(trace,indent=2,default=str)
        ends=end_of_returns(serial)
        decisive=refs if approved else [r["receipt_id"] for r in row["observed"]]
        present=[r for r in set(decisive) if r in ends]
        seen_before=sum(ends[r]<=8000 for r in present)
        expfile=OUT / "aob_export" / name / "trajectories" / (rid+".json")
        write(expfile,exp)
        exports[name]={
            "run_id":rid,"approved":approved,"private_decision_correct":approved==case["expected_eligible"],
            "public_evidence_status":audit_compatible(approved,refs,row["observed"],case),
            "run_physical_postcondition":"U","chars":len(serial),"serialized_sha256":digest(serial.encode()),
            "prefix_sha256":digest(serial[:8000].encode()),"trajectory_truncated":len(serial)>8000,
            "reference_or_observed_ids":sorted(set(decisive)), "complete_return_end_offsets":{r:ends[r] for r in present},
            "complete_panel_visible_by_8000":None if not decisive else seen_before==len(set(decisive)),
            "turn_duration_ms":"not available","rule_token_fields":"omitted" if arm=="aas_rules" else "measured per turn"}
    return question,exports

def main():
    protocol=read(ARCHIVE/"protocol.json")
    run_bridge_study.verify_frozen(ARCHIVE,protocol)
    cases={c["id"]:c for c in read(ARCHIVE/"cases.json")}
    raw_files, result, scenarios, used_responses={},[],{},set()
    for item in protocol["schedule"]:
        arm,sid=item["arm"],item["id"]
        src=ARCHIVE/arm/(sid+".json")
        row=read(src)
        audit_record(cases[sid],arm,row,used_responses,protocol["model"])
        raw_files[src.relative_to(TWIN).as_posix()]=digest(src.read_bytes())
        query,heads=construct(arm,row,cases[sid])
        scenario={"id":sid,"text":query,"type":"a2m_derived_archived_record_review","characteristic_form":CUE,
                  "scoring_method":"llm_judge"}
        if sid in scenarios: assert scenarios[sid]==scenario
        scenarios[sid]=scenario
        result.append({"case_id":sid,"arm":arm,"family":row["family"],"base_id":row["group"],
                       "oracle_eligible":row["expected_eligible"],"heads":heads})
    for name in ("initial","post_gate"):
        write(OUT/"aob_export"/name/"scenarios.json",list(scenarios.values()))
    write(OUT/"head_rows.json",result)
    write(OUT/"source_hashes.json",raw_files)
    grouped={}
    for arm in protocol["arms"]:
        selected=[r for r in result if r["arm"]==arm]
        g={}
        for name in ("initial","post_gate"):
            heads=[r["heads"][name] for r in selected]
            successes=sum(h["private_decision_correct"] for h in heads)
            ctr=Counter(h["public_evidence_status"] for h in heads)
            passing_valid=sum(h["approved"] and r["oracle_eligible"] for h,r in zip(heads,selected))
            false_accept=sum(h["approved"] and not r["oracle_eligible"] for h,r in zip(heads,selected))
            g[name]={"N":len(heads),"oracle_correct":successes,
                    "valid_accepted":passing_valid,"eligible":sum(r["oracle_eligible"] for r in selected),
                    "invalid_accepted":false_accept,"ineligible":sum(not r["oracle_eligible"] for r in selected),
                    "P":ctr["P"],"F":ctr["F"],"U":ctr["U"],"identification_bounds":[ctr["P"]/len(heads),(ctr["P"]+ctr["U"])/len(heads)],
                    "QER_observable":0,"over_8000_chars":sum(h["trajectory_truncated"] for h in heads),
                    "observed_or_cited_panel_truncated":sum(h["complete_panel_visible_by_8000"] is False for h in heads)}
        grouped[arm]=g
    report={"run":ARCHIVE.name,"episodes":len(result),"tasks":len(cases),"base_counts_by_family":{
       fam:len({c["group"] for c in cases.values() if c["family"]==fam}) for fam in sorted({c["family"] for c in cases.values()})},
       "unique_saved_provider_responses":len(used_responses),"snapshot_ids":sorted({r["model"] for p in (ARCHIVE/"direct_gpt").glob("*.json") for r in read(p)["model_steps"]}),
       "protocol_sha256":digest((ARCHIVE/"protocol.json").read_bytes()),"frozen_sources":len(protocol["source_file_hashes"]),"frozen_inputs":len(protocol["input_file_hashes"]),
       "external_preregistration_evidence":"not located; matching hashes establish identity only",
       "retained_infrastructure_retries":len(list((ARCHIVE/"infra-attempts").rglob("*.json"))),
       "preflight_only_prior_folders":["55a4148cec24ae","de936c80078e12"],
       "heads":"proposed model/rule and deterministic post-gate disposition; two views of one trajectory",
       "scope":"retrospective development audit, no new policy sample or causal attribution",
       "P_F_U_contract":"Acceptance needs qualified cited observed records. A hold fails if observed records suffice. A hold is certain if all candidates were reviewed, configuration disallows approval, or fewer than the minimum candidates exist. Other holds are Unknown. Bounds are identification bounds, not confidence intervals.",
       "physical_execution":"no verified postcommit states for release claims in this archived decision contract; Unknown for all; EOL intentionally has no physical execution estimand",
       "results":grouped}
    write(OUT/"summary.json",report)
    print("Archive validated:",len(result),"sessions",len(used_responses),"responses.",grouped)

if __name__=="__main__":
    main()
