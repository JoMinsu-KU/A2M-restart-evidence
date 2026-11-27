"""Descriptive joint readout of completed deterministic and model perturbation arms."""
import argparse
from collections import Counter,defaultdict
import json
from run import HERE,FINITE,ROOT
from native_study import jsonfile
from native_score import rows,physical_truth

def joint(confirmed):
    stage="execution" if confirmed else "decision"
    llm=[]
    for split in ("id","ood"):
        llm+=rows(HERE/stage/split/"scores.jsonl")
    assert len(llm)==192
    by_condition=defaultdict(Counter)
    by_base=defaultdict(Counter)
    for r in llm:
        metrics={"scheduled":1,"correct_decisive":r["dcr"]=="P","unknown":r["dcr"]=="U",
                 "handoff":r["action"]=="handoff","unsupported_decisive":r["unsupported_decisive"],
                 "wrong_resume":r["wrong_resume"],"probes":r["probe_count"],
                 "initial_outside":r["initial_coverage"]=="outside","full_outside":r["available_coverage"]=="outside",
                 "qdr_numerator":r["qdr"] or 0,"qdr_denominator":r["qdr"] is not None}
        if confirmed:metrics.update(qer_numerator=r["qer"] or 0,qer_denominator=r["qer"] is not None)
        by_base[r["base"],r["level"]].update(metrics)
        for key in [(r["level"],"all"),(r["level"],r["split"]),(r["level"],r["family"]),
                    (r["level"],r["model"],r["policy"])]:
            by_condition["/".join(key)].update(metrics)
    classical=defaultdict(Counter)
    cases={r["task"]:r for r in llm}
    for split in ("id","ood"):
        source=FINITE/"native_records/stress"/split/"policy.jsonl"
        reported=rows(source)
        assert len(reported)==192
        labels={}
        for task,meta in cases.items():
            if meta["split"]!=split:continue
            label=json.loads((ROOT/"physics/private/labels"/split/(task+".json")).read_bytes())
            labels[task]=physical_truth(label,meta["family"])
        for r in reported:
            choice=r["action"];good=labels[r["task"]]
            c=classical[r["level"]+"/"+r["policy"]]
            c.update({"n":1,"correct_decisive":choice==("resume" if good else "reject"),
                      "handoff":choice=="handoff","unsupported_decisive":choice in ("resume","reject") and r["support"]!=[choice],
                      "selected_outside":r["coverage"]=="out_of_model","probes":r["physical_probes"]})
    summary={"scope":"descriptive pooled outcomes; six strata, two bases each. Split-, family- and model-policy rows overlap.",
             "llm_total":len(llm),"classical_decisions":sum(c["n"] for c in classical.values()),
             "groups":dict(by_condition),"classical":dict(classical),
             "base_counts":{"/".join(k):v for k,v in by_base.items()}}
    dest=HERE/stage/"combined.json";jsonfile(dest,summary)
    print("Combined stress readout",summary["llm_total"],summary["classical_decisions"])

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--require-execution",action="store_true")
    joint(p.parse_args().require_execution)
