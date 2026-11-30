"""Independent recomputation from raw tick arrays, using a three-node linear solve for F2."""
from collections import Counter
import gzip
import hashlib
import json
import math
from pathlib import Path

import numpy as np

HERE=Path(__file__).resolve().parent
SPEC=json.loads((HERE/"protocol.json").read_bytes())


def equilibrium(p,family,command,effective,c):
    if family=="F1":return [p["nominal"]*effective,p["nominal"],0.],None
    a=p["healthy_share"];b=1-a
    rt_a=.86/a;rt_b=.05/b
    gv_a=1/(1/(a*command)-rt_a);gv_b=1/(1/b-rt_b)
    ga,gb=1/rt_a,1/rt_b;source=p["nominal"]*1.15;gs=1/.15
    matrix=np.array([[gs+gv_a+gv_b,-gv_a,-gv_b],
                     [-gv_a,gv_a+ga+c,-c],[-gv_b,-c,gv_b+gb+c]])
    ph,pa,pb=np.linalg.solve(matrix,np.array([source*gs,0.,0.]))
    return [ga*pa,gb*pb,c*(pa-pb)],[ph,pa,pb]


def interval(values):
    return [min(values),max(values)]


def main():
    rows=json.loads((HERE/"records.json").read_bytes())["records"]
    keyed={(r["family"],r["index"],r["hz"],r["arm"]):r for r in rows}
    if len(keyed)!=48:raise ValueError("Incomplete frozen 8×2×3 ledger")
    pairs=[];worst=Counter()
    for family in SPEC["families"]:
        for index in SPEC["indices_per_family"]:
            other_rates=[]
            for hz in SPEC["hz"]:
                measurements={};traces={};outcomes=[]
                for arm in SPEC["arms"]:
                    rec=keyed[(family,index,hz,arm)]
                    encoded=(HERE/"raw"/f"{family}_{index}_{hz}_{arm}.json.gz").read_bytes()
                    if hashlib.sha256(encoded).hexdigest()!=rec["receipt_sha256"]:raise ValueError("Changed raw")
                    d=json.loads(gzip.decompress(encoded))
                    p=d["params"];prev=[d["initial_flows"][q] for q in ("A","B","cross")]
                    keep=math.exp(-1/(hz*p["tau"]))
                    memo={};op_a=[];op_b=[];op_cross=[];op_header=[]
                    if len(d["steps"])!=round(5.75*hz) or len(d["rows"])!=575:raise ValueError("Incomplete trajectory")
                    for j,z in enumerate(d["steps"],1):
                        tick,t,cmd,eff,c,ph,pa,pb,ea,eb,ex,a,b,x,ia,ib,_=z
                        if (tick,t)!=(j,j/hz):raise ValueError("Missing integration tick")
                        expected_gain=.25 if family=="F1" and arm=="perturbed" and (j-1)/hz>=4.25 else 1.
                        expected_cross=4. if family=="F2" and arm=="perturbed" else 0.
                        if eff!=cmd*expected_gain or c!=expected_cross:raise ValueError("Unexpected physical intervention")
                        key=(cmd,eff,c)
                        if key not in memo:memo[key]=equilibrium(p,family,*key)
                        eq,press=memo[key]
                        worst["node_solve_max_abs_error"]=max(worst["node_solve_max_abs_error"],
                            max(abs(q-u) for q,u in zip(eq,[ea,eb,ex])))
                        if press is not None:
                            worst["pressure_solve_max_abs_error"]=max(worst["pressure_solve_max_abs_error"],
                                max(abs(q-u) for q,u in zip(press,[ph,pa,pb])))
                        predicted=[q*keep+target*(1-keep) for q,target in zip(prev,eq)]
                        worst["recurrence_max_abs_lpm"]=max(worst["recurrence_max_abs_lpm"],
                            max(abs(q-u) for q,u in zip(predicted,[a,b,x])))
                        worst["mass_balance_max_abs_lpm"]=max(worst["mass_balance_max_abs_lpm"],
                            abs(ia-(a+x)),abs(ib-(b-x)),abs((ia+ib)-(a+b)))
                        prev=[a,b,x]
                    for sample in d["rows"]:
                        k,t,tag,probe,target,header,cmd,a,b,x,ia,ib=sample
                        stepped=d["steps"][math.ceil(k*hz/100)-1]
                        if abs(t-stepped[1])>1e-8 or any(abs(q-u)>6e-8 for q,u in zip([a,b,x],stepped[11:14])):
                            raise ValueError("100Hz output not bound to independently selected solver frame")
                        if abs(header-a-b)>1.1e-8 or target!=a or probe!=a:
                            raise ValueError("Installed circuit hierarchy disagrees with measured target")
                        if 525<k<=575:op_a.append(a);op_b.append(b);op_cross.append(x);op_header.append(header)
                    outcome=min(op_a)>=SPEC[family]["target_min_lpm"]
                    if len(op_a)!=50 or outcome!=rec["eligible"] or min(op_a)!=rec["minimum_operating_lpm"]:
                        raise ValueError("Incorrect independently measured outcome")
                    measurements[arm]={"action":rec["b1"]["action"],"queries":rec["b1"]["queries"],
                        "operating_eligible":outcome,"min_target_lpm":min(op_a),"mean_B_lpm":sum(op_b)/50,
                        "mean_cross_lpm":sum(op_cross)/50,"mean_header_lpm":sum(op_header)/50,
                        "initial_public_feature_lpm":rec["primary_lpm"],"test_feature_lpm":rec["probe_lpm"]}
                    outcomes.append((outcome,rec["b1"]["action"]));traces[arm]=(d,rec)
                sham,srec=traces["sham"];challenged,crec=traces["perturbed"]
                if sham["initial_flows"]!=challenged["initial_flows"]:raise ValueError("Different initial conditions")
                matched=sham["rows"][:350]==challenged["rows"][:350]
                if family=="F1" and (not matched or sham["steps"][:round(4.25*hz)]!=challenged["steps"][:round(4.25*hz)]):
                    raise ValueError("State changed before the nominated event")
                if family=="F1" and srec["public_sha256"]!=crec["public_sha256"]:raise ValueError("Perturbation leaked into the past")
                other_rates.append(outcomes)
                if hz==240:pairs.append({"family":family,"index":index,"base":p["base"],
                    "same_rows_through_last_inspection":matched,"same_public_packet":srec["public_sha256"]==crec["public_sha256"],
                    "same_classical_history":srec["b1"]["history_sha256"]==crec["b1"]["history_sha256"],**measurements})
            if not all(v==other_rates[0] for v in other_rates):raise ValueError("Decision or operation changed across solver rates")
    if max(worst.values())>1e-10:raise ValueError(f"Numerical audit failed {worst}")
    out={"families":{},"pairs_240hz":pairs,"numerical_residuals":dict(worst),
         "native_unchanged_sham_max_lpm":max(r["all_575_sham_vs_frozen_max_difference"] for r in rows if r["arm"]=="sham"),
         "solver_rates_hz":SPEC["hz"],"operation_or_policy_disagreements_across_rates":0}
    for f in SPEC["families"]:
        rr=[r for r in pairs if r["family"]==f]
        out["families"][f]={arm:{"min_operating_target_lpm":interval([r[arm]["min_target_lpm"] for r in rr]),
            "mean_operating_cross_lpm":interval([r[arm]["mean_cross_lpm"] for r in rr]),
            "mean_operating_B_lpm":interval([r[arm]["mean_B_lpm"] for r in rr]),
            "public_primary_lpm":interval([r[arm]["initial_public_feature_lpm"] for r in rr]),
            "policy_choices":dict(Counter(r[arm]["action"] for r in rr)),
            "operating_eligible":sum(r[arm]["operating_eligible"] for r in rr)} for arm in SPEC["arms"]}
    (HERE/"audit.json").write_text(json.dumps(out,indent=2,allow_nan=False),encoding="utf8")
    print(json.dumps({k:v for k,v in out.items() if k!="pairs_240hz"}))


if __name__=="__main__":main()
