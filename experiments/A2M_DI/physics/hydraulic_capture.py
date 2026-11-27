"""Capture explicit hydraulic circuit dynamics with connections read back from native USD."""
import argparse
import math
from pathlib import Path
import sys
import traceback

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
from config import FORKS, PHASES, ROOT, SPLITS, parameters, save, stage_phase


def assemble(p,variant,path):
    from pxr import Sdf,Usd,UsdGeom
    stage=Usd.Stage.CreateInMemory()
    root=UsdGeom.Xform.Define(stage,"/World")
    stage.SetDefaultPrim(root.GetPrim())
    # Leaves are actual independent flow state variables; headers are recursively metered sums.
    split=p["ood"] and p["family"]=="F2"
    leaves=["A1","A2","B"] if split else (["A","B","C"] if p["ood"] else ["A","B"])
    nodes={}
    for i,n in enumerate(leaves):
        prim=UsdGeom.Xform.Define(stage,"/World/Ports/"+n)
        prim.AddTranslateOp().Set((float(i),0,0))
        nodes[n]=prim.GetPrim()
    if split:
        nodes["Target"]=UsdGeom.Xform.Define(stage,"/World/Ports/Target").GetPrim()
        nodes["Target"].CreateRelationship("circuit:children").SetTargets([nodes[n].GetPath() for n in ("A1","A2")])
    target="Target" if split else "A"
    nodes["Header"]=UsdGeom.Xform.Define(stage,"/World/Ports/Header").GetPrim()
    children=[target,"B"] if split else leaves
    nodes["Header"].CreateRelationship("circuit:children").SetTargets([nodes[n].GetPath() for n in children])
    meter=UsdGeom.Xform.Define(stage,"/World/Instruments/M1")
    meter_op=meter.AddTranslateOp()
    port=meter.GetPrim().CreateRelationship("instrument:physicalPort")
    def put(name):
        meter_op.Set((float(list(nodes).index(name)),0,0))
        port.SetTargets([nodes[name].GetPath()])
    put(target)
    ref=UsdGeom.Xform.Define(stage,"/World/Instruments/IndependentProbe").GetPrim()
    ref.CreateRelationship("instrument:physicalPort").SetTargets([nodes[target].GetPath()])
    spare=UsdGeom.Xform.Define(stage,"/World/Instruments/Spare").GetPrim()
    spare.CreateRelationship("instrument:physicalPort").SetTargets([nodes["B"].GetPath()])
    stage.GetRootLayer().Export(str(path.with_name(path.stem+"_commission.usda")))
    if variant in (2,3,4,5):
        if p["family"]=="F2": put("Header")
        elif p["ood"]:
            put("C")
            spare.GetRelationship("instrument:physicalPort").SetTargets([nodes["A"].GetPath()])
        else: put("B")
    if variant==6:
        spare.CreateAttribute("device:revision",Sdf.ValueTypeNames.Int).Set(2)
    if variant==7:
        spare.CreateAttribute("device:installationOffset", Sdf.ValueTypeNames.Double).Set(.05)
    stage.GetRootLayer().Export(str(path))
    actual=Usd.Stage.Open(str(path))
    def read_port(prim):
        return str(actual.GetPrimAtPath(prim).GetRelationship("instrument:physicalPort").GetTargets()[0]).split("/")[-1]
    hierarchy={}
    for n in nodes:
        rel=actual.GetPrimAtPath("/World/Ports/"+n).GetRelationship("circuit:children")
        hierarchy[n]=[str(q).split("/")[-1] for q in rel.GetTargets()] if rel else []
    return {"target":target, "primary":read_port("/World/Instruments/M1"),
            "probe":read_port("/World/Instruments/IndependentProbe"), "operator":hierarchy,"leaves":leaves}


def steady(p,enabled,variant,leaves):
    weak=variant in (1,3,5)
    if p["family"]=="F1":
        gains={n:(.2 if weak and n=="A" else 1.) for n in leaves}
        return {n:p["nominal"]*gains[n]*(enabled if n=="A" else 1.) for n in leaves}
    share=1-p["healthy_share"] if weak else p["healthy_share"]
    g={"B":1-share}
    if "A" in leaves: g["A"]=share*enabled
    else:
        g["A1"]=share*.57*enabled
        g["A2"]=share*.43*enabled
    upstream_resistance=.15
    source_pressure=p["nominal"]*(1+upstream_resistance)
    pressure=source_pressure/(1+upstream_resistance*sum(g.values()))
    return {n:value*pressure for n,value in g.items()}


