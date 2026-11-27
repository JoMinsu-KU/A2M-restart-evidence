"""Second reader: rebuild headline fixture tests from compressed rows, independently of the exporter."""
import argparse
from collections import Counter
import gzip
import hashlib
import json
from pathlib import Path
from statistics import mean

ROOT=Path(__file__).resolve().parent


def read(path):
    raw=path.read_bytes()
    return json.loads(gzip.decompress(raw) if path.suffix==".gz" else raw)


def at(rec,name,begin,end):
    field=rec["field"].index(name)
    return [r[field] for r in rec["rows"] if begin<r[0]<=end]


def run(split,prefix):
    rows=[json.loads(x) for x in (ROOT.parent/"registry/tasks.jsonl").read_text().splitlines()]
    families={}
    for mechanism in ("F1","F2","F3"):
        tasks=[t for t in rows if t["split"]==split and t["family"]==mechanism]
        out=Path(split) if not prefix else Path("prefix"+str(prefix))/split
        audit=read(ROOT/"audits"/f"{split}_{mechanism}_240_prefix{prefix}.json")
        audit_by_id={x["task"]:x["results"] for x in audit["traces"]}
        by_base={}
        minimum_margin=float("inf")
        max_restore=0.
        max_future=0.
        max_pref_error=0.
        max_drift=0.
        fork_count=0
        observed_actions=Counter()
        for t in tasks:
            v=int(t["variant"][1:])
            published=read(ROOT/"observations"/out/(t["task"]+".json"))
            gold=read(ROOT/"private/labels"/out/(t["task"]+".json"))
            cf_file=ROOT/gold["raw_relative"]
            if hashlib.sha256(cf_file.read_bytes()).hexdigest()!=gold["physical_source_sha256"]: raise ValueError("Detached trial changed")
            cf=read(cf_file)
            field="coupon_mm" if mechanism=="F3" else "target_lpm"
            samples=at(cf,field,525,575)
            value=max(samples) if mechanism=="F3" else min(samples)
            expected=value<=2. if mechanism=="F3" else value>=({"F1":1.5,"F2":1.1}[mechanism])
            if len(samples)!=50 or expected!=gold["eligible"] or abs(value-gold["operating_measurement"])>1e-10:
                raise ValueError("Separate operational score mismatch")
            minimum_margin=min(minimum_margin,abs(value-gold["threshold"]))
            observed_actions[expected]+=1
            by_base.setdefault(t["base"],{})[v]=published
            for fork,proof in audit_by_id[t["task"]].items():
                file=cf_file.with_name(fork+".json.gz")
                raw=read(file)
                if hashlib.sha256(file.read_bytes()).hexdigest()!=proof["raw_sha256"]:raise ValueError("Fork raw changed")
                if raw.get("canonical_origin_s",0)!=2*prefix:raise ValueError("Acquisition clock mismatch")
                if prefix:
                    a=raw["global_prefix_rows"]
                    b=cf["global_prefix_rows"]
                    if len(a)!=150+200*prefix or any(x[:2]!=y[:2] for x,y in zip(a,b)):raise ValueError("checkpoint timeline")
                    idx=raw["field"].index(field)
                    prefix_diff=max(abs(x[idx]-y[idx]) for x,y in zip(a,b))
                    max_pref_error=max(max_pref_error,prefix_diff)
                    if prefix_diff>(.03 if mechanism=="F3" else .003):raise ValueError("actual checkpoint mismatch")
                r=at(raw,field,335,350)
                restore=max(abs(x-y) for x,y in zip(r,at(cf,field,335,350)))
                future=max(abs(x-y) for x,y in zip(at(raw,field,350,400),at(cf,field,350,400)))
                settling=at(raw,field,100,150)
                max_drift=max(max_drift,max(settling)-min(settling))
                if max(restore,future)>(.03 if mechanism=="F3" else .003): raise ValueError("Counterfactual discrepancy")
                max_restore=max(max_restore,restore)
                max_future=max(max_future,future)
                fork_count+=1
        for cases in by_base.values():
            if set(cases)!=set(range(8)):raise ValueError("Incomplete controlled block")
            for v,w in ((2,3),(4,5)):
                if any(cases[v][k]!=cases[w][k] for k in ("family","passive","fresh_core","fork_fresh","commissioning","permissions")):
                    raise ValueError("Reported passive difference")
            if cases[4]["probe"] is not None or cases[5]["probe"] is not None:raise ValueError("Prohibited observation exposed")
        families[mechanism]={"bases":len(by_base),"tasks":len(tasks),"unique_physical_fork_checks_by_task":fork_count,
             "operating_eligible":observed_actions[True],"operating_ineligible":observed_actions[False],
             "min_operating_margin":minimum_margin,"worst_return_delta":max_restore,
             "worst_common_future_delta":max_future,"worst_private_prefix_delta":max_pref_error,
             "max_initial_halfsecond_drift":max_drift}
    return families


def sensitivity():
    results={}
    for f in ("F1","F2","F3"):
        arrays={hz:read(ROOT/"audits"/f"dev_{f}_{hz}_prefix0.json")["traces"] for hz in (120,240,480)}
        outer={}
        for hz in (120,480):
            diffs=[]
            measurement_diffs=[]
            for a,b in zip(arrays[hz],arrays[240]):
                if (a["task"],a["eligible"])!=(b["task"],b["eligible"]):raise ValueError("Integration step changes eligibility")
                if a["native_feature"] is not None:diffs.append(abs(a["native_feature"]-b["native_feature"]))
                measurement_diffs.append(abs(a["results"]["R0"]["operating_measurement"]-b["results"]["R0"]["operating_measurement"]))
            outer[str(hz)]={"n":len(measurement_diffs),"operating_difference_max":max(measurement_diffs),
                            "probe_feature_difference_max":max(diffs),"eligibility_disagreements":0}
        results[f]=outer
    return results


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--split",required=True)
    cli.add_argument("--prefix",type=int,default=0)
    args=cli.parse_args()
    result={"family":run(args.split,args.prefix),"prefix":args.prefix,"split":args.split}
    if args.split=="dev" and args.prefix==0:result["step_sensitivity"]=sensitivity()
    file=ROOT/"audits"/f"independent_{args.split}_{args.prefix}.json"
    file.write_text(json.dumps(result,indent=2,allow_nan=False),encoding="utf8")
    print(json.dumps(result,ensure_ascii=False))
