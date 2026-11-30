"""Independent arithmetic checks for the manuscript reviewer; does not run a policy or judge."""
from collections import Counter,defaultdict
import gzip
from hashlib import sha256
import json
from pathlib import Path
import numpy as np

ROOT=Path(__file__).resolve().parents[1]
HERE=Path(__file__).resolve().parent


def lines(file):
    return [json.loads(row) for row in file.read_bytes().splitlines()]


def run():
    endpoints=ROOT/"analysis/main_rescue/scores.jsonl"
    core=lines(ROOT/"analysis/main/scores.jsonl"); rescue=lines(endpoints)
    assert len(core)==5760 and len(rescue)==7680 and len({r["run"] for r in [*core,*rescue]})==13440
    core_counts=defaultdict(Counter); paired=defaultdict(dict)
    family_group={}
    for r in core:
        src=ROOT/"live"/r["split"]/"core"/r["policy"]/r["model"]/(r["run"]+".json.gz")
        raw=json.loads(gzip.decompress(src.read_bytes()))
        actual=raw["decision"]["choice"]
        assert actual==r["action"] and raw["job"]["run"]==r["run"]
        c=core_counts[f"{r['model']}/{r['policy']}"]
        c["sessions"]+=1
        c["permitted"]+=bool(raw["start"]["allowed_tests"])
        c["independent_requests"]+=sum(q in raw["start"]["allowed_tests"] for q,_ in raw["history"])
        c["handoffs"]+=actual=="handoff"
        c["resolvable"]+=r["resolvable"]
        c["qdec"]+=bool(r["qdec"])
        c["wrong_resume"]+=bool(r["wrong_resume"])
    for r in rescue:
        family_group[r["base"]]=(r["family"],r["split"])
        if r["variant"] in ("V2","V3"):
            pair=(r["base"],r["model"],r["policy"],r["repeat"],r["variant"])
            if r["fork"] in paired[pair]:
                raise ValueError("duplicate matched fork")
            paired[pair][r["fork"]]=r
    assert len(paired)==960 and len(family_group)==60
    totals=Counter()
    by_base=defaultdict(lambda:[[],[]])
    net_by_mechanism=defaultdict(list)
    directions=defaultdict(Counter)
    for (base,actor,arm,rep,var),forks in paired.items():
        assert len(forks)==4 and len({r["checkpoint_hash"] for r in forks.values()})==1
        for fork,r in forks.items():
            assert r["dcr"] in ("P","F")
            totals[fork]+=r["dcr"]=="P"
        for i,(first,last) in enumerate((("R1","R2"),("R2","R3"))):
            a,b=[int(forks[z]["dcr"]=="P") for z in (first,last)]
            by_base[base][i].append(b-a)
            directions[first+"/"+last][f"{a}/{b}"]+=1
            if i==0:
                net_by_mechanism[actor+"/"+family_group[base][0]].append(b-a)
    clusters=defaultdict(list)
    for b,seq in by_base.items():
        assert len(seq[0])==len(seq[1])==16
        clusters[family_group[b]].append([np.mean(v) for v in seq])
    assert len(clusters)==6 and all(len(v)==10 for v in clusters.values())
    # Independent Monte Carlo seed, 50,000 balanced-stratum resamples to check reported percentile endpoints.
    draws=np.zeros((50000,2));rng=np.random.default_rng(730251)
    for name, values in sorted(clusters.items()):
        data=np.array(values)
        draws+=data[rng.integers(0,10,size=(50000,10))].mean(axis=1)/6
    endpoints_ci=np.quantile(draws,[.0125,.9875],axis=0).T
    primary=json.loads((ROOT/"analysis/main_rescue/primary.json").read_bytes())
    assert [totals["R"+str(i)] for i in range(4)]==[v[0] for v in primary["by_fork_P_F_U"]]
    for i,key in enumerate(("probe","witness")):
        declared=primary["primary"][key]["verified_difference_ci_97_5"]
        assert max(abs(float(x)-y) for x,y in zip(endpoints_ci[i],declared))<.0032
    result={"score_file_sha256":sha256(endpoints.read_bytes()).hexdigest(),"unique_model_episodes":13440,
        "recounted_core_raw":dict(core_counts),"changed_checkpoints":960,"shared_hash_verified_in_all_4_forks":960,
        "by_arm_correct":dict(totals),"paired_transitions":dict(directions),
        "measurement_effect_by_actor_family":{k:{"n":len(v),"net_correct":sum(v),"difference":sum(v)/len(v)} for k,v in sorted(net_by_mechanism.items())},
        "independent_97_5_percentile_check":endpoints_ci.tolist(),"separate_seed":730251,"draws":50000,
        "scope":"independently recounts actual core tool histories, score rows and matched checkpoints. The physical reference scorer itself is external to this reviewer."}
    scale_file=ROOT/"analysis/scale_control/scores.jsonl"
    if scale_file.exists():
        scale=lines(scale_file)
        assert len(scale)==480 and len({r["run"] for r in scale})==480
        cells=defaultdict(Counter)
        for r in scale:
            c=cells[(r["comparison_model"],r["fork"] or "core")]
            c["n"]+=1
            c["correct"]+=r["dcr"]=="P"
            if not r["fork"]:
                src=ROOT/"live"/r["split"]/"core"/r["policy"]/r["model"]/(r["run"]+".json.gz")
                raw=json.loads(gzip.decompress(src.read_bytes()))
                assert raw["start"]["allowed_tests"] and raw["decision"]["choice"]==r["action"]
                c["test_requests"]+=sum(q in raw["start"]["allowed_tests"] for q,_ in raw["history"])
        assert len(cells)==10 and all(c["n"]==48 for c in cells.values())
        result["auxiliary_scale"]={"/".join(k):dict(c) for k,c in sorted(cells.items())}
    (HERE/"review_recompute.json").write_text(json.dumps(result,indent=2,ensure_ascii=False)+"\n",encoding="utf8")
    print("Independent recount",dict(totals),endpoints_ci.tolist())


if __name__=="__main__":
    run()
