"""Offline release audit for the sensor-change experiment. This command never calls GPT."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.audit_adapt_agents import audit
from tools.compare_meters import save_json
from tools.verify_reconfig_study import check as old_wiring_check

OUT=ROOT/"evidence/adaptive"


def read(path):
    return json.loads(path.read_bytes())


def filehash(path):
    return sha256(path.read_bytes()).hexdigest()


def check():
    old=old_wiring_check()
    plant=read(OUT/"plant/manifest.json")
    video=read(OUT/"plant/visual/manifest.json")
    if filehash(OUT/"plant/visual/instrument-change.mp4")!=video["sha256"]:
        raise ValueError("Recorded movie changed")
    bench=read(OUT/"benchmark/summary.json")
    method_counts={}
    for documented in (False,True):
        name="documented" if documented else "initial"
        audit(documented)
        summary=read(OUT/"agents"/("summary-documented.json" if documented else "summary.json"))
        source=OUT/"agents"/summary["run"]
        protocol=read(source/"protocol.json")
        for file,expected in protocol["source_sha256"].items():
            if filehash(source/"frozen-source"/file)!=expected:
                raise ValueError("Frozen planner implementation changed")
        for file,expected in protocol["native_sha256"].items():
            if filehash(OUT/file)!=expected:
                raise ValueError("Native plant input changed")
        rows=read(source/"scores.json")
        groups={(r["id"],r["rep"],r["arm"]):r for r in rows}
        if len(groups)!=len(rows):
            raise ValueError("Duplicated planner trial")
        paired=Counter()
        for (uid,rep,arm),row in groups.items():
            if arm=="a2m_gpt":
                other=groups[uid,rep,"direct_gpt"]
                paired[f"direct={int(other['grounded_correct'])},a2m={int(row['grounded_correct'])}"]+=1
        handoffs={}
        for arm in ("direct_gpt","a2m_gpt"):
            cases=[r for r in rows if r["arm"]==arm]
            resolvable=[r for r in cases if r["score"]["expected"]!="unresolved"]
            required=[r for r in cases if r["score"]["expected"]=="unresolved"]
            handoffs[arm]={
                "resolvable":len(resolvable),
                "unresolved_decisions_on_resolvable":sum(r["decision"]["cause"]=="unresolved" for r in resolvable),
                "required":len(required),
                "grounded_targeted_on_required":sum(r["score"]["targeted_handoff"] for r in required),
            }
        method_counts[name]={"paired":paired,"summary":summary["results"],"scored":len(rows),
                             "handoffs":handoffs,
                             "api_responses":sum(v["api_calls"] for v in summary["results"].values())}
    out={"original_wiring_receipts":old["verified_native_flow_receipts"],"native_physx_acquisitions":plant["native_runs"],
         "aas_environments":len(read(OUT/"aas/validation.json")["profiles"]),
         "full_physical_graph_episodes":len(read(OUT/"benchmark/trials.json")),
         "deterministic":{k:{t:v[t] for t in ("n","grounded_correct","calls","cost")} for k,v in bench.items()},
         "model_experiments":method_counts,"movie_sha256":video["sha256"]}
    save_json(OUT/"release-audit.json",out)
    print("Verified:",out["native_physx_acquisitions"],"PhysX acquisitions,",
          sum(v["scored"] for v in method_counts.values()),"live adaptive-planning sessions.")


if __name__=="__main__":
    check()
