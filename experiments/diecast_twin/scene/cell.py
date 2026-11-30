"""Compose the HPDC cell and map the simulated instruments to their USD prims."""
from pathlib import Path
from pxr import Gf, Sdf, Usd, UsdGeom, UsdLux, UsdPhysics

BASE = Path(__file__).resolve().parents[1]
CAMERAS = {
    "Overview": ((-4.35,-6.95,3.13),(-.03,0,1.17),34),
    "Tooling": ((-1.18,-1.93,2.07),(-.04,.0,1.39),38),
    "Cooling": ((.13,-3.12,1.79),(1.18,-1.12,1.08),44),
    "Operator": ((3.7,-6.6,2.46),(.32,-.12,1.21),31),
}
SENSORS = {"C01":"/World/Cooling/C01/Flowmeter","C02":"/World/Cooling/C02/Flowmeter"}


def look(prim, eye, target):
    transform = Gf.Matrix4d().SetLookAt(Gf.Vec3d(*eye),Gf.Vec3d(*target),Gf.Vec3d(0,0,1)).GetInverse()
    UsdGeom.Xformable(prim).AddTransformOp().Set(transform)


def attr(prim,key,kind,value,when=Usd.TimeCode.Default()):
    target=prim.GetAttribute(key)
    if not target:
        target=prim.CreateAttribute(key,kind,custom=True)
    target.Set(value,when)
    return target


def light(stage,name,eye,focus,span,intensity,temperature):
    rect=UsdLux.RectLight.Define(stage,"/World/Lights/"+name)
    rect.CreateWidthAttr(span[0]);rect.CreateHeightAttr(span[1]);rect.CreateIntensityAttr(intensity)
    rect.CreateExposureAttr(2.6)
    rect.CreateEnableColorTemperatureAttr(True);rect.CreateColorTemperatureAttr(temperature)
    look(rect.GetPrim(),eye,focus)


def lighting(stage):
    # Area sources reproduce broad overhead shop fixtures and daylight from the aisle.
    dome=UsdLux.DomeLight.Define(stage,"/World/Lights/Ambient")
    dome.CreateIntensityAttr(570);dome.CreateColorAttr((.86,.91,1.))
    for spec in [
        ("AisleSoftbox",(-2,-3.1,5.4),(0,0,.8),(5.0,1.5),1100,5400),
        ("BackRow",(-.8,3.1,5.1),(0,0,1),(5.2,1.2),1450,4600),
        ("ToolLight",(.4,-1.2,3.55),(-.16,0,1.35),(1.8,.45),460,5000),
        ("EndRow",(4,-1.5,4.75),(1,0,1.1),(2.2,1.1),700,5500),
        ("WestDoor",(-5,1.2,3.4),(-1,0,1.4),(2.2,3.0),550,6500),
        ("EastBay",(3.3,-4,2.8),(0,0,1.2),(3.3,2.8),1100,5400),
        ("AisleBounce",(-1.9,-4.1,2.3),(0,0,1.45),(4.2,2.1),720,5800),
    ]:
        light(stage,*spec)


