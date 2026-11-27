"""Compose two existing presses, common air receiver, and the two proof fixtures."""
import os
from pathlib import Path

from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade

from control.cooling import PAPER, TARGET, timestamp
from control.line_aas import environment, read_graph
from process.line_physics import LINES, SAMPLE_HZ
from scene.cell import attr, lighting, update_instruments
from scene.meshlib import Finish


ROOT = Path(__file__).resolve().parents[1]
X = {"A": -3.25, "B": 3.25}
USD_CIRCUITS = {"A":TARGET, "B":"C01"}
DATA_TYPES = {"profile": "String", "valve_open": "Bool", "flow_lpm": "Double",
              "outlet_c": "Double", "die_c": "Double", "loaded": "Bool",
              "air_bar": "Double", "grip_force_n": "Double", "blow_nl_min": "Double",
              "meter_serial": "String"}
FIXTURES = "/World/Test"


def fixture(line):
    return f"{FIXTURES}/Line{line}"


class PressView:
    def __init__(self, stage, line):
        self.stage = stage
        self.path = f"/World/Line{line}"

    def GetPrimAtPath(self, path):
        return self.stage.GetPrimAtPath(self.path + path.removeprefix("/World"))


def port_crosswalk(samples):
    aas_lines = read_graph(environment())["lines"]
    return {line:{"aas_port":aas_lines[line]["cooling_port"], "usd_circuit":circuit,
                  "usd_sensor":f"/World/Line{line}/Cooling/{circuit}/Flowmeter",
                  "serial":samples[0]["lines"][line]["meter_serial"]}
            for line,circuit in USD_CIRCUITS.items()}


def mount_nameplates(stage, destination, line, binding):
    """Use engraved ID plates in the two-line rig. Flow is displayed in the synchronized capture panel."""
    from PIL import Image, ImageDraw, ImageFont
    base = f"/World/Line{line}/Cooling"
    for number in (1, 2):
        port = f"C{number:02d}"
        monitored = port == binding["usd_circuit"]
        # Disable the entire inherited seven-segment instrument, including the decimal and backing.
        # Per-segment animation from the original single-cell replay should never be composited here.
        stage.OverridePrim(f"{base}/{port}/LCD").SetActive(False)
        stage.OverridePrim(f"{base}/Labels/{port}").SetActive(False)
        name = f"{line}_{port}"
        filename = destination.parent / f"plate_{name}.png"
        image = Image.new("RGB", (360, 448), "#163840" if monitored else "#464e51")
        draw = ImageDraw.Draw(image)
        font_path = Path(os.environ.get("WINDIR","C:/Windows"))/"Fonts"/"bahnschrift.ttf"
        draw.rectangle((0,0,359,13), fill="#74d9c9" if monitored else "#b0b6b5")
        def text_at(y, text, size, color):
            draw.text((18,y),text,fill=color,font=ImageFont.truetype(str(font_path),size),anchor="lt")
        text_at(30, "LINE "+line+"  /  "+port,42,"#bad8d9")
        if monitored:
            text_at(95,binding["aas_port"],94,"#fafcf8")
        draw.line((18,213,339,213),fill="#8aa7a7",width=3)
        if monitored:
            text_at(235, "SERIAL",39,"#bad8d9")
            text_at(296,binding["serial"],86,"#fafcf8")
        else:
            text_at(255, "SPARE",67,"#eaedeb")
        image.save(filename)
        mat = Finish(stage, FIXTURES+"/Looks","Nameplate_"+name,(207,218,217),.01,.74,texture=filename).material
        mesh = UsdGeom.Mesh.Define(stage,f"{base}/Nameplates/{port}")
        x = .64 + (number-1)*.20
        y, z, w, h = -1.289, 1.207, .100, .130
        mesh.CreatePointsAttr([(x-w/2,y,z-h/2),(x+w/2,y,z-h/2),
                               (x+w/2,y,z+h/2),(x-w/2,y,z+h/2)])
        mesh.CreateFaceVertexCountsAttr([4])
        mesh.CreateFaceVertexIndicesAttr([0,1,2,3])
        mesh.CreateSubdivisionSchemeAttr("none")
        UsdGeom.PrimvarsAPI(mesh).CreatePrimvar("st",Sdf.ValueTypeNames.TexCoord2fArray,"vertex").Set(
            [(0,0),(1,0),(1,1),(0,1)])
        UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(mat)


