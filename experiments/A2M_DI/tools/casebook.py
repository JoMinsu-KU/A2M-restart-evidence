"""Trace-level casebook and operational failure accounting from sealed response records."""
import argparse
from collections import Counter,defaultdict
import csv
import gzip
import hashlib
import json
from pathlib import Path
from arm_analysis import read_rows,csv_table
from model_run import ROOT,location,load
from provider import atomic
from run_experiments import plan

def handoff_label(decision,family):
    missing=(decision.get("missing") or "").strip().lower()
    names={"F1":"target_port_pulse","F2":"branch_pulse","F3":"workpiece_proof_load"}
    if not missing:return "empty"
    if names[family] in missing:return "registered_test_named"
    return "other_text"

def compact(records):
    return [{"source":q,"unit":o["unit"],"feature":o["feature"],"id":o["id"]} for q,o in records]
def inspect(stage):
    dest=ROOT/"analysis"/stage
    scores={r["run"]:r for r in read_rows(dest/"scores.jsonl")}
    jobs=plan(stage)
    selected={}
    grouped=defaultdict(Counter)
    provider_ids=set();duplicates=[]
    for j in jobs:
        path=location(j)
        if not path.is_file():continue
        row=scores[j["run"]];r=load(path);dec=r.get("decision") or {}
        for step in r["attempts"]:
            for a in step["attempts"]:
                if not a.get("provider",{}).get("choices"):continue
                response=a["provider"]; key=(r["weight_sha256"],response["id"])
                if key in provider_ids:duplicates.append(key)
                provider_ids.add(key)
        if j["fork"]:continue
        c=grouped[j["model"],j["policy"]]
        c["all"]+=1;c["permitted"]+=bool(r["start"]["allowed_tests"]);c["any_test"]+=bool(r["physical_probes"])
        c["any_lookup"]+=len(r["history"])>1;c["repeat_test"]+=r["physical_probes"]>1
        c["solved_sessions"]+=bool(row["qdec"]);c["unresolved_sessions"]+=bool(row["resolvable"] and not row["qdec"])
        c["probes_all"]+=r["physical_probes"];c["logical_all"]+=len(r["rpc"])
        if row["qdec"]:c["probes_qualified"]+=r["physical_probes"];c["logical_qualified"]+=len(r["rpc"])
        if dec.get("choice")=="handoff":
            c["handoff"]+=1;c["handoff_"+handoff_label(dec,j["family"])]+=1
        category=(j["model"],j["family"],"wrong_unqualified_resume" if row.get("wrong_resume") else
                  "right_action_uncertain_evidence" if row["dcr"]=="P" and row["resolvable"] and not row["qdec"] else
                  "qualified_and_identified" if row["qdec"] else "outside_registry_example")
        if category[-1]=="outside_registry_example":continue
        if category not in selected or selected[category]["order"]>j["order"]:
            selected[category]=dict(order=j["order"],task=j["task"],run=j["run"],variant=j["variant"],split=j["split"],
                root_relative=str(path.relative_to(ROOT)),file_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),decision=dec,
                visible=compact(r["history"]),physical_eligibility=row["eligible"],evidence=row.get("coverage"),qexec=row["qexec"])
    csv_table(dest/"observation_and_handoff.csv",[{"model":m,"policy":p,**v} for (m,p),v in sorted(grouped.items())])
    if grouped:atomic(dest/"example_episodes.json",{"selection":"smallest preregistered execution order within described group",
                "cases":{"|".join(k):v for k,v in selected.items()}})
    atomic(dest/"provider_id_audit.json",{"unique_model_and_id":len(provider_ids),"repeated_ids":len(duplicates),
          "sample_repeats":duplicates[:12],"note":"identifiers checked within model family and stage; vendor strings are diagnostic, not a signature"})
def paired(stage):
    dest=ROOT/"analysis"/stage
    rows=[]
    with (dest/"paired_changes.csv").open(encoding="utf8",newline="") as f:reader=list(csv.DictReader(f))
    info=defaultdict(Counter)
    for r in reader:
        group="changed" if r["variant"] in ("V2","V3") else "fixed"
        label=r["from_PFU"]+r["to_PFU"]
        info[group,r["model"],r["left"],r["right"],r["evidence_before"]][label]+=1
    for (rel,m,a,b,e),counts in sorted(info.items()):
        rows.append(dict(relation=rel,model=m,left=a,right=b,evidence_before=e,**counts))
    csv_table(dest/"transitions_by_prior_evidence.csv",rows)
    # Inspect one checkpoint per registered model, mechanism and transition direction.
    js=plan(stage)
    by={(j["base"],j["model"],j["policy"],str(j["repeat"]),j["variant"],j["fork"]):j for j in js}
    examples={}
    for r in reader:
        if r["variant"] not in ("V2","V3") or r["right"] not in ("R2","R3"):continue
        pair=(r["from_PFU"],r["to_PFU"])
        if pair not in (("P","F"),("F","P")):continue
        base=(r["base"],r["model"],r["policy"],r["repeat"],r["variant"])
        j=by[(*base,r["right"])];l=by[(*base,r["left"])]
        bucket=(r["model"],r["family"],r["right"],"".join(pair))
        if bucket in examples and examples[bucket]["order"]<=j["order"]:continue
        if not all(location(s).is_file() for s in (l,j)):continue
        a,b=[load(location(s)) for s in (l,j)]
        examples[bucket]=dict(order=j["order"],left=l["run"],right=j["run"],task=j["task"],family=j["family"],
           left_decision=a.get("decision"),right_decision=b.get("decision"),left_visible=compact(a["history"]),
           right_visible=compact(b["history"]),ancestor=b["checkpoint_hash"],change="".join(pair),
           packet_sha256=b["visibility_hash"],variant=j["variant"])
    atomic(dest/"paired_examples.json",{"selection":"minimum frozen order within changed-relation family, model, arm and correction/reversal group",
                                        "examples":{"|".join(k):v for k,v in examples.items()}})
if __name__=="__main__":
    cli=argparse.ArgumentParser();cli.add_argument("stages",nargs="+")
    for stage in cli.parse_args().stages:
        inspect(stage)
        if "rescue" in stage:paired(stage)
