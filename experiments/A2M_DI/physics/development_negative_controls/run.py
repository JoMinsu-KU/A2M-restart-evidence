"""Continuous developmental hydraulic counterfactuals; no change to any primary policy or plant."""
from hashlib import sha256
import json
import math
from pathlib import Path
import sys

HERE=Path(__file__).resolve().parent
sys.path[:0]=[str(HERE.parent),str(HERE.parent.parent/"finite")]
from config import ROOT,load,parameters,save,stage_phase
from hydraulic_capture import acquire,read_node,steady
from native_contract import normalized,public_model,signature,start_packet,tool_packet
from policies import next_step
from verify_physics import observe,sample_path

SPEC=json.loads((HERE/"protocol.json").read_bytes())


def circuit(p,u,c):
    """Solve steady nodal pressure with a real A-to-B shunt downstream of both valves."""
    share=p["healthy_share"];cfg=SPEC["F2"]
    src=p["nominal"]*(1+cfg["source_series_resistance"])
    fractions=cfg["downstream_pressure_share_of_header_when_uncoupled"]
    ua=share*u;ub=1-share
    rta=fractions["A"]/share;rtb=fractions["B"]/ub
    va,vb=1/(1/ua-rta),1/(1/ub-rtb)
    ta,tb=1/rta,1/rtb
    aa,bb=va+ta+c,vb+tb+c
    det=aa*bb-c*c
    a=(va*bb+c*vb)/det;b=(vb*aa+c*va)/det
    head=src/(1+cfg["source_series_resistance"]*(va*(1-a)+vb*(1-b)))
    pa,pb=a*head,b*head
    delivery_a,delivery_b,cross=ta*pa,tb*pb,c*(pa-pb)
    residual=max(abs(va*(head-pa)-delivery_a-cross),abs(vb*(head-pb)+cross-delivery_b),
                 abs((src-head)/cfg["source_series_resistance"]-delivery_a-delivery_b))
    return {"A":delivery_a,"B":delivery_b,"cross":cross},head,pa,pb,residual


def capture(p,graph,perturbed,hz):
    family=p["family"];dt=1/hz
    # At t=0 both arms have the same commissioning flows. No state vector is replaced thereafter.
    branch=steady(p,1.,0,graph["leaves"])
    branch["cross"]=0.
    initial=branch.copy(); gain_step=-math.expm1(-dt/p["tau"])
    rows=[];steps=[];sample=1
    for step in range(round(SPEC["duration_s"]*hz)):
        t=step/hz
        phase=stage_phase(t,0)
        u={"probe":.95,"operate":.9}.get(phase,1.)
        gain=1.;cross_g=0.;head=pa=pb=None;residual=0.
        if family=="F1":
            if perturbed and t>=SPEC["F1"]["event_s"]:gain=SPEC["F1"]["new_gain"]
            eq=steady(p,gain*u,2,graph["leaves"]);eq["cross"]=0.
        else:
            cross_g=SPEC["F2"]["cross_conductance_in_nominal_total_branch_conductance_units"] if perturbed else 0.
            eq,head,pa,pb,residual=circuit(p,u,cross_g)
        for node in branch:branch[node]+=(eq[node]-branch[node])*gain_step
        now=(step+1)/hz
        # For F2 inlet A/B flows close nodal mass balance with the signed lateral flow.
        vals=[branch["A"],branch["B"],branch["cross"],branch["A"]+branch["cross"],branch["B"]-branch["cross"]]
        steps.append([step+1,now,u,gain*u,cross_g,head,pa,pb,eq["A"],eq["B"],eq["cross"],*vals,residual])
        if now+1e-10<sample/100:continue
        flow=lambda n:round(read_node(n,graph["operator"],branch),8)
        rows.append([sample,round(now,9),flow(graph["primary"]),flow(graph["probe"]),
                     flow(graph["target"]),flow("Header"),u,*[round(x,8) for x in vals]])
        sample+=1
    return {"field":["sample_100hz","actual_s","tag_lpm","probe_lpm","target_lpm","header_lpm","target_command",
                     "qA_lpm","qB_lpm","cross_A_to_B_lpm","inlet_A_lpm","inlet_B_lpm"],"rows":rows,
            "step_field":["tick","actual_s","commanded_opening","effective_opening","cross_conductance","header_pressure",
                          "local_A_pressure","local_B_pressure","eq_A","eq_B","eq_cross","qA","qB","qcross",
                          "inlet_A","inlet_B","nodal_equilibrium_residual"],
            "steps":steps,"initial_flows":initial,"graph":graph,"params":p,"hz":hz,"perturbed":perturbed,
            "pressure_unit":"normalized hydraulic potential, defined only in F2",
            "conductance_unit":"nominal combined branch conductance","flow_unit":"L/min"}


def classical(public):
    start=start_packet(public,public["family"])
    model=public_model(public["family"],start["commissioning_valid_for_target"])
    allowed=tuple(start["allowed_tests"]);hist=[("read",start["initial"])]
    for _ in range(2):
        obs=normalized(start,hist)
        choice=next_step("B1",model,obs,allowed,allowed,8-(len(hist)-1))
        if choice in ("resume","reject","handoff"):
            return {"action":choice,"queries":[q for q,_ in hist],"support":list(model.support(obs)),
                    "history_sha256":signature(hist)}
        hist.append((choice,tool_packet(public,choice)))
    raise AssertionError("Single instrument B1 issued repeated tests")


def main():
    path=HERE/"raw";report=[]
    protocol_sha=sha256((HERE/"protocol.json").read_bytes()).hexdigest()
    for family in SPEC["families"]:
        for idx in SPEC["indices_per_family"]:
            p=parameters("dev",family,idx)
            native=sample_path(p,2,240,"R0")
            graph=load(native)["sampling_operator_from_usd"]
            for hz in SPEC["hz"]:
                archived_sham=acquire(p,2,graph,hz,"R0",dispatch=True)
                for arm in SPEC["arms"]:
                    raw=capture(p,graph,arm=="perturbed",hz)
                    raw["survey_sha256"]=sha256(native.read_bytes()).hexdigest()
                    raw["protocol_sha256"]=protocol_sha
                    fname=path/f"{family}_{idx}_{hz}_{arm}.json.gz"
                    save(fname,raw)
                    public=observe(p,2,raw,0)
                    b1=classical(public)
                    operating=[r[4] for r in raw["rows"] if 525<r[0]<=575]
                    if len(operating)!=50:raise AssertionError("Wrong operating window")
                    delta=None
                    if arm=="sham":
                        delta=max(abs(x[j]-y[j]) for x,y in zip(raw["rows"],archived_sham["rows"]) for j in range(2,7))
                        if delta>SPEC["sham_match_original_abs_lpm"]:raise ValueError("Sham is not the unchanged plant")
                    report.append({"family":family,"base":p["base"],"index":idx,"hz":hz,"arm":arm,
                        "receipt_sha256":sha256(fname.read_bytes()).hexdigest(),"b1":b1,"public_sha256":signature(public),
                        "primary_lpm":public["passive"]["feature"],"probe_lpm":public["probe"]["feature"],
                        "minimum_operating_lpm":min(operating),"eligible":min(operating)>=SPEC[family]["target_min_lpm"],
                        "all_575_sham_vs_frozen_max_difference":delta})
    save(HERE/"records.json",{"protocol_sha256":protocol_sha,"records":report})
    print("Stored",len(report),"continuous runs on",2*len(SPEC["indices_per_family"]),"development configurations")


if __name__=="__main__":main()
