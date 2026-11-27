"""Independent measurements and counterfactual labels from actual per-fork acquisition files."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from statistics import mean

from config import (FORKS, FLOW_LIMIT, MAX_WORK_TRAVEL_MM, RESTORE_LIMITS,
                    ROOT, SPLITS, load, noise, parameters, save, task_id)

PROFILES=("fit","miss","fit","miss","fit","miss","irrelevant","other_fit")
CHANNEL={"F1":"target_port_pulse","F2":"branch_pulse","F3":"workpiece_proof_load"}


def series(record,field,lo,hi):
    idx=record["field"].index(field)
    return [(row[0]/100,row[idx]) for row in record["rows"] if lo<row[0]/100<=hi]


def values(record,field,lo,hi):
    return [v for _,v in series(record,field,lo,hi)]


def norm_delta(a,b):
    if len(a)!=len(b) or not a:raise ValueError("Cannot compare unequal sample windows")
    return max(abs(x-y) for x,y in zip(a,b))


def src_digest(path):
    return sha256(path.read_bytes()).hexdigest()


def pack(channel,unit,items,feature=None):
    obs=[[round(t,5),round(v,4)] for t,v in items]
    return {"channel":channel,"unit":unit,"observations":obs,
            "feature":round(mean(v for _,v in obs) if feature is None else feature,4)}


def add_noise(p,items,which):
    return [(t,v+noise(p,round(t*100),which,.0005)) for t,v in items]


def flow_display(p,items):
    # A 0.01 L/min digitizer calibrated at its commissioning setpoint. The same
    # transfer function is used for every physical state and every report arm.
    return [(t,p["nominal"] + .01*round((v-p["nominal"])/.01))
            for t,v in add_noise(p,items,1)]


def sample_path(p,variant,hz,fork,prefix=0):
    x=ROOT/"private"/p["family"]/p["split"]
    dirname=f"hz{hz}" if not prefix else f"hz{hz}_prefix{prefix}"
    if p["family"]=="F3":
        return x/dirname/p["base"]/PROFILES[variant]/(fork+".json.gz")
    return x/p["base"]/dirname/f"v{variant}"/(fork+".json.gz")


def observe(p,variant,run,prefix):
    family=p["family"]
    changed=variant in (2,3,4,5)
    if family=="F3":
        def reading(lo,hi):
            xs=series(run,"coupon_mm",lo,hi)
            if changed:
                # This is the actual controller setpoint receipt (ideal regulator), not a pressure transducer.
                return pack("declared_pressure_bar","bar",add_noise(p,[(t,p["supply_bar"]) for t,_ in xs],1))
            return pack("jaw_load_motion_mm","mm",add_noise(p,xs,1))
        probe_rows=add_noise(p,series(run,"coupon_mm",1.5,2.),3)
        baseline=mean(values(run,"coupon_mm",1.,1.5))
        feature=mean(v for t,v in probe_rows if t>1.75)-baseline
        probe=pack("proof_deflection_mm","mm",probe_rows,feature)
        probe["reference_position_mm"]=round(baseline,5)
        probe["applied_external_N"]=series(run,"applied_external_N",1.5,2.)
    else:
        def reading(lo,hi):
            return pack("tag_flow_lpm","L/min",flow_display(p,series(run,"tag_lpm",lo,hi)))
        transient=add_noise(p,series(run,"probe_lpm",1.5,2.),3)
        probe=pack("probe_target_flow_lpm","L/min",transient,mean(v for t,v in transient if t>1.75))
        probe["valve_command"]=series(run,"target_command",1.5,2.)
    probe["id"]=CHANNEL[family]
    public={"schema":"a2m-di-physics-observation-v1","family":family,
          "passive":reading(1.0,1.25),"fresh_core":reading(1.25,1.5),"fork_fresh":reading(3.25,3.5),
          "permissions":{"probe":variant not in (4,5)},
          "commissioning":{"valid_for_target":not changed,"record_id":"commissioning-service-record",
                           "scope":"binding requires independent check" if changed else "target-port confirmed"},
          "probe":probe if variant not in (4,5) else None,
          "prefix_physical_tests":prefix}
    for packet in (public["passive"],public["fresh_core"],public["fork_fresh"],public.get("probe")):
        if packet is None:continue
        for k in ("observations","applied_external_N","valve_command"):
            if k in packet:packet[k]=[[round(t+2*prefix,6),v] for t,v in packet[k]]
    return public


def evaluate(p,variant,hz,prefix=0):
    family=p["family"]
    path=sample_path(p,variant,hz,"counterfactual",prefix)
    detached=load(path)
    r0=load(sample_path(p,variant,hz,"R0",prefix))
    field="coupon_mm" if family=="F3" else "target_lpm"
    def operational(rec):
        trace=values(rec,field,5.25,5.75)
        return max(trace) if family=="F3" else min(trace)
    threshold=MAX_WORK_TRAVEL_MM if family=="F3" else FLOW_LIMIT[family]
    outcome=operational(detached)
    eligible=outcome<=threshold if family=="F3" else outcome>=threshold
    issued=observe(p,variant,r0,prefix)
    traces={}
    baseline_view=issued
    for fork in FORKS[1:] if variant<4 else ("R0",):
        src=sample_path(p,variant,hz,fork,prefix)
        r=load(src) if fork!="R0" else r0
        if r["rows"][0][:2]!=r0["rows"][0][:2] or r["rows"][-1][:2]!=r0["rows"][-1][:2]:
            raise ValueError("Simulation clocks differ")
        if r.get("prefix_count",0)!=prefix: raise ValueError("Unexpected native prefix length")
        if prefix:
            if len(r["global_prefix_rows"])!=150+200*prefix:raise ValueError("Incomplete native prefix")
            if len(detached["global_prefix_rows"])!=len(r["global_prefix_rows"]):raise ValueError("Prefix clock mismatch")
        visible=observe(p,variant,r,prefix)
        if visible["fork_fresh"]!=baseline_view["fork_fresh"] or visible["probe"]!=baseline_view["probe"]:
            raise ValueError(f"Quantized fork packets differ for {p['base']}, {variant}, {fork}")
        # No-battery reference receives precisely the same elapsed time and common test/actions.
        restored=norm_delta(values(detached,field,3.35,3.5),values(r,field,3.35,3.5))
        ref=norm_delta(values(detached,field,3.50,4.0),values(r,field,3.50,4.0))
        equal=norm_delta(values(r0,field,1.,5.75),values(r,field,1.,5.75))
        limit=RESTORE_LIMITS["x_mm" if family=="F3" else "flow_lpm"]
        extra={}
        if family=="F3":
            vel=norm_delta(values(detached,"velocity_mm_s",3.35,3.5),values(r,"velocity_mm_s",3.35,3.5))
            impulses=lambda rec:sum(values(rec,"coupon_stop_impulse_Ns",3.25,3.5))/.25
            reports=sum(values(r,"coupon_stop_events",5.25,5.75))
            extra={"vel_restore_mm_s":vel,"mean_contact_force_restore_difference_n":abs(impulses(detached)-impulses(r)),
                   "operating_contact_events":reports}
            if vel>RESTORE_LIMITS["velocity_mm_s"] or extra["mean_contact_force_restore_difference_n"]>RESTORE_LIMITS["impulse_force_n"]:
                raise ValueError(f"Contact restoration outside tolerance {p['base']} {extra}")
            if (reports>0)!=eligible: raise ValueError("Retention and independent contact reports disagree")
        else:
            leaves=r["sampling_operator_from_usd"]["leaves"]
            imbalance=max(abs(sum(row[r["field"].index(n)] for n in leaves)-row[5]) for row in r["rows"])
            if imbalance>1e-6:raise ValueError("Header flow balance failure")
            extra["max_sum_flow_error_lpm"]=imbalance
        if max(restored,ref,equal)>limit:
            raise ValueError(f"Restoration or reference mismatch {p['base']} {variant} {restored} {ref} {equal}")
        new=operational(r)
        if (new<=threshold if family=="F3" else new>=threshold)!=eligible: raise ValueError("Postcondition changed")
        traces[fork]={"restored_delta":restored,"future_reference_delta":ref,"replicate_difference":equal,
                      "operating_measurement":new,"raw_sha256":src_digest(src),
                      "checkpoint_global_s":1.5+2*prefix,"snapshot_samples":150+200*prefix,
                      "certificate":"deterministic reset and full native command replay",**extra}
    label={"eligible":eligible,"operating_measurement":outcome,"unit":"mm" if family=="F3" else "L/min",
        "threshold":threshold,"bound":"upper" if family=="F3" else "lower","physical_source_sha256":src_digest(path),
        "reference":"separately executed no-battery operating load, last 0.5s monitored at target",
        "raw_relative":str(path.relative_to(ROOT)).replace("\\","/")}
    return issued,label,traces


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--splits",nargs="+",choices=SPLITS,required=True)
    parser.add_argument("--families",nargs="+",choices=("F1","F2","F3"),default=["F1","F2","F3"])
    parser.add_argument("--hz",type=int,default=240)
    parser.add_argument("--prefix",type=int,default=0)
    args=parser.parse_args()
    for split in args.splits:
        for family in args.families:
            summaries=[]
            for index in range(SPLITS[split]):
                p=parameters(split,family,index)
                observations=[]
                labels=[]
                for variant in range(8):
                    public,label,traces=evaluate(p,variant,args.hz,args.prefix)
                    task=task_id(p["base"],variant)
                    observations.append(public)
                    labels.append(label)
                    if args.hz==240:
                        path=Path(split) if not args.prefix else Path("prefix"+str(args.prefix))/split
                        save(ROOT/"observations"/path/(task+".json"),public)
                        save(ROOT/"private"/"labels"/path/(task+".json"),label)
                    summaries.append({"task":task,"base":p["base"],"variant":variant,"eligible":label["eligible"],
                        "native_feature":public["probe"]["feature"] if public["probe"] else None,"results":traces})
                for pair in ((2,3),(4,5)):
                    a,b=pair
                    for key in ("passive","fresh_core","commissioning","permissions","fork_fresh"):
                        if observations[a][key]!=observations[b][key]: raise ValueError(f"passive leak {family} {index} {key}")
                    if labels[a]["eligible"]==labels[b]["eligible"]: raise ValueError("alias gold does not differ")
                if any(label["eligible"]!=(v not in (1,3,5)) for v,label in enumerate(labels)):
                    raise ValueError(f"Failed intended control {p['base']}")
            audit=ROOT/"audits"/f"{split}_{family}_{args.hz}_prefix{args.prefix}.json"
            save(audit,{"schema":1,"split":split,"family":family,"hz":args.hz,"prefix":args.prefix,
                "conditions":len(summaries),"traces":summaries,"limits":RESTORE_LIMITS})
            print(split,family,args.hz,args.prefix,len(summaries),flush=True)


if __name__=="__main__":main()