def build(destination):
    import os
    import uuid
    from scene.machine import build_machine, set_machine_opening
    from scene.cooling_station import build_cooling
    target=Path(destination).resolve()
    if target.parent != BASE:
        raise ValueError("Place the root layer alongside assets/ so its references remain portable.")
    source=BASE/"assets/mold/mold.usdc"
    if not source.exists():
        raise FileNotFoundError(source)
    temporary=target.with_name(".cell-"+uuid.uuid4().hex+target.suffix)
    stage=Usd.Stage.CreateNew(str(temporary))
    UsdGeom.SetStageMetersPerUnit(stage,1.0)
    UsdGeom.SetStageUpAxis(stage,UsdGeom.Tokens.z)
    world=UsdGeom.Xform.Define(stage,"/World")
    stage.SetDefaultPrim(world.GetPrim())
    scene=UsdPhysics.Scene.Define(stage,"/World/Physics")
    scene.CreateGravityDirectionAttr((0,0,-1));scene.CreateGravityMagnitudeAttr(9.81)
    build_machine(stage,fixed_depth=.1702,moving_depth=.3102)
    for primpath,sourcepath in [("/World/Machine/FixedDie","/Mold/Fixed"),("/World/Machine/MovingAssembly/MovingDie","/Mold/Moving")]:
        # Parent poses are independent of the imported tool's authored local transforms.
        loc=UsdGeom.Xform.Define(stage,primpath)
        loc.AddTranslateOp().Set((0,0,1.35))
        geometry=stage.OverridePrim(primpath+"/Tool")
        geometry.GetReferences().AddReference("./assets/mold/mold.usdc",sourcepath)
    # The purchased-free CAD design includes one positive casting for display.
    # The actual cold mold must be empty until the process solver forms a shot.
    design_part=stage.GetPrimAtPath("/World/Machine/MovingAssembly/MovingDie/Tool/CADmm/Default_54/tn__Trackhousingspikepart_wLDJ")
    if not design_part: raise RuntimeError("Expected positive casting in the CAD assembly")
    UsdGeom.Imageable(design_part).CreateVisibilityAttr("invisible")
    set_machine_opening(stage,.46,Usd.TimeCode.Default())
    build_cooling(stage,BASE/"assets/station",die_face_y=-.350,die_port_x=.058)
    lighting(stage)
    for name,(eye,center,lens) in CAMERAS.items():
        c=UsdGeom.Camera.Define(stage,"/World/Cameras/"+name)
        c.CreateFocalLengthAttr(lens);c.CreateHorizontalApertureAttr(36);c.CreateVerticalApertureAttr(20.25)
        c.CreateClippingRangeAttr((.025,160));look(c.GetPrim(),eye,center)
    for name,p in SENSORS.items():
        a=stage.GetPrimAtPath(p)
        attr(a,"a2m:circuit",Sdf.ValueTypeNames.String,name)
        attr(a,"a2m:sensorId",Sdf.ValueTypeNames.String,"FT_"+name)
        attr(a,"a2m:unitFlow",Sdf.ValueTypeNames.String,"L/min")
    d=stage.GetRootLayer().customLayerData
    d["cameraSettings"]={"boundCamera":"/World/Cameras/Overview"}
    d["a2mScope"]="Simulated supervised maintenance and circulation tests. No physical command interface."
    stage.GetRootLayer().customLayerData=d
    stage.SetStartTimeCode(0);stage.SetEndTimeCode(384);stage.SetTimeCodesPerSecond(24)
    stage.GetRootLayer().Save()
    del stage
    os.replace(temporary,target)
    return target


def update_instruments(stage,frame,when=Usd.TimeCode.Default()):
    """Publish source samples and their quality independently from PLC or agent decisions."""
    for channel,p in SENSORS.items():
        a=stage.GetPrimAtPath(p); sample=frame["circuits"][channel]
        for key,tag in [("flow_lpm","flowLpm"),("inlet_c","inletC"),("outlet_c","outletC")]:
            value=sample[key]
            attr(a,"telemetry:"+tag,Sdf.ValueTypeNames.Double,float(value) if value is not None else -1.,when)
        attr(a,"telemetry:valid",Sdf.ValueTypeNames.Bool,sample["sensor_valid"],when)
        attr(a,"telemetry:observedAt",Sdf.ValueTypeNames.String,sample["observed_at"] or "",when)
        text=(f'{sample["flow_lpm"]:.2f}'.replace(".","") if sample["sensor_valid"] and sample["flow_lpm"] is not None else "---")
        digits={"0":"012345","1":"12","2":"01643","3":"01623","4":"5612","5":"05623","6":"054632","7":"012","8":"0123456","9":"501263","-":"6"}
        for i,value in enumerate(text[:3]):
            for j in range(7):
                lamp=stage.GetPrimAtPath(f"/World/Cooling/{channel}/LCD/D{i}/S{j}")
                if lamp:
                    UsdGeom.Imageable(lamp).GetVisibilityAttr().Set("inherited" if str(j) in digits[value] else "invisible",when)
    wo=stage.GetPrimAtPath("/World/Cooling")
    attr(wo,"telemetry:phase",Sdf.ValueTypeNames.String,frame["phase"],when)
    attr(wo,"telemetry:workOrderComplete",Sdf.ValueTypeNames.Bool,frame["maintenance_complete"],when)
    attr(wo,"telemetry:chillerOK",Sdf.ValueTypeNames.Bool,frame["chiller_ok"],when)


def sample_scene(stage,when=Usd.TimeCode.Default()):
    result={}
    for channel,path in SENSORS.items():
        prim=stage.GetPrimAtPath(path)
        read=lambda n: prim.GetAttribute("telemetry:"+n).Get(when)
        stamp=read("observedAt")
        result[channel]={"observed_at":stamp or None,"sensor_valid":read("valid"),
                         "flow_lpm":read("flowLpm") if stamp else None,
                         "inlet_c":read("inletC") if stamp else None,
                         "outlet_c":read("outletC") if stamp else None}
    return result


if __name__=="__main__":
    print(build(BASE/"cell.usda"))
