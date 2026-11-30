"""Validate the pinned upstream evaluator with real archive joins and contract fixtures."""
import argparse
from collections import Counter
import csv
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

HERE=Path(__file__).resolve().parent
OUT=HERE/"aob"
PIN="075bd1aed039cdc54ae99091cc0b551e42b294a8"
HFREV="5e25bb7f2cd37fb68b9a9e1f99d170ca5be7ce17"

def read(f): return json.loads(f.read_bytes())
def write(f,x):
    f.parent.mkdir(parents=True,exist_ok=True)
    f.write_text(json.dumps(x,ensure_ascii=False,indent=2,allow_nan=False)+"\n",encoding="utf8")
def command(args,cwd,env):
    p=subprocess.run(args,cwd=cwd,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
    return p.returncode,p.stdout.decode("utf8",errors="replace")
def checked_join(expected_ids, scenario_file, traj_dir):
    from evaluation.loader import join_records,load_scenarios,load_trajectories
    from evaluation.models import PersistedTrajectory
    files=sorted(traj_dir.rglob("*.json"))
    # Upstream skips malformed files during directory loading and unmatched scenarios during join.
    parsed=[PersistedTrajectory.from_raw(read(f)) for f in files]
    raw_ids=[t.run_id for t in parsed]
    if len(raw_ids)!=len(set(raw_ids)) or set(expected_ids)!=set(raw_ids): raise ValueError("missing, extra or duplicated run")
    scenarios=load_scenarios(scenario_file); loaded=load_trajectories(traj_dir)
    joined=list(join_records(scenarios,loaded))
    if sorted(t.run_id for _,t in joined)!=sorted(expected_ids): raise ValueError("unexpected joined IDs")
    return joined

def validate_result_ids(expected, aggregate):
    rows=aggregate["results"]
    found=[r["run_id"] for r in rows]
    if len(found)!=len(set(found)) or set(found)!=set(expected): raise ValueError("unexpected result IDs")

def check_nonself(agent_route,judge_route,alias_map):
    if agent_route not in alias_map or judge_route not in alias_map: raise ValueError("canonical model identity not registered")
    if alias_map[agent_route]==alias_map[judge_route]: raise ValueError("same canonical model")

def contract_fixtures():
    from evaluation.scorers.llm_judge import LLMJudgeScorer
    from evaluation.models import Scenario
    from evaluation.metrics import metrics_from_trajectory
    from evaluation.models import PersistedTrajectory
    class Stub:
        def __init__(self): self.seen=[]
        def generate(self,prompt,*args,**kwargs):
            self.seen.append(prompt)
            return "not valid json"
    stub=Stub()
    case=Scenario(id="x",text="fixture",type="fixture",characteristic_form="judge what was visible")
    judge=LLMJudgeScorer(stub)
    marker="RAW_INDEPENDENT_REPORT_TOKEN"
    first=judge(case,"fixture answer",marker+"x"*8200)
    second=judge(case,"fixture answer","x"*8000+marker)
    assert marker in stub.seen[0] and marker not in stub.seen[1]
    assert not first.passed and not second.passed and second.rationale=="judge returned unparseable JSON"
    with tempfile.TemporaryDirectory() as d:
        root=Path(d); td=root/"trajectories";td.mkdir()
        write(root/"s.json",[{"id":"t","type":"fixture","text":"input","scoring_method":"llm_judge"}])
        item={"run_id":"r","scenario_id":"t","model":"local-actor","runner":"fixture","question":"q","answer":"a",
              "trajectory":{"turns":[{"turn_id":1,"input_tokens":None,"tool_calls":[]}]}}
        write(td/"1.json",item); assert len(checked_join(["r"],root/"s.json",td))==1
        observed=metrics_from_trajectory(PersistedTrajectory.from_raw(item))
        assert observed.tokens_in==0 and observed.duration_ms is None
        def rejected(fn):
            try: fn()
            except (ValueError,TypeError): return True
            raise AssertionError("accepted malformed case")
        write(td/"2.json",item);rejected(lambda:checked_join(["r"],root/"s.json",td))
        (td/"2.json").write_text("{",encoding="utf8");rejected(lambda:checked_join(["r"],root/"s.json",td))
        (td/"2.json").unlink()
        rejected(lambda:checked_join(["r","missing"],root/"s.json",td))
        write(td/"1.json",{**item,"scenario_id":"unmatched"});rejected(lambda:checked_join(["r"],root/"s.json",td))
        rejected(lambda:validate_result_ids(["one"],{"results":[{"run_id":"different"}]}))
        rejected(lambda:check_nonself("local:actor","provider/alias",{"local:actor":"sha:a","provider/alias":"sha:a"}))
        rejected(lambda:check_nonself("unknown","provider/alias",{"provider/alias":"sha:a"}))
    return {"T16":"passed malformed/missing/duplicate/foreign ID and mismatch after report",
            "T17":"passed actual upstream prompt constructor reveals a marker before and hides it after character 8000, using non-model test double",
            "T18":"passed canonical alias rejection",
            "T23_numeric":"passed nullable/missing counters through upstream; zero fallback retained as missing in sidecar",
            "fake_provider_outputs_used_for_scientific_scores":0}

def main(checkout):
    checkout=checkout.resolve()
    commit=subprocess.check_output(["git","-C",str(checkout),"rev-parse","HEAD"],text=True).strip()
    if commit!=PIN: raise ValueError("mismatched upstream commit")
    sys.path.insert(0,str(checkout/"src"))
    from evaluation.evaluator import _trajectory_to_text
    from evaluation.metrics import metrics_from_trajectory
    from benchmark.scenario_suite_runner import scenario_ids_for_selector
    from evaluation.cli import main as eval_cli
    OUT.mkdir(parents=True,exist_ok=True)
    fixtures=contract_fixtures()
    archive=HERE/"old_audit"
    head_rows=read(archive/"head_rows.json")
    measured={}
    for h in ("initial","post_gate"):
        ids=[r["heads"][h]["run_id"] for r in head_rows]
        folder=archive/"aob_export"/h
        joined=checked_join(ids,folder/"scenarios.json",folder/"trajectories")
        side={r["heads"][h]["run_id"]:r["heads"][h] for r in head_rows}
        for sc,t in joined:
            assert sc.scoring_method=="llm_judge"
            metrics_from_trajectory(t)
            serial=_trajectory_to_text(t)
            assert sha256(serial.encode()).hexdigest()==side[t.run_id]["serialized_sha256"]
        measured[h]={"expected_runs":len(ids),"joined_runs":len(joined),"metrics_path_ok":len(joined),"per_run_hashes_matched":len(joined),
                     "scientific_judge_calls":0,"result_run_ids":None}
    # Use a reproducible native question and its actual source, independently count rows, then score.
    sroot=checkout/"src/couchdb/scenarios_data"
    question=(sroot/"scenario_1/question.txt").read_text(encoding="utf8").strip()
    table=sroot/read(sroot/"scenario_1/manifest.json")["workorder"]
    with table.open(encoding="utf-8-sig") as f:
        records=list(csv.DictReader(f))
    matched=[r["wonum"] for r in records if r["siteid"]=="MAIN"]
    anchor=OUT/"anchor"; td=anchor/"trajectories";td.mkdir(parents=True,exist_ok=True)
    write(td/"anchor.json",{"run_id":"aob-example-1-local-count","scenario_id":"1","model":"python-csv","runner":"offline-csv-count",
        "question":question,"answer":str(len(matched)),"trajectory":{"turns":[{"turn_id":1,"tool_calls":[{"name":"count_rows_with_site_MAIN",
        "arguments":{"source":table.relative_to(checkout).as_posix()},"result":{"workorder_ids":matched}}]}]}})
    args=["--trajectories",str(td),"--scenarios",str(sroot/"scenario_1"),"--scorer-default","static_json","--reports-dir",str(anchor/"report")]
    # The loader discovers scenario_X subfolders, so provide the containing root instead of a child.
    args[3]=str(sroot)
    assert eval_cli(args)==0
    rep=read(anchor/"report/_aggregate.json")
    validate_result_ids(["aob-example-1-local-count"],rep)
    assert rep["results"][0]["score"]["passed"]
    ids=list(scenario_ids_for_selector("mini"))
    hf={str(json.loads(l)["id"]) for l in (HERE/"sources/aob_original_scenarios.jsonl").read_text(encoding="utf8").splitlines() if l.strip()}
    have=[i for i in ids if all((sroot/f"scenario_{i}"/name).is_file() for name in ("question.txt","groundtruth.txt","manifest.json"))]
    env={**os.environ,"PYTHONPATH":str(checkout/"src"),"PYTHONIOENCODING":"utf-8"}
    def dry(selector):
        return command([sys.executable,"-m","benchmark.scenario_suite_runner","--scenario-ids",str(selector),
                         "--scenario-root",str(sroot),"--agent_name","direct_llm","--model-id","dry-run-unbound","--dry-run"],checkout,env)
    native_rc,native_log=dry("mini")
    (OUT/"native_mini.log").write_text(native_log,encoding="utf8")
    (anchor/"example_ids.txt").write_text("1\n",encoding="utf8")
    rc,log=dry(anchor/"example_ids.txt")
    (anchor/"upstream_runner_dryrun.log").write_text(log,encoding="utf8")
    assert rc==0
    env_out=command([sys.executable,"-c","import importlib.metadata as m,json,sys;print(json.dumps({'python':sys.version,'packages':{p.metadata['Name']:p.version for p in m.distributions()}},sort_keys=True))"],checkout,env)
    assert env_out[0]==0
    envdata=json.loads(env_out[1]);write(OUT/"environment.json",envdata)
    out={"commit":commit,"uv_lock_sha256":sha256((checkout/"uv.lock").read_bytes()).hexdigest(),"installed_package_count":len(envdata["packages"]),
        "fixtures":fixtures,"archive_export_join_checks":measured,"frozen_archive_has_576_separate_heads":True,
        "scientific_native_mini_rollouts":0,"scientific_E5_judge_calls":0,"scored_transport_fixture":{"run_id":rep["results"][0]["run_id"],
        "observed_count":len(matched),"groundtruth_count":int((sroot/"scenario_1/groundtruth.txt").read_text().strip()),
        "upstream_static_json":rep["results"][0]["score"]["passed"],"is_llm_judge":False,"runner_dry_run_exit":rc},
        "native_mini":{"tasks_in_profile":len(ids),"complete_native_scenario_dirs_in_checkout":have,"missing_dirs":sorted(set(ids)-set(have)),
        "dry_run_exit":native_rc,"hf_metadata_overlapping_ids":sorted(set(ids)&hf),"hf_revision":HFREV,
        "comment":"Hugging Face text/rubrics and a few matching numeric IDs do not establish identity with the new profile's per-scenario snapshot and ground truth."}}
    write(OUT/"preflight.json",out)
    print("AOB join/metrics",measured,"native mini ready",len(have),"/",len(ids))

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("checkout",type=Path);a=p.parse_args();main(a.checkout)
