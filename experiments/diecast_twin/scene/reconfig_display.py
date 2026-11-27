"""Replay measured valve travel, proof-block travel and jaw motion on the existing HPDC shop."""
import os
from pathlib import Path

from PIL import Image,ImageDraw,ImageFont
from pxr import Gf,Sdf,Usd,UsdGeom,UsdShade

from scene.meshlib import Finish


ROOT=Path(__file__).resolve().parents[1]
BASE="/World/Commissioning"
WIDTH=.018


def compose(dest,records,original):
    stage=Usd.Stage.CreateNew(str(dest))
    source=ROOT/"evidence/line-utilities/normal/cell.usda"
    relative=Path(os.path.relpath(source,dest.parent)).as_posix()
    stage.GetRootLayer().subLayerPaths=[relative]
    stage.SetDefaultPrim(stage.GetPrimAtPath("/World"))
    stage.SetStartTimeCode(0)
    stage.SetEndTimeCode(len(records)-1)
    stage.SetTimeCodesPerSecond(20)
    stage.SetFramesPerSecond(20)
    for name in ("Left","Right","TestBlock","Cylinder","Rail","BlockSupport","BlockBracket"):
        stage.OverridePrim("/World/Test/LineB/"+name).SetActive(False)
    palette={}
    for name,rgb,metal,rough in (("Silver",(157,169,168),.78,.30),("Brass",(185,145,75),.70,.32),
        ("Blue",(30,121,167),.37,.39),("Guide",(73,89,98),.60,.34),("Black",(45,54,58),.38,.39),
        ("Orange",(224,145,62),.34,.38),("Red",(191,76,65),.27,.37),("Cream",(210,218,210),.27,.48)):
        palette[name]=Finish(stage,BASE+"/Looks",name,rgb,metal,rough).material
    def box(path,c,size,look):
        item=UsdGeom.Cube.Define(stage,path)
        item.CreateSizeAttr(1.)
        item.AddTranslateOp().Set(c)
        item.AddScaleOp().Set(size)
        UsdShade.MaterialBindingAPI.Apply(item.GetPrim()).Bind(palette[look])
        return item
    def rod(path,a,b,r,look):
        a,b=Gf.Vec3d(*a),Gf.Vec3d(*b)
        item=UsdGeom.Cylinder.Define(stage,path)
        item.CreateRadiusAttr(r)
        item.CreateHeightAttr((b-a).GetLength())
        item.AddTranslateOp().Set((a+b)*.5)
        item.AddOrientOp(UsdGeom.XformOp.PrecisionDouble).Set(Gf.Rotation(Gf.Vec3d(0,0,1),(b-a).GetNormalized()).GetQuat())
        UsdShade.MaterialBindingAPI.Apply(item.GetPrim()).Bind(palette[look])
    def label(path,xy,text,look):
        image=Image.new("RGB",(660,165),look)
        pen=ImageDraw.Draw(image)
        font=ImageFont.truetype("C:/Windows/Fonts/bahnschrift.ttf",104)
        pen.text((330,83),text,font=font,fill="#f2f3ee",anchor="mm")
        fn=dest.parent/(path.rsplit("/",1)[-1]+".png")
        image.save(fn)
        name=path.rsplit("/",1)[-1]
        material=Finish(stage,BASE+"/Looks","Plate"+name,(220,220,220),.03,.70,texture=fn).material
        x,y,z=xy
        w,h=.245,.061
        obj=UsdGeom.Mesh.Define(stage,path)
        obj.CreatePointsAttr([(x-w/2,y,z-h/2),(x+w/2,y,z-h/2),(x+w/2,y,z+h/2),(x-w/2,y,z+h/2)])
        obj.CreateFaceVertexCountsAttr([4])
        obj.CreateFaceVertexIndicesAttr([0,1,2,3])
        obj.CreateSubdivisionSchemeAttr("none")
        UsdGeom.PrimvarsAPI(obj).CreatePrimvar("st",Sdf.ValueTypeNames.TexCoord2fArray,"vertex").Set([(0,0),(1,0),(1,1),(0,1)])
        UsdShade.MaterialBindingAPI.Apply(obj.GetPrim()).Bind(material)

    bank=BASE+"/AirTest"
    anchor=UsdGeom.Xform.Define(stage,bank)
    anchor.AddTranslateOp().Set((-2.53,-2.00,0))
    box(bank+"/Base",(0,0,.065),(.90,.46,.12),"Black")
    for idx,xx in enumerate((-.28,.28)):
        rod(bank+f"/Post{idx}",(xx,0,.10),(xx,0,.86),.033,"Silver")
    box(bank+"/Table",(0,0,.89),(.95,.44,.075),"Guide")
    # Hydraulic side connects the left valve to the test outlet. The right device
    # has blanking plugs on both ports and retains its independent electrical cable.
    rod(bank+"/HeaderTap",(-.72,.78,1.75),(-.53,.78,1.75),.017,"Blue")
    rod(bank+"/HeaderDrop",(-.53,.78,1.75),(-.53,.78,.61),.015,"Blue")
    rod(bank+"/HeaderToStand",(-.53,.78,.61),(-.53,.07,.61),.015,"Blue")
    rod(bank+"/SupplyRiser",(-.53,.07,.12),(-.53,.07,.993),.014,"Blue")
    rod(bank+"/ActiveInlet",(-.53,.07,.993),(-.35,.07,.993),.014,"Blue")
    rod(bank+"/ActiveOutlet",(-.135,.08,.99),(-.135,.28,.99),.012,"Blue")
    rod(bank+"/MeterTube",(-.135,.28,.99),(-.135,.28,1.25),.019,"Brass")
    box(bank+"/QA27",(-.135,.28,1.20),(.15,.09,.12),"Silver")
    label(bank+"/FlowLabel",(-.135,.230,1.20),"QA-27","#39515c")
    rod(bank+"/Nozzle",(-.135,.28,1.25),(-.02,.28,1.25),.009,"Brass")
    box(bank+"/IoTerminal",(0,.18,.93),(.62,.065,.061),"Guide")
    drives={}
    for key,x,serial in (("active",-.24,"VA-17" if original else "VA-41"),
                         ("spare",.25,"VA-41" if original else "VA-17")):
        path=bank+"/"+key
        node=UsdGeom.Xform.Define(stage,path)
        node.AddTranslateOp().Set((x,0,.0))
        box(path+"/Manifold",(0,.035,.990),(.26,.16,.132),"Silver")
        box(path+"/Coil",(0,.045,1.092),(.095,.105,.085),"Black")
        rod(path+"/Magnet",(0,.045,1.13),(0,.045,1.168),.030,"Orange")
        box(path+"/Face",(0,-.055,.978),(.25,.018,.071),"Guide")
        label(path+"/Tag"+key,(0,-.067,.978),serial,"#145758" if key=="active" else "#63594b")
        for i,xx in enumerate((-.110,.110)):
            rod(path+f"/Bolt{i}",(xx,-.047,1.022),(xx,-.054,1.022),.008,"Black")
        rod(path+"/Guide",(.047,-.025,1.08),(.174,-.025,1.08),.010,"Black")
        moving=UsdGeom.Xform.Define(stage,path+"/Stem")
        drives[key]=moving.AddTranslateOp()
        rod(path+"/Stem/Rod",(.063,-.025,1.08),(.140,-.025,1.08),.007,"Brass")
        rod(path+"/Stem/Indicator",(.125,-.025,1.08),(.143,-.025,1.08),.022,"Orange")
        rod(path+"/ElectricalLead",(0,.055,1.15),(0,.17,1.15),.006,"Orange")
        rod(path+"/ElectricalDrop",(0,.17,1.15),(0,.17,.92),.006,"Orange")
        if key=="spare":
            for i,sign in enumerate((-1,1)):
                rod(path+f"/Blank{i}",(.13*sign,.06,.992),(.146*sign,.06,.992),.025,"Red")
        prim=node.GetPrim()
        prim.CreateAttribute("instrument:serial",Sdf.ValueTypeNames.String).Set(serial)
        prim.CreateAttribute("assembly:pneumaticOutlet",Sdf.ValueTypeNames.String).Set("QA-27" if key=="active" else "BLANKED")

    grip=BASE+"/LoadStation"
    fixture=UsdGeom.Xform.Define(stage,grip)
    fixture.AddTranslateOp().Set((3.25,-1.82,0))
    box(grip+"/Housing",(0,.01,.98),(.41,.20,.105),"Silver")
    box(grip+"/Guide",(0,0,1.049),(.40,.088,.027),"Black")
    box(grip+"/Stop",(.148,0,1.107),(.033,.09,.094),"Guide")
    rod(grip+"/SpringCover",(.07,.0,1.14),(.136,.0,1.14),.022,"Blue")
    label(grip+"/LoadLabel",(0,-.095,.979),"GF-24","#264d5d")
    for name,x,tint in (("jaw",-.049,"Orange"),("proof",.006,"Brass")):
        obj=UsdGeom.Xform.Define(stage,grip+"/"+name)
        drives[name]=obj.AddTranslateOp()
        box(grip+"/"+name+"/Face",(x,0,1.14),(.045,.050,.060),tint)
        box(grip+"/"+name+"/Carrier",(x,.012,1.083),(.039,.065,.063),"Black")
    recorded_prim=stage.GetPrimAtPath(BASE)
    sensed={k:recorded_prim.CreateAttribute("capture:"+k,Sdf.ValueTypeNames.Double)
            for k in ("header_bar","aux_nl_min","aux_spool","spare_spool","loadcell_n","contact_force_n","grip_bar","blow_nl_min")}
    for i,row in enumerate(records):
        when=Usd.TimeCode(i)
        for key,op in drives.items():
            field={"active":"aux_stroke_m","spare":"spare_stroke_m","jaw":"jaw_m","proof":"proof_compression_m"}[key]
            op.Set((row[field],0.,0.),when)
        for key,attribute in sensed.items():
            attribute.Set(float(row[key]),when)
        # Replace the original proof-film vane motion with this trial's A-nozzle stream.
        vane=stage.GetPrimAtPath("/World/Test/LineA/FlowTestVane").GetAttribute("xformOp:rotateY")
        vane.Set(-42*(row["blow_nl_min"]/115.)**2,when)
    stage.GetRootLayer().Save()
    return stage
