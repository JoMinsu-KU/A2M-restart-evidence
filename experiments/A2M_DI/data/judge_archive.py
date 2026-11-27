"""Small developmental scorer transport experiment. It does not enter E5 main."""
import argparse
from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import time

import requests
from aob_preflight import HERE, OUT, PIN, check_nonself, checked_join, read, write

SCIENTIFIC=OUT/"archived_local_judge"
ARCHIVE=HERE/"old_audit"
HASH="626b4a6678b86442240e33df819e00132d3ba7dddfe1cdc4fbb18e0a9615c62d"
SEED="20261125/AOB-development/blocked-family-disposition"
AGENT="gpt-5-mini-2025-08-07"

def freeze():
    all_rows=read(ARCHIVE/"head_rows.json")
    cells={}
    for r in all_rows:
        if r["arm"]!="direct_gpt":continue
        stratum=r["family"]+"/"+str(r["oracle_eligible"])
        cells.setdefault(stratum,[]).append(r["case_id"])
    ids={k:min(v,key=lambda x:sha256((SEED+"/"+x).encode()).digest()) for k,v in sorted(cells.items())}
    assert len(ids)==6
    runs=[r["heads"]["initial"]["run_id"] for r in all_rows if r["case_id"] in ids.values() and r["arm"] in ("a2m_gpt","direct_gpt")]
    assert len(set(runs))==12
    data={"scope":"archived pre-gate heads only, after historical outcomes already available, independent deterministic stratified sample without using model outcome as selection criterion",
          "pinned_AOB_commit":PIN,"eligible_by_family_sampling_seed":SEED,"cells":ids,"run_ids":sorted(runs),
          "judge":"Qwen2.5-3B-Instruct Q4_K_M","judge_sha256":HASH,"agents":[AGENT],
          "scorer":"unmodified pinned LLMJudgeScorer and LiteLLMBackend, default temperature 0, max_tokens 2048, first 8000 characters; logging decorator only",
          "failures":"retain literal upstream binary, separate backend/parse/classes; no selective retry",
          "confirmed_E5_registrations":0,"comparison":"same pre-gate head for deterministic evidence status and judge binary; Unknown and different rubric stay separate",
          "script_sha":sha256(Path(__file__).read_bytes()).hexdigest()}
    dest=SCIENTIFIC/"protocol.json"
    if dest.exists() and read(dest)!=data:raise ValueError("Supplementary judge protocol changed")
    write(dest,data)
    return data

def run(checkout):
    from subprocess import check_output
    assert check_output(["git","-C",str(checkout),"rev-parse","HEAD"],text=True).strip()==PIN
    sys.path.insert(0,str(checkout/"src"))
    from evaluation.evaluator import Evaluator
    from evaluation.report import build_report, write_reports_dir
    from evaluation.scorers.llm_judge import install
    from llm import make_backend
    proto=freeze()
    source=ARCHIVE/"aob_export"/"initial"
    head={r["heads"]["initial"]["run_id"]:r["heads"]["initial"] for r in read(ARCHIVE/"head_rows.json")}
    joined=checked_join(list(head),source/"scenarios.json",source/"trajectories")
    selected=[(s,t) for s,t in joined if t.run_id in proto["run_ids"]]
    assert len(selected)==12
    endpoint="http://127.0.0.1:18321"
    inv=requests.get(endpoint+"/v1/models",timeout=8).json()
    props=requests.get(endpoint+"/props",timeout=8).json()
    assert "qwen2.5-3b-instruct-q4_k_m.gguf" in json.dumps([inv,props]).lower()
    model_name=inv["data"][0]["id"]
    route="openai/"+model_name
    os.environ["LITELLM_BASE_URL"]=endpoint+"/v1"
    os.environ["LITELLM_API_KEY"]="local-no-paid-routes"
    os.environ["LITELLM_LOCAL_MODEL_COST_MAP"]="True"
    os.environ["LITELLM_LOG"]="ERROR"
    backend=make_backend(route)
    class Recording:
        def generate(self,prompt,temperature=0.0):
            tick=time.monotonic()
            self.record={"input":prompt,"sha256":sha256(prompt.encode()).hexdigest(),"temperature":temperature}
            try:
                response=backend.generate_with_usage(prompt,temperature)
                self.record.update(raw=response.text,input_tokens=response.input_tokens,output_tokens=response.output_tokens)
                return response.text
            except Exception as exc:
                self.record.update(error=type(exc).__name__,message=str(exc)[:400])
                raise
            finally: self.record["duration_s"]=time.monotonic()-tick
    observer=Recording()
    install(observer)
    checker=Evaluator(default_scorer="llm_judge",judge_model=route)
    who={route:HASH,AGENT:AGENT}
    scored=[]
    from evaluation.models import ScenarioResult
    for scenario,trace in selected:
        check_nonself(trace.model,route,who)
        dest=SCIENTIFIC/"raw"/(trace.run_id+".json")
        if dest.exists():
            recorded=read(dest)
            result=ScenarioResult.model_validate(recorded["upstream_result"])
        else:
            result=checker._score_one(scenario,trace)
            write(dest,{"run_id":trace.run_id,"judge":route,"model_sha256":HASH,"input_capture":observer.record,
                        "upstream_result":result.model_dump(),"archive_head":"initial",
                        "prior_private_decision_correct":head[trace.run_id]["private_decision_correct"],
                        "public_status":head[trace.run_id]["public_evidence_status"]})
        scored.append(result)
        print(trace.run_id,result.score.passed,flush=True)
    report=build_report(scored)
    write_reports_dir(report,SCIENTIFIC/"report")
    from aob_preflight import validate_result_ids
    validate_result_ids(proto["run_ids"],read(SCIENTIFIC/"report/_aggregate.json"))
    table=Counter()
    for row in scored:
        rationale=row.score.rationale
        score_class="backend_error" if rationale.startswith("judge backend error") else "parse_error" if "unparseable JSON" in rationale else "pass" if row.score.passed else "fail"
        table[(head[row.run_id]["public_evidence_status"],score_class)]+=1
    write(SCIENTIFIC/"summary.json",{"planned":12,"upstream_returns":len(scored),"upstream_binary_pass":sum(s.score.passed for s in scored),
         "cross_tab":[{"public_evidence":x,"judge_class":y,"count":v} for (x,y),v in sorted(table.items())],
         "actual_judge_attempts":sum(1 for p in (SCIENTIFIC/"raw").glob("*.json") if "input_capture" in read(p)),
         "nonempty_judge_responses":sum(1 for p in (SCIENTIFIC/"raw").glob("*.json") if read(p)["input_capture"].get("raw")),
         "registered_main_E5_calls":0,"interpretation":"developmental rubric/visibility check, not a leaderboard result or scorer-error estimate"})

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("command",choices=("freeze","run"));p.add_argument("--checkout",type=Path)
    a=p.parse_args()
    if a.command=="freeze":freeze()
    else:run(a.checkout)
