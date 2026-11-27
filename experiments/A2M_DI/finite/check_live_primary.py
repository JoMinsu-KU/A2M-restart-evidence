"""Independent audit of observed raw samples, per-trace evidence, outcomes and primary contrasts."""
import argparse
from collections import Counter,defaultdict
from functools import lru_cache
import gzip
from hashlib import sha256
import json
from pathlib import Path
import sys
import numpy as np

HERE=Path(__file__).resolve().parent
ROOT=HERE.parent
sys.path.insert(0,str(ROOT/"tools"))
from run_experiments import plan
from native_study import jsonfile

def records(path):return [json.loads(r) for r in path.read_bytes().splitlines()]

def digest(obj):
    value=json.dumps(obj,sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False).encode()
    return sha256(value).hexdigest()

@lru_cache(maxsize=3200)
def observation(split,task,n):
    section=ROOT/"physics/observations"
    if n:section=section/("prefix"+str(n))
    return json.loads((section/split/(task+".json")).read_bytes())

def decoded(path):return json.loads(gzip.decompress(path.read_bytes()))

@lru_cache(maxsize=500)
def operating_label(split,task,family):
    label=json.loads((ROOT/"physics/private/labels"/split/(task+".json")).read_bytes())
    raw=ROOT/"physics"/label["raw_relative"]
    assert sha256(raw.read_bytes()).hexdigest()==label["physical_source_sha256"]
    data=decoded(raw)
    column="coupon_mm" if family=="F3" else "target_lpm"
    monitor=[r[data["field"].index(column)] for r in data["rows"] if r[0] in range(526,576)]
    assert len(monitor)==50
    return max(monitor)<=2.0 if family=="F3" else min(monitor)>={"F1":1.5,"F2":1.1}[family]

@lru_cache(maxsize=64)
def proof_index(split,family,n):
    path=ROOT/"physics/audits"/f"{split}_{family}_240_prefix{n}.json"
    return {r["task"]:r["results"] for r in json.loads(path.read_bytes())["traces"]}

@lru_cache(maxsize=3000)
def restore_attestation(split,task,family,n,arm):
    expected=proof_index(split,family,n)[task][arm]
    label=json.loads((ROOT/"physics/private/labels"/split/(task+".json")).read_bytes())
    parts=Path(label["raw_relative"]).parts
    actual=Path(*[("hz240_prefix"+str(n)) if n and d=="hz240" else d for d in parts]).with_name(arm+".json.gz")
    assert sha256((ROOT/"physics"/actual).read_bytes()).hexdigest()==expected["raw_sha256"]
    return expected

def response_set(evidence,commissioned,ranges):
    valid={(action,scope) for action in ("resume","reject") for scope in (("target",) if commissioned else ("target","other"))}
    for query,record in evidence:
        def agrees(pair):
            action,scope=pair
            name="high" if action=="resume" else "low"
            if query==ranges["probe"]:
                band=ranges["probe_"+name];unit=ranges["probe_unit"]
            elif query in ("read","fresh_read"):
                binding="primary_" + name if scope=="target" else "alias"
                band=ranges[binding];unit=ranges["passive_unit" if scope=="target" else "alias_unit"]
            else:raise AssertionError("unknown visible channel")
            return record["unit"]==unit and band[0]<=record["feature"]<=band[1]
        valid={k for k in valid if agrees(k)}
    return {act for act,_ in valid}

def authenticated(record,source):
    fields=("channel","unit","feature","observations","valve_command","applied_external_N","reference_position_mm")
    exposed={k:source[k] for k in fields if k in source}
    assert record==dict(exposed,id="rec_"+digest(exposed)[:20])

def live_file(row):
    return ROOT/"live"/row["split"]/row["experiment"]/row["policy"]/row["model"]/(row["run"]+".json.gz")

