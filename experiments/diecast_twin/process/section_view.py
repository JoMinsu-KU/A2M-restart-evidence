"""Volume-weighted CAD section for showing a closed tool's inventory on replay."""
from pathlib import Path
import numpy as np
from pxr import Gf,Sdf,Usd,UsdGeom,UsdShade
from scene.cell import look,light

NODE="/World/CavitySection"
GROUPS=32


def material(stage,name,rgb,metal,glow):
    m=UsdShade.Material.Define(stage,NODE+"/Materials/"+name)
    s=UsdShade.Shader.Define(stage,str(m.GetPath())+"/Surface")
    s.CreateIdAttr("UsdPreviewSurface")
    s.CreateInput("diffuseColor",Sdf.ValueTypeNames.Color3f).Set(rgb)
    s.CreateInput("metallic",Sdf.ValueTypeNames.Float).Set(metal)
    s.CreateInput("roughness",Sdf.ValueTypeNames.Float).Set(.42)
    s.CreateInput("emissiveColor",Sdf.ValueTypeNames.Color3f).Set(glow)
    m.CreateSurfaceOutput().ConnectToSource(s.ConnectableAPI(),"surface")
    return m


def author(stage,samples,hydraulic_file,hz):
    # Dedicated inspection camera, off the shop floor. Only the renderer sees
    # this analysis view. Its points carry no rigid-body or fluid collisions.
    origin=UsdGeom.Xform.Define(stage,NODE)
    origin.AddTranslateOp().Set((30,0,1.65))
    cloud=np.load(samples)
    xyz=cloud["points"];types=cloud["component"];vol=cloud["volume_m3"]
    hydraulic=np.load(hydraulic_file)
    if not np.allclose(hydraulic["points"],xyz):raise ValueError("Hydraulic front does not match the CAD sample set")
    arrival=hydraulic["wet_time_s"]
    if not(len(xyz)==len(types)==len(arrival)==len(vol)): raise ValueError("Corrupt fill sampling")
    steel=material(stage,"Dry",(.11,.15,.17),.23,(.012,.022,.030))
    color=material(stage,"Filled",(.96,.46,.09),.34,(.16,.032,.003))
    # A sphere instance is rendered reliably on both Kit 4.5 and recent RTX.
    # Groups follow cumulative physical volume; both cavities fill concurrently.
    for kind,mask in [("Runner",types==0),("Cavities",types!=0)]:
        idx=np.flatnonzero(mask)
        idx=idx[np.argsort(arrival[idx],kind="stable")]
        fraction=(np.cumsum(vol[idx])-.5*vol[idx])/np.sum(vol[idx])
        for i in range(GROUPS):
            slot=idx[np.minimum(GROUPS-1,(fraction*GROUPS).astype(int))==i]
            if not len(slot): continue
            for wet,mat,size in [("Dry",steel,.44),("Wet",color,.71)]:
                name=f"{NODE}/{kind}/{wet}{i:02}"
                inst=UsdGeom.PointInstancer.Define(stage,name)
                proto=UsdGeom.Sphere.Define(stage,name+"/Dot");proto.CreateRadiusAttr(1.)
                UsdShade.MaterialBindingAPI.Apply(proto.GetPrim()).Bind(mat)
                inst.CreatePrototypesRel().SetTargets([proto.GetPath()])
                inst.CreateProtoIndicesAttr([0]*len(slot))
                inst.CreatePositionsAttr(xyz[slot].tolist())
                radii=np.cbrt(vol[slot])*size
                inst.CreateScalesAttr(np.repeat(radii[:,None],3,axis=1).tolist())
                if wet=="Wet":
                    visibility=inst.CreateVisibilityAttr("invisible")
                    visibility.Set("invisible",Usd.TimeCode(0))
                    wet_time=float(np.average(arrival[slot],weights=vol[slot]))
                    if np.isfinite(wet_time):visibility.Set("inherited",Usd.TimeCode(wet_time*hz))
    low=xyz.min(axis=0);high=xyz.max(axis=0)
    center=(low+high)*.5
    target=(30+float(center[0]),float(center[1]),1.65+float(center[2]))
    span=max(float(high[1]-low[1]),float(high[2]-low[2])*1.76)
    c=UsdGeom.Camera.Define(stage,"/World/Cameras/Section")
    c.CreateProjectionAttr("orthographic");c.CreateHorizontalApertureAttr(span*1.62*10)
    c.CreateVerticalApertureAttr(span*1.62*10*9/16);c.CreateClippingRangeAttr((.02,4))
    target=(target[0],target[1],target[2]-.025)
    eye=(target[0]+.65,target[1]-.075,target[2]+.035);look(c.GetPrim(),eye,target)
    light(stage,"SectionKey",(30.6,-.3,2.2),target,(.5,.4),100,5300)


class Section:
    def __init__(self,stage):
        shader=UsdShade.Shader.Get(stage,NODE+"/Materials/Filled/Surface")
        self.tint=shader.GetInput("diffuseColor")
        self.glow=shader.GetInput("emissiveColor")
        self.last={}

    def apply(self,th,when):
        solid=round(th["solid_fraction"]*40)/40
        if self.last.get("solid")!=solid:
            self.tint.Set((.96-.43*solid,.46+.13*solid,.09+.54*solid),when)
            self.glow.Set((.16*(1-solid),.032*(1-solid),.003*(1-solid)),when)
            self.last["solid"]=solid
