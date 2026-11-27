"""Independent native record audit using raw timeseries, not policy code or gold flags."""
import argparse
from collections import Counter, defaultdict
import gzip
from hashlib import sha256
import json
from pathlib import Path
from statistics import fmean

ROOT=Path(__file__).resolve().parent.parent
STORE=ROOT/"finite"/"native_records"


def rows(path):
    return [json.loads(r) for r in path.read_bytes().splitlines()]


def canonical(o):
    return json.dumps(o,sort_keys=True,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode()


def matches(value,unit,interval,expected_unit):
    return unit==expected_unit and interval[0]<=value<=interval[1]


def independently_supported(observation, history, family_spec):
    b=family_spec
    actions=set()
    valid=observation["commissioning"]["valid_for_target"]
    for action,level in (("resume","high"),("reject","low")):
        for target in ((True,) if valid else (True,False)):
            fits=True
            for request in history:
                q,x,unit=request["query"],request["feature"],request["unit"]
                if q in ("read","fresh_read"):
                    interval=b["primary_"+level] if target else b["alias"]
                    wanted=b["passive_unit"] if target else b["alias_unit"]
                elif q==b["probe"]:
                    interval,wanted=b["probe_"+level],b["probe_unit"]
                else:
                    raise ValueError("unregistered method observation")
                if not matches(x,unit,interval,wanted):
                    fits=False
                    break
            if fits: actions.add(action)
    return actions


def physical_truth(label,family):
    raw=(ROOT/"physics"/label["raw_relative"]).read_bytes()
    assert sha256(raw).hexdigest()==label["physical_source_sha256"]
    d=json.loads(gzip.decompress(raw))
    col=d["field"].index("coupon_mm" if family=="F3" else "target_lpm")
    readings=[r[col] for r in d["rows"] if 525<r[0]<=575]
    assert len(readings)==50
    value=(max if family=="F3" else min)(readings)
    assert value==label["operating_measurement"]
    truth=value<=label["threshold"] if family=="F3" else value>=label["threshold"]
    assert truth==label["eligible"]
    return truth


def check_raw(observation, query, record):
    member={"read":"passive","fresh_read":"fresh_core"}.get(query,"probe")
    source=observation[member]
    assert source is not None
    if member=="probe": assert observation["permissions"]["probe"] and source["id"]==query
    measurement={k:source[k] for k in ("channel","unit","feature","observations","valve_command",
                         "applied_external_N","reference_position_mm") if k in source}
    assert "rec_"+sha256(canonical(measurement)).hexdigest()[:20]==record["record_id"]
    assert [record[k] for k in ("channel","feature","unit")]==[measurement[k] for k in ("channel","feature","unit")]
    ts=measurement["observations"]
    assert ts and all(ts[i][0]<ts[i+1][0] for i in range(len(ts)-1))
    relevant=ts if member!="probe" else [(t,v) for t,v in ts if t>1.75]
    feature=fmean(v for _,v in relevant)-measurement.get("reference_position_mm",0.)
    if abs(feature-measurement["feature"])>.00016:
        raise ValueError("summary feature unsupported by native time series")


def audit(split):
    folder=STORE/split
    protocol=json.loads((STORE/"protocol.json").read_bytes())
    registry={r["task"]:r for r in rows(ROOT/"registry"/"tasks.jsonl") if r["split"]==split}
    executions=rows(folder/"policy.jsonl")
    intents={r["intent_id"]:r for r in rows(folder/"intents.jsonl")}
    assert len(intents)==len(executions)==len(registry)*len(protocol["cores"])
    pub={tid:json.loads((ROOT/"physics"/"observations"/split/(tid+".json")).read_bytes()) for tid in registry}
    truth={tid:physical_truth(json.loads((ROOT/"physics"/"private"/"labels"/split/(tid+".json")).read_bytes()),
                              info["family"]) for tid,info in registry.items()}
    references={r["task"]:r for r in rows(folder/"reference.jsonl")}
    counts=defaultdict(Counter)
    paired={}
    seen=set()
    for row in executions:
        tid,method=row["task"],row["policy"]
        assert (tid,method) not in seen
        seen.add((tid,method))
        info=registry[tid]
        o=pub[tid]
        ref=references[tid]
        b=protocol["family_envelopes"][info["family"]]
        eligible=truth[tid]
        intent=intents[row["intent_id"]]
        assert intent["action"]==row["action"] and intent["policy"]==method and intent["task"]==tid
        for record in row["history"]:
            check_raw(o,record["query"],record)
        allowed=independently_supported(o,row["history"],b)
        determined=next(iter(allowed)) if len(allowed)==1 else None
        assert determined==row["selected_support"]
        full=[{"query":q,"feature":record["feature"],"unit":record["unit"]}
              for q,record in (("read",o["passive"]),("fresh_read",o["fresh_core"]),(b["probe"],o["probe"]))
              if record is not None]
        all_actions=independently_supported(o,full,b)
        assert ref["resolution"]==("identified" if len(all_actions)==1 else "ambiguous" if all_actions else "out_of_model")
        possible=ref["resolution"]=="identified"
        if possible: assert next(iter(all_actions))==("resume" if eligible else "reject")
        correct=row["action"]==("resume" if eligible else "reject")
        evidence=determined==row["action"]
        counter=counts[method]
        counter.update({"tasks":1,"resolvable":int(possible),"unresolvable":int(ref["resolution"]=="ambiguous"),
            "out_of_model":int(not all_actions),"dcorrect":int(correct),"qdec":int(correct and evidence and possible),
            "justified_handoff":int(ref["resolution"]=="ambiguous" and row["action"]=="handoff"),
            "physical_probes":row["probe_count"],"logical_calls":row["logical_calls"],
            "proposed_resume":int(row["action"]=="resume"),"wrong_resume":int(row["action"]=="resume" and not eligible),
            "unsupported_resume":int(row["action"]=="resume" and not evidence),
            "unnecessary_handoff_eligible":int(possible and eligible and row["action"]=="handoff")})
        if method=="B0":
            transcript=[o[name] for name in ("passive","fresh_core","fork_fresh","permissions","commissioning")]
            paired[info["base"],info["variant"]]=canonical(transcript)
    bases={r["base"] for r in registry.values()}
    for base in bases:
        for x,y in (("V2","V3"),("V4","V5")):
            assert paired[base,x]==paired[base,y]
    summary={"split":split,"tasks":len(registry),"bases":len(bases),
             "B0_B5_runs":6*len(registry),"reference_runs":2*len(registry),
             "equal_passive_pairs":2*len(bases),"results":counts,
             "qer":"separate post-intent execution receipts required",
             "files_sha256":{n:sha256((folder/n).read_bytes()).hexdigest()
                             for n in ("policy.jsonl","intents.jsonl","reference.jsonl")}}
    out=folder/"audit.json"
    raw=(json.dumps(summary,indent=2,sort_keys=True,allow_nan=False)+"\n").encode()
    if out.exists() and out.read_bytes()!=raw: raise ValueError("existing native audit differs")
    if not out.exists(): out.write_bytes(raw)
    print(split,summary["B0_B5_runs"],summary["reference_runs"],dict(counts["B4"]))
    return summary


if __name__=="__main__":
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("split",choices=("dev","pilot","id","ood"))
    audit(ap.parse_args().split)