def read_node(n,tree,values):
    children=tree[n]
    return sum(read_node(c,tree,values) for c in children) if children else values[n]


def acquire(p,variant,ports,hz,fork,prefix=0,dispatch=False):
    leaves=ports["leaves"]
    # The commissioning steady state is calculated before the documented change; no filter history is imported.
    q=steady(p,1.,0,leaves)
    commission=q.copy()
    n=1
    rows=[]
    prefix_rows=[]
    dt=1/hz
    # Exact zero-order-hold solution of the first-order model within each controller tick.
    fraction=-math.expm1(-dt/p["tau"])
    for tick in range(round((PHASES[-1][0]+2*prefix)*hz)):
        phase=stage_phase(tick/hz,prefix)
        if dispatch and phase=="ref": phase="reset"
        u={"probe":.95 if fork!="counterfactual" else 1., "prefix_probe":.95,"ref":.98,"operate":.90}.get(phase,1.)
        eq=steady(p,u,variant,leaves)
        for port in leaves: q[port]+=(eq[port]-q[port])*fraction
        t=(tick+1)/hz
        if t+1e-10<n/100: continue
        read=lambda name:round(read_node(name,ports["operator"],q),8)
        data=[read(ports["primary"]),read(ports["probe"]),read(ports["target"]),read("Header"),u]+[round(q[k],8) for k in leaves]
        if prefix and n<=150+200*prefix: prefix_rows.append([n,round(t,9)]+data)
        if n>200*prefix: rows.append([n-200*prefix,round(t-2*prefix,9)]+data)
        n+=1
    return {"field":["sample_100hz","actual_s","tag_lpm","probe_lpm","target_lpm","header_lpm","target_command"]+leaves,
            "params":p,"variant":variant,"physics_hz":hz,"sampling_operator_from_usd":ports,
            "commissioning_lpm":commission,"fork":fork,"rows":rows,"prefix_count":prefix,
            "canonical_origin_s":2*prefix,"global_prefix_rows":prefix_rows}


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--splits",nargs="+",choices=SPLITS,required=True)
    parser.add_argument("--hz",nargs="+",type=int,default=[240])
    parser.add_argument("--prefix",nargs="+",type=int,default=[0],choices=range(9))
    args=parser.parse_args()
    sys.argv=sys.argv[:1]
    from isaacsim import SimulationApp
    app=SimulationApp({"headless":True,"multi_gpu":False,"width":320,"height":240,"extra_args":[
        "--/app/vulkan=false","--/app/extensions/registryEnabled=false","--/crashreporter/enabled=false"]})
    try:
        from isaacsim.core.version import get_version
        for split in args.splits:
            for family in ("F1","F2"):
                for index in range(SPLITS[split]):
                    p=parameters(split,family,index)
                    base=ROOT/"private"/family/split/p["base"]
                    base.mkdir(parents=True,exist_ok=True)
                    for variant in range(8):
                        stage=base/f"v{variant}.usda"
                        ports=assemble(p,variant,stage)
                        from itertools import product
                        for hz,prefix in product(args.hz,args.prefix):
                            for fork in FORKS:
                                if variant>=4 and fork not in ("counterfactual","R0"): continue
                                # Prohibited probes remain private counterfactuals and are never exported.
                                run=acquire(p,variant,ports,hz,fork,prefix)
                                dirname=f"hz{hz}" if not prefix else f"hz{hz}_prefix{prefix}"
                                save(base/dirname/f"v{variant}"/(fork+".json.gz"),run)
                    print("Hydraulic captured",split,family,index,flush=True)
                save(ROOT/"private"/family/split/"runtime.json",{"isaac":list(get_version()),
                       "engine":"NVIDIA USD relation readback with explicit hydraulic model","hz":args.hz})
    except BaseException:
        traceback.print_exc()
        raise
    finally: app.close()


if __name__=="__main__": main()
