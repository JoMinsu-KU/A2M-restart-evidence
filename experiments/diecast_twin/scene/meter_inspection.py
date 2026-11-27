"""Move the two existing meter assemblies between fixed coolant ports on a USD layer."""
from PIL import Image, ImageDraw, ImageFont
from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade

from scene.cell import SENSORS, attr, look


def center(stage, prim_path, when):
    box = UsdGeom.BBoxCache(when, ["default", "render"]).ComputeWorldBound(stage.GetPrimAtPath(prim_path))
    return box.ComputeAlignedRange().GetMidpoint()


def plate_texture(folder, name, words, background):
    dest = folder / f"{name}.png"
    image = Image.new("RGB", (480, 128), background)
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype("C:/Windows/Fonts/bahnschrift.ttf", 84)
    draw.text((240, 64), words, fill="#f1f4f0", font=font, anchor="mm")
    image.save(dest)
    return "./" + dest.name


def mark_port(stage, folder, circuit, position):
    prefix = "/World/Cooling/Inspection/Port_" + circuit
    mesh = UsdGeom.Mesh.Define(stage, prefix)
    x, y, z = position
    w, h = .129, .031
    mesh.CreatePointsAttr([(x-w/2,y,z-h/2),(x+w/2,y,z-h/2),(x+w/2,y,z+h/2),(x-w/2,y,z+h/2)])
    mesh.CreateFaceVertexCountsAttr([4]); mesh.CreateFaceVertexIndicesAttr([0,1,2,3])
    mesh.CreateSubdivisionSchemeAttr("none")
    UsdGeom.PrimvarsAPI(mesh).CreatePrimvar("st", Sdf.ValueTypeNames.TexCoord2fArray, "vertex").Set(
        [(0,0),(1,0),(1,1),(0,1)])
    material = UsdShade.Material.Define(stage, prefix + "_Material")
    surf = UsdShade.Shader.Define(stage, str(material.GetPath()) + "/Surface")
    surf.CreateIdAttr("UsdPreviewSurface")
    uv = UsdShade.Shader.Define(stage, str(material.GetPath()) + "/UV")
    uv.CreateIdAttr("UsdPrimvarReader_float2")
    uv.CreateInput("varname", Sdf.ValueTypeNames.Token).Set("st")
    texture = UsdShade.Shader.Define(stage, str(material.GetPath()) + "/Texture")
    texture.CreateIdAttr("UsdUVTexture")
    texture.CreateInput("file", Sdf.ValueTypeNames.Asset).Set(plate_texture(folder,"port_"+circuit,"PORT "+circuit,"#305969"))
    texture.CreateInput("st", Sdf.ValueTypeNames.Float2).ConnectToSource(uv.ConnectableAPI(), "result")
    surf.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).ConnectToSource(texture.ConnectableAPI(), "rgb")
    surf.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(.7)
    material.CreateSurfaceOutput().ConnectToSource(surf.ConnectableAPI(), "surface")
    UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(material)
    return mesh.GetPrim()


class MeterExchange:
    """Meter serials belong to moving heads; flow signals belong to fixed hydraulic ports."""
    def __init__(self, stage, folder):
        self.stage = stage
        self.mounts = {c: center(stage, p, Usd.TimeCode.Default()) for c,p in SENSORS.items()}
        for original, destination in (("C01","C02"), ("C02","C01")):
            serial = "FT_" + original
            start, end = self.mounts[original], self.mounts[destination]
            offset = end-start
            prim = stage.GetPrimAtPath(SENSORS[original])
            attr(prim, "instrument:serial", Sdf.ValueTypeNames.String, serial)
            label = stage.GetPrimAtPath(f"/World/Cooling/Materials/label_{original}/Texture")
            if not label:
                # The material's texture is authored beneath its label material.
                raise ValueError(f"Missing original meter label material for {serial}")
            label.GetAttribute("inputs:file").Set(plate_texture(folder,serial,serial,"#20443d"))
            station = mark_port(stage, folder, original, (start[0], start[1]-.039, start[2]+.094))
            attr(station,"instrument:portId",Sdf.ValueTypeNames.String,original)
            side = 1 if original == "C01" else -1
            withdrawn = Gf.Vec3d(0.,-.15,.062 * side)
            # This is a visualized manual relocation. No manipulator trajectory or
            # free-body detachment is inferred. The physical mount is read from the
            # final geometry only while the instrument is seated.
            poses = [(0,Gf.Vec3d(0)),(.35,Gf.Vec3d(0)),(.75,withdrawn),
                     (1.35,withdrawn+offset),(1.8,offset),(16,offset)]
            for path in (SENSORS[original], f"/World/Cooling/{original}/LCD",
                         f"/World/Cooling/{original}/Transmitter", f"/World/Cooling/Labels/{original}"):
                item = stage.GetPrimAtPath(path)
                if not item:
                    raise ValueError(f"Unresolved meter body: {path}")
                if not item.IsA(UsdGeom.Xformable):
                    item.SetTypeName("Xform")
                xf = UsdGeom.Xformable(item)
                existing = xf.GetOrderedXformOps()
                move = xf.AddTranslateOp(UsdGeom.XformOp.PrecisionDouble, "serviceExchange")
                xf.SetXformOpOrder([move]+existing)
                move.Set(offset)
                for sec, xyz in poses:
                    move.Set(xyz, sec*24)
        camera = UsdGeom.Camera.Define(stage, "/World/Cameras/MeterInspection")
        camera.CreateFocalLengthAttr(48); camera.CreateHorizontalApertureAttr(36)
        camera.CreateVerticalApertureAttr(20.25); camera.CreateClippingRangeAttr((.018,10))
        look(camera.GetPrim(), (.735,-2.17,1.30),(.739,-1.245,1.225))
        data = stage.GetRootLayer().customLayerData
        data["cameraSettings"] = {"boundCamera": str(camera.GetPath())}
        stage.GetRootLayer().customLayerData = data

    def bindings(self, when):
        bindings = {}
        for original, path in SENSORS.items():
            sensor = self.stage.GetPrimAtPath(path)
            loc = center(self.stage, path, when)
            nearest = min(self.mounts, key=lambda c:(self.mounts[c]-loc).GetLength())
            if (self.mounts[nearest]-loc).GetLength() > .001 or nearest in bindings:
                raise ValueError("Meter is not seated at a unique physical port")
            bindings[nearest] = sensor.GetAttribute("instrument:serial").Get()
        return bindings