def build(destination, samples):
    stage = Usd.Stage.CreateNew(str(destination))
    stage.SetDefaultPrim(UsdGeom.Xform.Define(stage, "/World").GetPrim())
    stage.SetStartTimeCode(0)
    stage.SetEndTimeCode(len(samples) - 1)
    stage.SetTimeCodesPerSecond(SAMPLE_HZ)
    stage.SetFramesPerSecond(SAMPLE_HZ)
    UsdGeom.SetStageMetersPerUnit(stage, 1.)
    UsdGeom.SetStageUpAxis(stage, "Z")
    ref = Path(os.path.relpath(ROOT / "cell.usda", destination.parent)).as_posix()
    for name in ("Shop", "LineA", "LineB"):
        base = f"/World/{name}"
        xf = UsdGeom.Xform.Define(stage, base)
        xf.GetPrim().GetReferences().AddReference(ref, "/World")
        unused = ["Physics", "Lights", "Cameras"]
        if name == "Shop":
            unused.extend(("Machine", "Cooling", "Foundry/Safeguards", "Foundry/CoveredHoldingFurnace"))
        else:
            unused.append("Foundry")
            xf.AddTranslateOp().Set((X[name[-1]], 0, 0))
        for child in unused:
            stage.OverridePrim(base + "/" + child).SetActive(False)
    lighting(stage)
    UsdGeom.Scope.Define(stage, FIXTURES + "/Looks")
    palette = {key: Finish(stage, FIXTURES + "/Looks", key, rgb, metal, rough).material
               for key, rgb, metal, rough in [("Tank", (47,100,141), .56,.35), ("Steel",(157,163,160),.78,.30),
                   ("Black",(45,50,53),.30,.44), ("Brass",(185,147,78),.72,.3),
                   ("Blue",(42,137,183),.25,.40), ("Orange",(225,144,58),.45,.36),
                   ("White",(211,216,213),.18,.49)]}

    def box(path, center, size, material):
        item = UsdGeom.Cube.Define(stage, path)
        item.CreateSizeAttr(1.)
        item.AddTranslateOp().Set(center)
        item.AddScaleOp().Set(size)
        UsdShade.MaterialBindingAPI.Apply(item.GetPrim()).Bind(palette[material])
        return item

    def tube(path, a, b, radius, material):
        a, b = Gf.Vec3d(*a), Gf.Vec3d(*b)
        delta = b - a
        item = UsdGeom.Cylinder.Define(stage, path)
        item.CreateRadiusAttr(radius)
        item.CreateHeightAttr(delta.GetLength())
        item.AddTranslateOp().Set((a + b) / 2)
        item.AddOrientOp(UsdGeom.XformOp.PrecisionDouble).Set(
            Gf.Rotation(Gf.Vec3d(0, 0, 1), delta.GetNormalized()).GetQuat())
        UsdShade.MaterialBindingAPI.Apply(item.GetPrim()).Bind(palette[material])
        return item

    header = FIXTURES + "/Header"
    UsdGeom.Xform.Define(stage, header)
    # Receiver symbol explicitly represents the manifold, not the matched IBM compressor.
    for xx in (-.20, .20):
        box(header + ("/LeftFoot" if xx < 0 else "/RightFoot"), (xx,-1.22,.12),(.12,.28,.24),"Black")
    tube(header+"/Receiver",(0,-1.22,.21),(0,-1.22,1.46),.28,"Tank")
    for idx, z in enumerate((.30, 1.39)):
        tube(header+f"/Ring{idx}",(0,-1.22,z-.02),(0,-1.22,z+.02),.29,"Steel")
    tube(header+"/Upright",(0,-1.22,1.46),(0,-1.22,1.76),.038,"Brass")
    tube(header+"/CommonAirRail",(X["A"],-1.22,1.75),(X["B"],-1.22,1.75),.030,"Blue")
    drives = {}
    for line in LINES:
        path = fixture(line)
        part = UsdGeom.Xform.Define(stage, path)
        xx = X[line]
        part.AddTranslateOp().Set((xx,-1.82,0))
        tube(path+"/AirDrop",(0,.60,1.75),(0,.60,1.04),.022,"Blue")
        tube(path+"/Feed",(0,.60,1.04),(0,.0,1.04),.019,"Blue")
        box(path+"/Foot",(0,0,.06),(.62,.40,.12),"Black")
        tube(path+"/Pedestal",(0,0,.1),(0,0,.86),.06,"Steel")
        box(path+"/Platform",(0,0,.89),(.67,.40,.07),"Black")
        box(path+"/Regulator",(-.23,.02,.99),(.13,.14,.14),"Brass")
        # One meter-scale proof fixture per line, visible against the reused real-scale press.
        if samples[0]["lines"][line]["profile"] == "continuous":
            tube(path+"/NozzleBase",(-.20,0,1.04),(-.05,0,1.04),.048,"Steel")
            tube(path+"/BlowNozzle",(-.05,0,1.04),(.04,0,1.04),.021,"Brass")
            hinge = UsdGeom.Xform.Define(stage,path+"/FlowTestVane")
            hinge.AddTranslateOp().Set((.20,0,1.15))
            drives[line] = hinge.AddRotateYOp()
            box(path+"/FlowTestVane/Plate",(0,0,-.10),(.016,.12,.20),"Orange")
            for i, y in enumerate((-.095,.095)):
                tube(path+f"/VanePost{i}",(.20,y,.92),(.20,y,1.15),.014,"Steel")
            tube(path+"/Pivot",(.20,-.12,1.15),(.20,.12,1.15),.018,"Black")
        else:
            box(path+"/Cylinder",(0,0,1.00),(.48,.22,.14),"Steel")
            box(path+"/Rail",(0,-.07,1.08),(.40,.06,.036),"Black")
            box(path+"/TestBlock",(0,0,1.17),(.125,.10,.13),"Brass")
            tube(path+"/BlockSupport",(0,.12,.92),(0,.12,1.17),.025,"Black")
            box(path+"/BlockBracket",(0,.076,1.16),(.06,.10,.042),"Black")
            drives[line] = []
            for side in (-1,1):
                jaw_path = path+("/Left" if side < 0 else "/Right")
                jaw = UsdGeom.Xform.Define(stage,jaw_path)
                drives[line].append((side, jaw.AddTranslateOp()))
                box(jaw_path+"/Finger",(0,0,1.14),(.035,.12,.15),"Orange")

    header_prim = stage.GetPrimAtPath(header)
    views = {line: PressView(stage, line) for line in LINES}
    bindings = port_crosswalk(samples)
    for line, binding in bindings.items():
        installed = stage.GetPrimAtPath(binding["usd_sensor"])
        attr(installed, "physical:serial", Sdf.ValueTypeNames.String, binding["serial"])
        attr(installed, "physical:port", Sdf.ValueTypeNames.String, binding["aas_port"])
        attr(installed, "a2m:sensorId", Sdf.ValueTypeNames.String, binding["serial"])
        mount_nameplates(stage, destination, line, binding)
    unavailable = {"flow_lpm":None, "inlet_c":None, "outlet_c":None, "sensor_valid":False,
                   "observed_at":None}
    for idx, row in enumerate(samples):
        time = Usd.TimeCode(idx)
        attr(header_prim,"measured:header_bar",Sdf.ValueTypeNames.Double,row["header_bar"],time)
        for line, state in row["lines"].items():
            prim = stage.GetPrimAtPath(fixture(line))
            for key, type_name in DATA_TYPES.items():
                val = state[key] if state[key] is not None else -1.
                attr(prim,"measured:"+key,getattr(Sdf.ValueTypeNames,type_name),val,time)
            if state["profile"] == "continuous":
                drives[line].Set(-42 * (state["blow_nl_min"]/115.)**2, time)
            else:
                closure = min(1.,state["grip_force_n"]/50.)
                for side, op in drives[line]:
                    op.Set((side*(.17-.090*closure),0,0), time)
            current = {"flow_lpm":state["flow_lpm"],"inlet_c":PAPER["inlet_c"],
                       "outlet_c":state["outlet_c"],"sensor_valid":True,"observed_at":timestamp(row["t_s"])}
            measured = {port:current if port==bindings[line]["usd_circuit"] else unavailable for port in ("C01","C02")}
            update_instruments(views[line], {"circuits":measured,
                               "phase":"utility_proof","maintenance_complete":True,"chiller_ok":True},time)
    stage.GetRootLayer().Save()
    return stage


def sample_scene(stage, index):
    t = Usd.TimeCode(index)
    def get(path, key):
        return stage.GetPrimAtPath(path).GetAttribute("measured:"+key).Get(t)
    lines = {}
    for line in LINES:
        lines[line] = {k:get(fixture(line), k) for k in DATA_TYPES}
        if lines[line]["outlet_c"] < 0:
            lines[line]["outlet_c"] = None
    return {"header_bar":get(FIXTURES+"/Header","header_bar"),"lines":lines,
            "t_s":round(index / SAMPLE_HZ, 1)}
