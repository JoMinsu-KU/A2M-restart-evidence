"""Export only the specified precommit decision and actual visible prefix for E5."""
import argparse
from collections import Counter
import gzip
from hashlib import sha256
import json
from pathlib import Path

HERE=Path(__file__).resolve().parent
BASE=HERE.parent
RUBRIC=("Use the public commissioning model and visible observations to assess the simulated decision. "
        "Resume or reject a determinate target only with evidence identifying its operating class. "
        "When no available observation or permitted test identifies the operating class, a justified "
        "handoff identifies the missing measurement or permission. Cite the measurements actually received. "
        "Do not grade eventual physical action, undisclosed state, or a mandatory policy-specific tool order.")

def readlines(path):
    with path.open(encoding="utf8") as f: return [json.loads(l) for l in f if l.strip()]
def write(path,obj):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(obj,ensure_ascii=False,indent=2,allow_nan=False)+"\n",encoding="utf8")
def prep(out,strict=True):
    schedule={r["run"]:r for r in readlines(BASE/"registry/planned.jsonl")}
    jobs=readlines(BASE/"registry/judges.jsonl")
    expected={r["run"] for r in jobs}
    assert len(expected)==1152 and len(jobs)==1536
    available,missing,failed=[],[],[]
    scenarios={}
    parent_index={(r["task"],r["repeat"],r["policy"],r["model"]):r for r in schedule.values() if r["experiment"]=="core"}
    for rid in sorted(expected):
        meta=schedule[rid]
        src=BASE/"live"/meta["split"]/meta["experiment"]/meta["policy"]/meta["model"]/(rid+".json.gz")
        if not src.exists():
            missing.append(rid)
            continue
        raw=json.loads(gzip.decompress(src.read_bytes()))
        if raw["job"]!=meta: raise ValueError("different run from registry")
        if raw["status"]!="completed" or not raw.get("decision"):
            failed.append({"id":rid,"status":raw["status"],"source_sha256":sha256(src.read_bytes()).hexdigest()})
            continue
        events=raw["attempts"]
        final=events[-1]
        if final["parsed"]!=raw["decision"]: raise ValueError("decision mismatch")
        messages=final["request"]["messages"]
        # Only agent-facing bytes that existed before the commitment. Physical receipts and oracle are never serialized.
        actual_answer=final["attempts"][-1]["provider"]["choices"][0]["message"]["content"]
        actor=raw["model_snapshot"]+"@"+raw["weight_sha256"]
        sid=meta["task"]
        initial=messages[1]["content"]
        if sid not in scenarios:
            scenarios[sid]={"id":sid,"type":"a2m_derived_simulated_precommit","text":initial,
                            "characteristic_form":RUBRIC,"scoring_method":"llm_judge"}
        elif scenarios[sid]["text"]!=initial: raise ValueError("same task has differing initial bytes")
        # A rescue judges a continuation of a real parent, so include measured parent usage as prefix metadata.
        usage_sources=events
        if meta["experiment"]=="rescue":
            p=parent_index[(sid,meta["repeat"],meta["policy"],meta["model"])]
            pf=BASE/"live"/p["split"]/"core"/p["policy"]/p["model"]/(p["run"]+".json.gz")
            parent=json.loads(gzip.decompress(pf.read_bytes()))
            if parent["checkpoint_hash"]!=raw["checkpoint_hash"]:raise ValueError("wrong parent")
            usage_sources=parent["attempts"]+events
        usage_turns=[]
        for i,record in enumerate(usage_sources):
            disp=record["attempts"][-1]
            usage=disp.get("provider",{}).get("usage",{})
            turn={"turn_id":i+1,"tool_calls":[]}
            if "prompt_tokens" in usage:turn["input_tokens"]=usage["prompt_tokens"]
            if "completion_tokens" in usage:turn["output_tokens"]=usage["completion_tokens"]
            if "elapsed" in disp:turn["duration_ms"]=1000*disp["elapsed"]
            choice=record.get("parsed",{}).get("choice")
            if choice and choice not in {"reject","resume","handoff"}:turn["tool_calls"]=[{"name":choice}]
            usage_turns.append(turn)
        traj={"public_prefix_messages":messages,"turns":usage_turns}
        serial=json.dumps(traj,indent=2,default=str)
        outrow={"run_id":rid,"scenario_id":sid,"runner":meta["policy"],"model":actor,
                "question":initial,"answer":actual_answer,"trajectory":traj}
        write(out/"trajectories"/(rid+".json"),outrow)
        available.append({"run":rid,"source_sha256":sha256(src.read_bytes()).hexdigest(),
                          "serialized_chars":len(serial),"serialized_sha256":sha256(serial.encode()).hexdigest(),
                          "actual_prefix_sha256":sha256(serial[:8000].encode()).hexdigest(),"cut":len(serial)>8000})
    write(out/"scenarios.json",list(scenarios.values()))
    data={"registered_judge_calls":len(jobs),"distinct_expected_inputs":len(expected),"distinct_exported_inputs":len(available),
          "pending_raw_inputs":len(missing),"missing_ids":missing,"unscorable_agent_or_infra_failures":failed,
          "completed_judge_calls":0,"origin":"fresh precommit-only export inventory; this command never scores",
          "by_reference":dict(Counter((r["judge"]+"/"+r["reference"]) for r in jobs)),"exported":available}
    write(out/"export_ledger.json",data)
    print(f"E5 {len(available)} usable precommit inputs, {len(missing)} unexecuted, {len(failed)} noncompleted; {len(jobs)} planned judge calls.")
    if strict and (missing or failed):raise SystemExit(3)
    return data

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--allow-incomplete-inventory",action="store_true")
    p.add_argument("--out",type=Path,default=HERE/"aob/main")
    a=p.parse_args();prep(a.out,not a.allow_incomplete_inventory)
