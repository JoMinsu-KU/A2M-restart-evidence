"""Read real OpenUSD scene graphs and compare qualitative structure independent of base IDs."""
import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
import os
from pathlib import Path

if os.environ.get("A2M_USD_LIB"):
    import sys
    _library=Path(os.environ["A2M_USD_LIB"])
    sys.path.insert(0,str(_library))
    _dll=os.add_dll_directory(str(_library/"bin"))
from pxr import Usd

ROOT=Path(__file__).resolve().parent.parent


def signature(x):
    return sha256(json.dumps(x,sort_keys=True,separators=(",",":")).encode()).hexdigest()


def circuit(path,family):
    stage=Usd.Stage.Open(str(path))
    if not stage:raise ValueError("could not read authored circuit")
    def childnames(rel):
        return sorted(p.name for p in rel.GetTargets()) if rel else []
    ports=stage.GetPrimAtPath("/World/Ports")
    graph={p.GetName():childnames(p.GetRelationship("circuit:children")) for p in ports.GetChildren()}
    instruments=stage.GetPrimAtPath("/World/Instruments")
    mount={p.GetName():childnames(p.GetRelationship("instrument:physicalPort")) for p in instruments.GetChildren()}
    if not all(len(v)==1 and v[0] in graph for v in mount.values()):
        raise ValueError("invalid port relation")
    def sampled_leaves(node):
        return sorted(n for c in graph[node] for n in sampled_leaves(c)) if graph[node] else [node]
    scopes={k:sampled_leaves(v[0]) for k,v in mount.items()}
    return {"family":family,"parent_children":graph,"direct_binding":mount},scopes


def contact(stage,index,variant):
    # 4 committed physical profiles per base. Aliases share a physical coupon
    # profile while exposing different instrumentation or permissions.
    profile=(0,1,0,1,0,1,2,3)[variant]
    lane=f"/World/L{4*index+profile:03d}"
    def attr(name,field):
        p=stage.GetPrimAtPath(lane+"/"+name)
        if not p:raise ValueError("missing authored lane")
        return p.GetAttribute(field).Get()
    axis=str(attr("LinearGuide","physics:axis"))
    axial={"X":0,"Y":1}[axis]
    lateral=1-axial
    center=attr("Coupon","xformOp:translate")
    coupon=attr("Coupon/Solid","xformOp:scale")
    limit=attr("LinearGuide","physics:upperLimit")
    pads={}
    for part in ("Stop","SecondStop"):
        pos=attr(part,"xformOp:translate")
        extent=attr(part,"xformOp:scale")
        cross=pos[lateral]-center[lateral]
        vertical=pos[2]-center[2]
        gap=pos[axial]-center[axial]-(extent[axial]+coupon[axial])/2
        aligned=abs(cross)<(extent[lateral]+coupon[lateral])/2 and abs(vertical)<(extent[2]+coupon[2])/2
        pads[part]={"lateral_width_class":"narrow" if extent[lateral]<.75*coupon[lateral] else "full_width",
                    "reachable_on_guide":bool(aligned and 0<=gap<=limit),
                    "lateral_position":"center" if abs(cross)<1e-6 else ("positive" if cross>0 else "negative")}
    body_target=stage.GetPrimAtPath(lane+"/LinearGuide").GetRelationship("physics:body1").GetTargets()
    assert len(body_target)==1 and body_target[0].name=="Coupon"
    return {"family":"F3","prismatic_axis":axis,"pads":pads}


def run():
    physics=ROOT/"physics"
    tasks=list(map(json.loads,(ROOT/"registry"/"tasks.jsonl").read_bytes().splitlines()))
    bases={r["base"]:r for r in map(json.loads,(ROOT/"registry"/"bases.jsonl").read_bytes().splitlines())}
    count=Counter((r["split"],r["family"]) for r in bases.values())
    groups=defaultdict(lambda:defaultdict(set))
    definitions={}
    names={}
    for split in ("dev","pilot","id","ood"):
        scene=physics/"private"/"F3"/split/"hz240"/f"fixture_{count[split,'F3']}.usda"
        if not scene.exists():raise ValueError(f"missing stage for {split}")
        stage=Usd.Stage.Open(str(scene))
        for r in (x for x in tasks if x["split"]==split):
            base,family,tid=r["base"],r["family"],r["task"]
            v=int(r["variant"][1:])
            obs=json.loads((physics/"observations"/split/(tid+".json")).read_bytes())
            permission={"catalog":[obs["probe"]["id"]] if obs["permissions"]["probe"] else [],
                        "target_binding_attested":obs["commissioning"]["valid_for_target"]}
            if family in ("F1","F2"):
                path=physics/"private"/family/split/base/f"v{v}.usda"
                structure,scopes=circuit(path,family)
            else:
                structure=contact(stage,bases[base]["index"],v)
                path=scene
                scopes={"channel":obs["passive"]["channel"],"unit":obs["passive"]["unit"]}
            desc={"structure":structure,"scopes":scopes,"permissions":permission}
            bucket=groups[family,split]
            for k,val in dict(**desc,combined=desc).items():
                code=signature(val)
                bucket[k].add(code);definitions[code]=val
            names[tid]={"scene":str(path.relative_to(ROOT)).replace("\\","/"),"signature":signature(desc)}
    result={}
    for family in ("F1","F2","F3"):
        results={}
        for k in ("structure","scopes","permissions","combined"):
            dev=groups[family,"dev"][k]
            identification=groups[family,"id"][k]
            outside=groups[family,"ood"][k]
            results[k]={"dev_distinct":len(dev),"id_distinct":len(identification),"ood_distinct":len(outside),
                        "dev_id_shared":len(dev&identification),"dev_ood_shared":len(dev&outside),
                        "id_ood_shared":len(identification&outside)}
        assert results["combined"]["dev_ood_shared"]==0 and results["combined"]["id_ood_shared"]==0
        result[family]=results
    out=ROOT/"finite"/"native_records"/"structural_overlap.json"
    payload={"usd_version":list(Usd.GetVersion()),"comparison":result,"definitions":definitions,
             "by_task":names,"scope":"Direct USD physical relationships and qualitative guide/contact layout. Permission, scope and combined overlaps are reported separately. No classification scores."}
    raw=(json.dumps(payload,sort_keys=True,indent=2)+"\n").encode()
    if out.exists() and out.read_bytes()!=raw:raise ValueError("structural audit changed")
    if not out.exists():out.write_bytes(raw)
    print("Verified real USD structural signatures",len(names),"tasks",len(definitions),"distinct feature signatures")


if __name__=="__main__":run()
