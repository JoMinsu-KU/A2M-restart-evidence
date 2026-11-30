"""Author geometric sensor mounts, tracing each instrument to a real simulated process tap."""
from pxr import Gf,Sdf,Usd,UsdGeom

from process.adapt_plant import RETIME_LAYOUTS, channels
from scene.reconfig_rig import ORIGINS


PORTS = {"HeaderSupply":(-.67,0.,.57),"AuxOutlet":(-.15,0.,.57),
         "AuxCoil":(-.25,-.02,.55),"SpareCoil":(-.25,.14,.55),"BController":(.035,.08,.8)}


def attr(prim,key,typ,value):
    prim.CreateAttribute(key,typ).Set(value)


def tube(stage,path,a,b,radius,color):
    a,b = Gf.Vec3d(*a),Gf.Vec3d(*b)
    item = UsdGeom.Cylinder.Define(stage,path)
    item.CreateRadiusAttr(radius)
    item.CreateHeightAttr((b-a).GetLength())
    item.AddTranslateOp().Set((a+b)/2)
    item.AddOrientOp(UsdGeom.XformOp.PrecisionDouble).Set(Gf.Rotation(Gf.Vec3d(0,0,1),(b-a).GetNormalized()).GetQuat())
    item.CreateDisplayColorAttr([color])
    return item


def author_instruments(stage,layout):
    # Pipe segments physically meet at the load split. Their taps are also the measurement provenance.
    supply = PORTS["HeaderSupply"]
    tee = (-.42,0.,.57)
    aux = PORTS["AuxOutlet"]
    blue = (.032,.32,.50)
    tube(stage,"/World/Pipework/ReceiverOutlet",(-.78,0,.57),tee,.016,blue)
    tube(stage,"/World/Pipework/AirToA",tee,aux,.011,blue)
    tube(stage,"/World/Pipework/AirToB",tee,(-.42,.10,.57),.011,blue)
    tube(stage,"/World/Pipework/AirToCylinder",(-.42,.10,.57),(.0,.10,.8),.011,blue)
    for key,xyz in PORTS.items():
        p = UsdGeom.Xform.Define(stage,"/World/Ports/"+key)
        p.AddTranslateOp().Set(xyz)
    for key,serial,target,field,unit,quantum in channels(layout):
        p = UsdGeom.Xform.Define(stage,"/World/Metrology/"+key)
        component = target.rsplit("/",1)[-1]
        xyz = PORTS[component] if component in PORTS else ORIGINS[component]
        p.AddTranslateOp().Set(xyz)
        prim = p.GetPrim()
        prim.CreateRelationship("metrology:installedAt").SetTargets([target])
        attr(prim,"metrology:serial",Sdf.ValueTypeNames.String,serial)
        attr(prim,"metrology:field",Sdf.ValueTypeNames.Token,field)
        attr(prim,"metrology:unit",Sdf.ValueTypeNames.String,unit)
        attr(prim,"metrology:quantum",Sdf.ValueTypeNames.Double,quantum)
        if key=="QA27":
            tube(stage,str(prim.GetPath())+"/InlineBody",(-.035,0,0),(.035,0,0),.023,(.51,.39,.09))
            tube(stage,str(prim.GetPath())+"/Neck",(0,0,0),(0,0,.04),.009,(.43,.47,.5))
        box=UsdGeom.Cube.Define(stage,str(prim.GetPath())+"/InstrumentHead")
        box.CreateSizeAttr(1.)
        box.AddTranslateOp().Set((0,0,.05 if key=="QA27" else .018))
        box.AddScaleOp().Set((.061,.027,.033) if key=="QA27" else (.022,.011,.019))
        box.CreateDisplayColorAttr([(.06,.40,.37) if key=="QA27" else (.58,.32,.05)])
    command = UsdGeom.Xform.Define(stage,"/World/Controllers/IsolationInterlock").GetPrim()
    attr(command,"control:allowAuxRetime",Sdf.ValueTypeNames.Bool,layout in RETIME_LAYOUTS)
    stage.GetRootLayer().Save()


def survey(stage):
    cache = UsdGeom.XformCache(Usd.TimeCode.Default())
    out={}
    for p in stage.GetPrimAtPath("/World/Metrology").GetChildren():
        target, = p.GetRelationship("metrology:installedAt").GetTargets()
        actual = stage.GetPrimAtPath(target)
        if not actual:
            raise ValueError("Unresolved instrument mounting")
        def pos(item):
            return [round(v,6) for v in cache.GetLocalToWorldTransform(item).ExtractTranslation()]
        field=p.GetAttribute("metrology:field").Get()
        out[field]={"prim":str(p.GetPath()),"serial":p.GetAttribute("metrology:serial").Get(),
                    "physical_port":str(target),"world_position_m":pos(p),"target_position_m":pos(actual),
                    "unit":p.GetAttribute("metrology:unit").Get(),"quantum":p.GetAttribute("metrology:quantum").Get()}
        if any(abs(a-b)>.00001 for a,b in zip(pos(p),pos(actual))):
            raise ValueError("Transducer was modeled away from its physical port")
    return out
