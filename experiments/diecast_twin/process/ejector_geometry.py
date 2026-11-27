"""Visible tooling, shot rod and catch pan for the commissioned casting cycle."""
import math
from pathlib import Path

from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade

from scene.machine import set_machine_opening
from scene.meshlib import Parts

VIS="/World/CastingProcess"
MOVING="/World/Machine/MovingAssembly/MovingDie/Tool"
EJECTOR_IDS=("001101101025","001101101010","001101101026","001101101004")
PAN_CENTER=(-.30,-.014,.765)
PAN_SIZE=(.72,.57,.024)


class ExistingFinish:
    def __init__(self,stage,name):
        self.material=UsdShade.Material.Get(stage,"/World/MachineLooks/"+name)
        self.rgb=self.material.GetSurfaceOutput().GetConnectedSource()[0].GetInput("diffuseColor").Get()
        self.tiled=name in {"Rails","Casting","CastIron","Petrol","Enamel","Furnace"}


def _strip_static_ram(stage):
    mesh=UsdGeom.Mesh.Get(stage,"/World/Machine/ColdChamberShotUnit/Rails")
    points=mesh.GetPointsAttr().Get()
    counts=mesh.GetFaceVertexCountsAttr().Get()
    flat=mesh.GetFaceVertexIndicesAttr().Get()
    kept=[]; faces=[]; start=0; removed=0
    for n in counts:
        indices=flat[start:start+n]; start+=n
        # This exact cylinder is authoring geometry in scene.machine._shot. Keep
        # all four guide bars, which are off-axis and share the same mesh.
        if all(.849<points[k][0]<1.351 and
               math.hypot(points[k][1],points[k][2]-1.2225)<.065 for k in indices):
            removed+=1
            continue
        faces.append(n); kept.extend(indices)
    if removed:
        mesh.GetFaceVertexCountsAttr().Set(faces); mesh.GetFaceVertexIndicesAttr().Set(kept)
    return removed


def author_visuals(stage,shot_asset):
    """Keep all visual prims separate from the PhysX bodies for standalone replay."""
    looks={n:ExistingFinish(stage,n) for n in ("Casting","CastIron","Rails","Steel","Alloy","Hose","Brass","Graphite","Petrol","Fastener")}
    UsdGeom.Xform.Define(stage,VIS)
    _strip_static_ram(stage)
    a=Parts(stage,VIS+"/PlungerTravel",looks)
    z=1.2225
    # The head travels invisibly inside the sleeve. Its polished shank and collar
    # between the loading sleeve and the shot-end cylinder are exposed to the aisle.
    a.rod((.608,0,z),(1.625,0,z),.0295,"Rails",32)
    a.profile((.61,0,z),(.682,0,z),[(0,.028),(.14,.030),(.83,.030),(1,.028)],"Brass",24)
    a.profile((1.064,0,z),(1.125,0,z),[(0,.046),(.10,.054),(.87,.054),(1,.046)],"Casting",24)
    a.rod((1.110,0,z),(1.117,0,z),.056,"Brass",24)
    a.finish(); UsdGeom.Xformable(stage.GetPrimAtPath(VIS+"/PlungerTravel")).AddTranslateOp()
    # Move the real pins AND ejector plates in their native CAD coordinate system.
    cache=UsdGeom.XformCache()
    pins=0
    for prim in Usd.PrimRange(stage.GetPrimAtPath(MOVING)):
        if prim.GetName()=="tn__Trackhousingspikepart_wLDJ":
            UsdGeom.Imageable(prim).CreateVisibilityAttr().Set(UsdGeom.Tokens.invisible)
        if any(part in prim.GetName() for part in EJECTOR_IDS):
            direction=cache.GetLocalToWorldTransform(prim).GetInverse().TransformDir(Gf.Vec3d(1,0,0))
            prim.CreateAttribute("process:ejectionDirectionPerMeter",Sdf.ValueTypeNames.Double3,True).Set(direction)
            xf=UsdGeom.Xformable(prim)
            xf.AddTranslateOp(UsdGeom.XformOp.PrecisionDouble,"ejectStroke").Set(Gf.Vec3d(0))
            pins+=1
    if pins<5:
        raise RuntimeError("The imported CAD ejector equipment could not be identified")
    root=UsdGeom.Xform.Define(stage,VIS+"/Shot")
    root.AddTranslateOp().Set(Gf.Vec3d(0,0,1.35)); root.AddOrientOp(UsdGeom.XformOp.PrecisionDouble).Set(Gf.Quatd(1))
    root.CreateVisibilityAttr().Set(UsdGeom.Tokens.invisible)
    source=Usd.Stage.Open(str(Path(shot_asset).resolve()))
    layer=stage.GetRootLayer().realPath
    if layer:
        import os
        asset_path=os.path.relpath(Path(shot_asset).resolve(),Path(layer).parent).replace(os.sep,"/")
    else:
        asset_path=str(Path(shot_asset).resolve())
    for name in ("Casting","Runner"):
        if source.GetPrimAtPath("/Shot/"+name):
            stage.OverridePrim(VIS+"/Shot/"+name).GetReferences().AddReference(asset_path,"/Shot/"+name)
    p=Parts(stage,VIS+"/ReceivingPan",looks)
    x,y,z=PAN_CENTER; sx,sy,sz=PAN_SIZE
    p.box((x,y,z),(sx,sy,sz),"Steel",.006)
    for side in (-1,1):
        p.box((x,y+side*sy*.5,z+.017),(sx,.011,.035),"Alloy",.003)
    p.box((x+sx*.5,y,z+.017),(.014,sy,.036),"Alloy",.003)
    p.box((x-sx*.5,y,z+.017),(.014,sy,.036),"Alloy",.003)
    for xx in (x-.22,x+.22):
        p.box((xx,y,.742),(.055,.48,.020),"CastIron",.003)
    p.finish()


class VisualPose:
    def __init__(self,stage):
        self.stage=stage
        self.pins=[]
        for p in Usd.PrimRange(stage.GetPrimAtPath(MOVING)):
            v=p.GetAttribute("process:ejectionDirectionPerMeter")
            if v:
                self.pins.append((p.GetAttribute("xformOp:translate:ejectStroke"),v.Get()))
        self.ram=stage.GetPrimAtPath(VIS+"/PlungerTravel").GetAttribute("xformOp:translate")
        shot=stage.GetPrimAtPath(VIS+"/Shot")
        self.t=shot.GetAttribute("xformOp:translate"); self.q=shot.GetAttribute("xformOp:orient")
        self.visible=shot.GetAttribute("visibility")

    def apply(self,state,time=None):
        when=Usd.TimeCode.Default() if time is None else Usd.TimeCode(time)
        set_machine_opening(self.stage,max(0.,min(.62,state["clamp_m"])),when)
        self.ram.Set(Gf.Vec3d(-state["plunger_m"],0,0),when)
        for attr,v in self.pins:
            attr.Set(v*state["ejector_m"],when)
        self.t.Set(Gf.Vec3d(*state["part_position_m"]),when)
        x,y,z,w=state["part_orientation_xyzw"]
        self.q.Set(Gf.Quatd(w,Gf.Vec3d(x,y,z)),when)
        self.visible.Set(UsdGeom.Tokens.inherited if state["part_ready"] else UsdGeom.Tokens.invisible,when)


def apply_pose(stage,state,time=None):
    VisualPose(stage).apply(state,time)
