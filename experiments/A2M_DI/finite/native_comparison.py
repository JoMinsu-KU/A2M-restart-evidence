"""Clustered secondary comparisons on the frozen, balanced classical main block."""
import argparse
from collections import defaultdict
import json
import random
from statistics import fmean
from native_score import ROOT, STORE, rows
from native_study import jsonfile


def percentile(values,fraction):
    ordered=sorted(values)
    i=(len(ordered)-1)*fraction
    k=int(i)
    return ordered[k]+(ordered[min(k+1,len(ordered)-1)]-ordered[k])*(i-k)


def run():
    registry={r["task"]:r for r in rows(ROOT/"registry"/"tasks.jsonl") if r["split"] in {"id","ood"}}
    strata=defaultdict(set)
    methods=defaultdict(dict)
    resolvable={}
    for split in ("id","ood"):
        source=STORE/split
        if not (source/"audit.json").exists():raise ValueError("verified native main scores required")
        reference={r["task"]:r for r in rows(source/"reference.jsonl")}
        for r in rows(source/"policy.jsonl"):
            tid=r["task"]
            meta=registry[tid]
            strata[meta["family"],split].add(meta["base"])
            resolvable[tid]=reference[tid]["resolution"]=="identified"
            label=json.loads((ROOT/"physics"/"private"/"labels"/split/(tid+".json")).read_bytes())
            correct=r["action"]==("resume" if label["eligible"] else "reject")
            methods[r["policy"]][tid]={
                "qdec":int(correct and r["selected_support"]==r["action"]),
                "dcorrect":int(correct),"probes":r["probe_count"]}
    if len(strata)!=6 or any(len(bs)!=10 for bs in strata.values()):
        raise ValueError("missing balanced main strata")
    design={"resampling_unit":"base, within 3 families x 2 splits. Paired across policies.",
            "seed":20261125,"replicates":10000,"interval":"secondary descriptive 95% percentile",
            "comparisons":["B1-B0","B4-B0","B4-B1","B4-B2","B5-B1"],
            "metrics":{"qdec":"per-base mean among resolvable conditions","probes":"per-base mean across all tasks"},
            "scope":"classical policies, observed benchmarks, distinct from E3 LLM primary contrasts"}
    contrasts={}
    for comparison in design["comparisons"]:
        a,b=comparison.split("-")
        for field in ("qdec","probes"):
            base_values=defaultdict(list)
            for tid,info in registry.items():
                if field=="qdec" and not resolvable[tid]:continue
                base_values[info["base"]].append(methods[a][tid][field]-methods[b][tid][field])
            effect={k:fmean(v) for k,v in base_values.items()}
            rng=random.Random(20261125)
            distributions=[]
            groups=[sorted(values) for _,values in sorted(strata.items())]
            for _ in range(10000):
                selected=[b for group in groups for b in rng.choices(group,k=len(group))]
                distributions.append(fmean(effect[b] for b in selected))
            contrasts[f"{comparison}/{field}"]={"n_bases":len(effect),"point":fmean(effect.values()),
                   "percentile_95":[percentile(distributions,.025),percentile(distributions,.975)],
                   "basewise":effect}
    jsonfile(STORE/"secondary_clustered.json",{"design":design,"contrasts":contrasts})
    print("Classical main secondary contrasts",len(contrasts))


if __name__=="__main__":run()