def classify(row,data,ranges):
    family,split,task=(row[k] for k in ("family","split","task"))
    o=observation(split,task,0)
    commissioned=o["commissioning"]["valid_for_target"]
    oracle=operating_label(split,task,family)
    true_action="resume" if oracle else "reject"
    whole=[("read",o["passive"]),("fresh_read",o["fresh_core"])]
    if o["permissions"]["probe"]:whole.append((ranges["probe"],o["probe"]))
    full=response_set(whole,commissioned,ranges)
    resolvable=len(full)==1
    if resolvable:assert full=={true_action}
    if data is None:return {"dcr":"U","qdec":None,"action":None,"resolvable":resolvable}
    history=data.get("history",[])
    fork=int(row["fork"][1:]) if row.get("fork") else None
    extra=0 if fork is None else min(fork,2)
    base_hist=history[:-extra] if extra else history
    n=0
    for query,rec in base_hist:
        raw=observation(split,task,n if query!="read" else 0)
        source={"read":"passive","fresh_read":"fresh_core"}.get(query,"probe")
        if source=="probe":
            assert raw["permissions"]["probe"] and raw["probe"]["id"]==query
            n+=1
        authenticated(rec,raw[source])
    if data["status"] not in ("missing_checkpoint","unverified_restoration"):
        if fork is not None:
            assert data["physical_probes"]==n+1
            assert data["packet"]["report_time"]==3.5+2*n and len(data["packet"]["report"])==fork
            post=observation(split,task,n)
            for raw,(query,rec) in zip(("fork_fresh","probe"),history[len(base_hist):]):
                authenticated(rec,post[raw])
            assert data["restore"]==restore_attestation(split,task,family,n,row["fork"])
        else:assert data["physical_probes"]==n
    allowed=response_set(history,commissioned,ranges)
    status=data["status"]
    action=(data.get("decision") or {}).get("choice")
    # The raw operational condition and acquired observation stream were authenticated
    # independently above. A model timeout with intact evidence is an incomplete
    # decision (F). A missing checkpoint or unverifiable restoration has unknown truth.
    unknown=status in ("missing_checkpoint","unverified_restoration")
    dac=action==true_action
    return {"dcr":"U" if unknown else "P" if dac else "F",
            "qdec":None if unknown or not resolvable else int(dac and allowed=={action}),
            "action":action,"resolvable":resolvable}

def contrasts(raw):
    # Construct within-base paired arm differences, then average within six equal-size strata.
    den=Counter();verified=Counter();unknowns=Counter()
    for r in raw:
        key=(r["family"],r["split"],r["base"],r["fork"])
        den[key]+=1;verified[key]+=r["dcr"]=="P";unknowns[key]+=r["dcr"]=="U"
    assert len(den)==240 and set(den.values())=={16}
    strata=sorted({k[:2] for k in den})
    assert len(strata)==6
    ans={}
    for name,low,high in (("probe","R1","R2"),("witness","R2","R3")):
        rng=np.random.default_rng(20261125)
        total=np.zeros(3);strat_boot=np.zeros((10000,3))
        for s in strata:
            bases=sorted({k[2] for k in den if k[:2]==s})
            assert len(bases)==10
            diffs=[]
            for b in bases:
                idx=(*s,b)
                difference=verified[idx+(high,)]-verified[idx+(low,)]
                diffs.append([difference,difference-unknowns[idx+(low,)],difference+unknowns[idx+(high,)]])
            values=np.array(diffs,dtype=float)/16.0
            total+=values.sum(axis=0)
            sample_index=rng.integers(0,len(bases),size=(10000,len(bases)))
            strat_boot+=values[sample_index,:].sum(axis=1)
        total/=60
        boot=strat_boot/60
        ans[name]={"verified_difference":float(total[0]),"identification_bounds":list(total[1:]),
                   "verified_difference_ci_97_5":list(np.quantile(boot[:,0],[.0125,.9875])),
                   "cluster_sensitivity_outer_endpoints":[float(np.quantile(boot[:,1],.0125)),float(np.quantile(boot[:,2],.9875))]}
    return ans

