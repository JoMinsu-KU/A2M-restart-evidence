"""Mount the original CAD assembly on a horizontal die-casting machine.

Input: a raw USDC from prepare_mold_cad.py; this authoring step requires pxr.
Findings apply specifically to jaibirphour's 001-101-000-200 assembly.
"""

import argparse
import hashlib
from pathlib import Path

from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade


# In the source, die travel is along Z, the hydraulic core pull points up +Y,
# and the shot sleeve is below centre at Y=-127.5 mm. Faces of the stationary
# and moving die blocks are 326.2953 and 326.6953 mm in the modelled pose.
PARTING_Z_MM = 326.495326852514
MODEL_URL = "https://www.cadcrowd.com/3d-models/hpdc-mold-assemble"
MOUNT = Gf.Matrix4d(0, -0.001, 0, 0, 0, 0, 0.001, 0, -0.001, 0, 0, 0, PARTING_Z_MM / 1000, 0, 0, 1)


def surface(body_name):
    if "Trackhousingspikepart" in body_name:
        return (0.53, 0.55, 0.58), 0.85, 0.29  # cast aluminium example in this tool
    if "spring" in body_name or "bolt" in body_name or "001101100005" in body_name:
        return (0.20, 0.21, 0.22), 0.84, 0.29
    if "insert" in body_name.lower() or "001101100003" in body_name:
        return (0.48, 0.51, 0.53), 0.86, 0.25
    if "001101101001" in body_name or "001101100001" in body_name:
        return (0.30, 0.32, 0.34), 0.72, 0.34
    return (0.38, 0.40, 0.42), 0.75, 0.32


def finish_material(material):
    """Keep the original CAD display colour as metadata; use steel for PBR."""
    prim = material.GetPrim()
    body = prim.GetParent().GetParent().GetName()
    color, metallic, roughness = surface(body)
    original = material.GetInput("diffuseColor").Get()
    if original is not None:
        prim.CreateAttribute("cad:originalDisplayColor", Sdf.ValueTypeNames.Color3f).Set(original)
    for name, value in [
        ("diffuseColor", Gf.Vec3f(*color)),
        ("metallic", metallic),
        ("roughness", roughness),
    ]:
        material.GetInput(name).Set(value)
        shader = UsdShade.Shader(prim.GetChild("PreviewSurface"))
        shader.GetInput(name).Set(value)
    # Portable USD Preview Surface needs no external MDL search path in viewers.
    for name in ["surface", "volume", "displacement"]:
        prim.RemoveProperty(f"outputs:mdl:{name}")
    if prim.GetChild("MDLShader"):
        prim.GetStage().RemovePrim(prim.GetChild("MDLShader").GetPath())


def geometry_signature(stage):
    hash_ = hashlib.sha256()
    values = []
    for p in stage.Traverse():
        if p.IsA(UsdGeom.Mesh):
            m = UsdGeom.Mesh(p)
            counts = m.GetFaceVertexCountsAttr().Get()
            points = m.GetPointsAttr().Get()
            # Hash separately then sort so that split halves can reorder bodies.
            h = hashlib.sha256()
            for data in [points, counts, m.GetFaceVertexIndicesAttr().Get()]:
                h.update(memoryview(data).tobytes())
            values.append((h.digest(), len(counts), len(points)))
    for item, faces, npoints in sorted(values):
        hash_.update(item)
    return len(values), sum(x[1] for x in values), sum(x[2] for x in values), hash_.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("raw", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    source = Usd.Stage.Open(str(args.raw.resolve()))
    source_root = source.GetPrimAtPath("/mold/mold")
    if not source_root or not source_root.GetChild("Default_52").GetChild("tn__001101100001_lC7B"):
        raise ValueError(
            "Unexpected assembly hierarchy. Provide the specified Parasolid conversion."
        )
    target = args.output.resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    # HOOPS supplies its material types/shaders from a separate, static
    # /mold/Prototypes subtree via USD specializes arcs. Resolve them before
    # splitting the mounts, or subprim references lose their shading networks.
    resolved_cad = source.Flatten(False)
    stage = Usd.Stage.CreateNew(str(target))
    root = UsdGeom.Xform.Define(stage, "/Mold").GetPrim()
    stage.SetDefaultPrim(root)
    UsdGeom.SetStageMetersPerUnit(stage, 1)
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    root.SetDocumentation(
        "HPDC Mold Assemble, jaibirphour. CC BY 4.0. Original assemblies preserved; metre and machine axes normalization, split mounts and PBR finish for digital-twin simulation."
    )
    root.SetCustomDataByKey("attribution", "jaibirphour, HPDC Mold Assemble, Cad Crowd, CC BY 4.0")
    root.SetCustomDataByKey("sourceURL", MODEL_URL)
    root.SetCustomDataByKey("licenseURL", "https://creativecommons.org/licenses/by/4.0/")
    for half in ("Fixed", "Moving"):
        UsdGeom.Xform.Define(stage, f"/Mold/{half}")
        UsdGeom.Xform.Define(stage, f"/Mold/{half}/CADmm").AddTransformOp().Set(MOUNT)
    for component in source_root.GetChildren():
        # Default_52 is the stationary die/block, nozzle bushing and guide
        # bush assembly. The others are the moving block, side slides, guide
        # pins, return/ejector pins and plates, fasteners and product insert.
        half = "Fixed" if component.GetName() == "Default_52" else "Moving"
        dst = Sdf.Path(f"/Mold/{half}/CADmm/{component.GetName()}")
        Sdf.CopySpec(resolved_cad, component.GetPath(), stage.GetRootLayer(), dst)
    for p in list(stage.Traverse()):
        if p.IsValid() and not p.GetTypeName():
            # Untyped assembly nodes returned by HOOPS are invisible parents
            # to some USD DCC importers. Xform with no authored ops is identity.
            p.SetTypeName("Xform")
        elif p.IsValid() and p.IsA(UsdShade.Material):
            finish_material(UsdShade.Material(p))
    if geometry_signature(source) != geometry_signature(stage):
        raise AssertionError("CAD geometry changed during placement")
    signature = geometry_signature(stage)
    root.SetCustomDataByKey("meshCount", signature[0])
    root.SetCustomDataByKey("triangleCount", signature[1])
    root.SetCustomDataByKey("geometrySHA256", signature[3])
    stage.GetRootLayer().Save()
    print(
        f"Verified {signature[0]} bodies, {signature[1]} triangles, {signature[2]} vertices. Geometry SHA-256: {signature[3]}"
    )
    for half in ("Fixed", "Moving"):
        p = stage.GetPrimAtPath("/Mold/" + half)
        bbox = (
            UsdGeom.BBoxCache(0, [UsdGeom.Tokens.default_])
            .ComputeWorldBound(p)
            .ComputeAlignedRange()
        )
        print(half, bbox)
        for geom in Usd.PrimRange(p):
            rel = geom.GetRelationship("material:binding")
            if rel and rel.GetTargets():
                bound = UsdShade.MaterialBindingAPI(geom).ComputeBoundMaterial()[0]
                if not bound or not bound.ComputeSurfaceSource()[0]:
                    raise AssertionError(f"Material shader lost on {geom.GetPath()}")


if __name__ == "__main__":
    main()
