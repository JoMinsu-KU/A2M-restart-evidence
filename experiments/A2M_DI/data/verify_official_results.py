"""Rebuild published scorer returns without a network call and verify every report and scheduled key."""
import argparse
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path
import subprocess
import sys

import main_judges as m
from aob_preflight import validate_result_ids


def verify(checkout,partial):
    assert subprocess.check_output(["git","-C",str(checkout),"rev-parse","HEAD"],text=True).strip()==m.PIN
    sys.path.insert(0,str(checkout/"src"))
    from evaluation.evaluator import Evaluator
    from evaluation.models import PersistedTrajectory
    from evaluation.loader import load_scenarios
    from evaluation.report import build_report,write_reports_dir
    from evaluation.scorers.llm_judge import install
    records=list(m.schedule())
    ledger=m.read(m.TOP/"export_ledger.json")
    exported={r["run"]:r for r in ledger["exported"]}
    scenes={s.id:s for s in load_scenarios(m.TOP/"scenarios.json")}
    blocked={r["id"] for r in ledger["unscorable_agent_or_infra_failures"]}
    source_missing=set(ledger["missing_ids"])
    verified=0
    states=Counter()
    reports=defaultdict(list)
    manifests=[]
    class SavedOutput:
        def generate(self,prompt,temperature=0.0):
            if prompt!=self.record["prompt"] or temperature!=self.record["temperature"]:
                raise ValueError("independent reconstructed rubric prompt differs from captured request")
            self.calls+=1
            if "provider_error" in self.record:
                raise RuntimeError(self.record["provider_error"])
            return self.record["response"]
    replay=SavedOutput()
    install(replay)
    for j in records:
        rid=j["run"];path=m.case_location(j)
        eligible=rid in exported
        if not eligible or not path.exists():
            status="awaiting_main_snapshot" if path.exists() else "actor_unexecuted" if rid in source_missing else "actor_unscorable" if rid in blocked else "awaiting_judge"
            states[status]+=1
            continue
        source=m.read(path)
        txpath=m.TOP/"trajectories"/(rid+".json")
        trace=PersistedTrajectory.from_raw(m.read(txpath)); assert trace.run_id==rid
        assert source["job"]==j and source["source_sha256"]==m.digest(m.raw_location(j))==exported[rid]["source_sha256"]
        replay.record=source["prompt_capture"];replay.calls=0
        route="openai/"+j["judge_family"]+"-di"
        evaluator=Evaluator(default_scorer="llm_judge",judge_model=route)
        result=evaluator._score_one(scenes[j["task"]],trace)
        if replay.calls!=1 or source["upstream_result"]!=result.model_dump():
            raise ValueError("original upstream result or prompt not reproduced")
        group="/".join((j["judge"],j["judge_family"],j["model"],j["fork"] or "core",j["reference"]))
        reports[group].append(result)
        states["verified"]+=1;verified+=1
        manifests.append({"run":rid,"role":j["judge"],"canonical_judge":source["judge_canonical_sha256"],
                          "assessment_sha256":m.digest(path),"source_sha256":source["source_sha256"],
                          "export_sha256":m.digest(txpath),"judge_prompt_sha256":sha256(replay.record["prompt"].encode()).hexdigest()})
    if not partial and any(v for k,v in states.items() if k not in ("verified","actor_unscorable")):
        raise ValueError("final native report requires settled input and judgement inventories")
    dest=m.TOP/("replay_interim.json" if partial else "final_verification.json")
    if not partial:
        truth={(r["run"],r["judge"]):r for r in m.read(m.TOP/"comparisons.json")}
        if len(truth)!=verified:
            raise ValueError("stable reference/judge joins required for final report")
        if any(r["comparison"] in ("waiting_reference","invalid_or_unknown_reference") for r in truth.values()):
            raise ValueError("missing same-head reference for an issued judgement")
        for group,results in reports.items():
            out=m.TOP/"official_reports"/group
            write_reports_dir(build_report(results),out)
            validate_result_ids([r.run_id for r in results],m.read(out/"_aggregate.json"))
        m.save(m.TOP/"native_report_hashes.json",manifests)
    m.save(dest,{"pinned_upstream":m.PIN,"registered_assignments":1536,"states":dict(states),"returned_and_verified":verified,
                 "native_result_groups":{k:len(v) for k,v in reports.items()},"additional_provider_calls":0,
                 "verification":"independently reconstruct actual upstream prompt/metrics/score from public export and replay each original, unedited judge response",
                 "official_group_reports_written":not partial})
    print("Independent pinned-scorer replay:",dict(states))


if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("checkout",type=Path);p.add_argument("--partial",action="store_true")
    a=p.parse_args();verify(a.checkout,a.partial)