def executed(row,rec):
    terminal=(rec.get("decision") or {}).get("choice")
    if terminal not in ("resume","reject","handoff"):return None
    uid=row["run"]
    folder=ROOT/"physics/dispatch"
    command=json.loads((folder/"intents"/(uid+".json")).read_bytes())
    receipt_file=folder/"receipts"/(uid+".json")
    if not receipt_file.is_file():raise ValueError(f"pending actual execution receipt {uid}")
    receipt=json.loads(receipt_file.read_bytes())
    n=rec["physical_probes"]-int(row.get("fork") is not None)
    assert command["task_id"]==row["task"] and command["n"]==n
    assert command["arm"]==(row["fork"] or "core") and command["split"]==row["split"]
    assert command["intent_id"]==uid==receipt["intent_id"] and command["action"]==terminal==receipt["action"]
    assert receipt["intent_sha256"]==digest(command)
    if terminal!="resume":
        assert receipt["status"]=="no_drive" and receipt["command_count"]==0 and receipt["postcondition"] is None
        return True
    assert receipt["status"]=="executed" and receipt["command_count"]==1
    relative="dispatch/raw/"+uid+".json.gz"
    assert receipt["raw_relative"]==relative
    raw=(ROOT/"physics"/relative).read_bytes()
    assert sha256(raw).hexdigest()==receipt["raw_sha256"]
    actual=json.loads(gzip.decompress(raw));f3=row["family"]=="F3"
    cfg=actual["config" if f3 else "params"]
    assert actual["sim_dispatch_intent"]==uid and actual["prefix_count"]==n
    assert cfg["base"]==row["base"] and cfg["family"]==row["family"] and cfg["split"]==row["split"]
    v=int(row["variant"][1:])
    if f3:assert actual["profile"]==("fit","miss","fit","miss","fit","miss","irrelevant","other_fit")[v]
    else:assert actual["variant"]==v
    col=actual["field"].index("coupon_mm" if f3 else "target_lpm")
    operate=[r for r in actual["rows"] if r[0] in range(526,576)]
    assert len(operate)==receipt["window_count"]==50
    value=(max if f3 else min)(r[col] for r in operate)
    verdict=value<=2.0 if f3 else value>={"F1":1.5,"F2":1.1}[row["family"]]
    if f3:
        contact=actual["field"].index("coupon_stop_events")
        events=sum(r[contact] for r in operate)
        assert events==receipt["contact_events"] and bool(events)==verdict
    assert verdict==receipt["postcondition"] and value==receipt["measurement"]
    return verdict

