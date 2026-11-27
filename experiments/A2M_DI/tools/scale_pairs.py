"""Exploratory cluster-resampling description of the fixed 12-base model-size comparison."""
from collections import defaultdict
import itertools
import json
from pathlib import Path
import numpy as np
from provider import atomic
from scale_control import OUT

def main():
    by=defaultdict(list);strata=defaultdict(set)
    for line in (OUT/"scores.jsonl").read_bytes().splitlines():
        r=json.loads(line)
        strata[r["family"],r["split"]].add(r["base"])
        if r["fork"] in ("R1","R2"):
            if r["dcr"] not in ("P","F"):raise ValueError("unmeasured paired outcome")
            by[r["comparison_model"],r["base"],r["fork"]].append(r["dcr"]=="P")
    if len(strata)!=6 or any(len(v)!=2 for v in strata.values()) or any(len(v)!=4 for v in by.values()):
        raise ValueError("supplementary paired sample changed")
    deltas={}
    for model in ("Qwen-3B-matched","Qwen-14B"):
        deltas[model]={b:np.mean(by[model,b,"R2"])-np.mean(by[model,b,"R1"]) for bases in strata.values() for b in bases}
    deltas["14B_minus_3B"]={b:deltas["Qwen-14B"][b]-deltas["Qwen-3B-matched"][b] for b in deltas["Qwen-14B"]}
    out={}
    for key,scores in deltas.items():
        contributions=[]
        for bases in strata.values():
            pair=[scores[b] for b in sorted(bases)]
            contributions.append([(x+y)/2 for x,y in itertools.product(pair,repeat=2)])
        dist=[sum(sample)/6 for sample in itertools.product(*contributions)]
        out[key]={"change":float(np.mean(list(scores.values()))),"conditional_interval_95":np.quantile(dist,[.025,.975],method="inverted_cdf").tolist(),
                  "number_of_bases":12,"per_base":scores}
    atomic(OUT/"exploratory_intervals.json",{"method":"Post hoc uncertainty description, all 4096 equally probable ordered within-stratum bootstrap resamples of two configurations in each of six strata. Intervals describe these preselected small clusters. They do not identify a model-size effect.","estimates":out})
    print([(k,r["change"],r["conditional_interval_95"]) for k,r in out.items()])
if __name__=="__main__":main()