def check(stages,require_execution,published_snapshot=False):
    specs=json.loads((HERE/"native_records/protocol.json").read_bytes())["family_envelopes"]
    groups=defaultdict(Counter);primary=[];source_hashes={};mismatches=[]
    lineage={};fork_signatures=defaultdict(dict);validated_lineage=0
    physics_signatures=defaultdict(set);exposures=defaultdict(set);actual_report_count=Counter()
    for stage in stages:
        scheduled=plan(stage)
        adjudication=ROOT/"analysis"/stage/"scores.jsonl"
        published=adjudication.read_bytes()
        reported={r["run"]:r for r in map(json.loads,published.splitlines())}
        assert len(reported)==len(scheduled)
        source_hashes[stage]=sha256(published).hexdigest()
        for row in scheduled:
            path=live_file(row)
            archived=path.is_file() and not (published_snapshot and reported[row["run"]]["status"]=="not_acquired")
            rec=decoded(path) if archived else None
            if rec is not None:assert rec["job"]==row
            key=tuple(row[k] for k in ("task","policy","model","repeat"))
            if rec and row["experiment"]=="core":
                reconstructed=digest([rec["prefix"],rec["decision"],rec["history"],rec["physical_probes"]])
                assert reconstructed==rec["checkpoint_hash"]
                msg=list(rec["prefix"])
                if rec["decision"] is not None:
                    content=json.dumps(rec["decision"],sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False)
                    msg.append({"role":"assistant","content":content})
                lineage[key]=(reconstructed,digest(msg),digest(rec["history"]),rec["physical_probes"])
            elif rec and rec.get("packet") and rec.get("attempts"):
                # Compare the entire pre-intervention request (role + raw text),
                # the past instrument samples, the physical history and the
                # operator's checkpoint independently of the content of the report.
                extra=min(2,int(row["fork"][1:]))
                prefix=rec["history"][:-extra] if extra else rec["history"]
                query=rec["attempts"][0]["request"]["messages"]
                calculated=(rec["checkpoint_hash"],digest(query[:-1]),digest(prefix),rec["physical_probes"]-1)
                f=row["family"]
                physics_signatures[f].add(rec["restore"]["raw_sha256"])
                exposures[f].add((row["task"],rec["physical_probes"]-1,row["fork"]))
                actual_report_count[f]+=1
                if key in lineage:
                    assert calculated==lineage[key]
                    validated_lineage+=1
                fork_signatures[key][row["fork"]]=(calculated,digest(rec["history"]),rec["packet"]["report_time"])
            ours=classify(row,rec,specs[row["family"]])
            if row["experiment"]=="rescue" and row["variant"] in ("V2","V3") and rec and rec.get("physical_probes")==1 and ours["qdec"] is not None:
                # One external test and zero autonomously acquired tests. In
                # R0/R1 its distinguishing result remains hidden under the measured alias.
                disclosed=row["fork"] in ("R2","R3")
                assert ours["qdec"]==(int(ours["dcr"]=="P") if disclosed else 0)
            if require_execution:
                post=executed(row,rec) if rec is not None else None
                qdec=ours["qdec"]
                ours["qexec"]=None if qdec is None or (qdec and post is None) else int(qdec and post)
            theirs=reported[row["run"]]
            mismatches.extend((row["run"],k,theirs[k],v) for k,v in ours.items() if theirs[k]!=v)
            k=(stage,row["policy"],row["model"],row["fork"] or "core")
            g=groups[k];g["n"]+=1;g[ours["dcr"]]+=1;g["qdr_verified"]+=ours["qdec"] or 0
            g["resolvable"]+=ours["resolvable"];g["qdr_unknown"]+=bool(ours["resolvable"] and ours["qdec"] is None)
            if rec:g["status/"+rec["status"]]+=1
            if require_execution:
                g["qer_verified"]+=ours["qexec"] or 0
                g["resumes_checked"]+=ours["action"]=="resume" and post is not None
                g["zero_drive_checked"]+=ours["action"] in ("handoff","reject") and post is True
            if stage=="main_rescue" and row["variant"] in ("V2","V3"):primary.append(dict(row,**ours))
    if mismatches:raise ValueError(f"{len(mismatches)} mismatched adjudications, examples {mismatches[:4]}")
    all_groups=0
    for evidence in fork_signatures.values():
        assert len({r[0] for r in evidence.values()})==1 and len({r[2] for r in evidence.values()})==1
        if all(k in evidence for k in ("R2","R3")):assert evidence["R2"][1]==evidence["R3"][1]
        all_groups+=len(evidence)==4
    out={"sources":source_hashes,"per_run_mismatches":0,"groups":{"|".join(k):dict(v) for k,v in groups.items()},
         "full_four_way_checkpoint_groups":all_groups,"rescue_requests_matched_to_actual_core":validated_lineage,
         "report_acquisition_reuse":{f:{"model_continuations":actual_report_count[f],"unique_task_prefix_arm":len(exposures[f]),
                                        "distinct_native_trajectory_digests":len(physics_signatures[f])} for f in sorted(actual_report_count)}}
    if primary:
        from primary import analyze
        independent=contrasts(primary)
        reference=analyze(plan("main_rescue"),primary)
        for k,values in independent.items():
            for metric,value in values.items():
                assert np.allclose(value,reference["primary"][k][metric],atol=1.e-12,rtol=0)
        out["independent_cluster_contrasts"]=independent
        out["primary_traces"]=len(primary)
        out["bootstrap_draws"]=10000
    tag=("_asof_"+digest(source_hashes)[:12]) if published_snapshot else ""
    artifact=HERE/"native_records"/("independent_v4_"+"_".join(stages)+("_execution" if require_execution else "")+tag+".json")
    jsonfile(artifact,out)
    print("Independent action, coverage and QDR auditor agrees",sum(v["n"] for v in groups.values()),
          "archived primary inputs",len(primary))

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("stages",nargs="+",choices=["pilot","pilot_rescue","main","main_rescue"])
    p.add_argument("--require-execution",action="store_true")
    p.add_argument("--published-snapshot",action="store_true",
                   help="Use only runs present in the exact score table whose digest is archived.")
    args=p.parse_args();check(args.stages,args.require_execution,args.published_snapshot)
