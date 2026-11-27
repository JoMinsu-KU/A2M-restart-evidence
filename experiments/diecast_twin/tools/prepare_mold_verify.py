"""Exercise the two independently mounted CAD halves and their material bindings."""

import argparse
import json
from pathlib import Path

from pxr import Gf, Usd, UsdGeom, UsdShade


def check_binding(prim):
    material = UsdShade.MaterialBindingAPI(prim).ComputeBoundMaterial()[0]
    if not material:
        return False
    shader = material.ComputeSurfaceSource()[0]
    if not shader or shader.GetIdAttr().Get() != "UsdPreviewSurface":
        raise ValueError(f"Unresolved shader on {prim.GetPath()}")
    if not material.GetPrim().GetAttribute("cad:originalDisplayColor").HasAuthoredValue():
        raise ValueError(f"Original design colour missing on {material.GetPath()}")
    return True


def bound(cache, prim):
    r = cache.ComputeWorldBound(prim).ComputeAlignedRange()
    return [list(r.GetMin()), list(r.GetMax())]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mold", type=Path)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    stage = Usd.Stage.CreateInMemory()
    UsdGeom.SetStageMetersPerUnit(stage, 1)
    mounts = {}
    data = {}
    for name in ("Fixed", "Moving"):
        mount = UsdGeom.Xform.Define(stage, "/Machine/" + name)
        mount.GetPrim().GetReferences().AddReference(str(args.mold.resolve()), "/Mold/" + name)
        mounts[name] = mount.GetPrim()
        position = mount.AddTranslateOp()
        position.Set(Gf.Vec3d(0, 0, 1.35), 0)
        position.Set(Gf.Vec3d(-0.5 if name == "Moving" else 0, 0, 1.35), 100)
        meshes = [UsdGeom.Mesh(p) for p in Usd.PrimRange(mount.GetPrim()) if p.IsA(UsdGeom.Mesh)]
        if not meshes:
            raise ValueError(f"Missing {name} assembly")
        for mesh in meshes:
            if check_binding(mesh.GetPrim()):
                continue
            face_count = len(mesh.GetFaceVertexCountsAttr().Get())
            faces = []
            for sub in UsdGeom.Subset.GetAllGeomSubsets(mesh):
                if not check_binding(sub.GetPrim()):
                    raise ValueError(f"Missing face material on {sub.GetPath()}")
                faces.extend(sub.GetIndicesAttr().Get())
            if sorted(faces) != list(range(face_count)):
                raise ValueError(f"Unshaded faces on {mesh.GetPath()}")
        data[name] = {
            "mesh_count": len(meshes),
            "triangles": sum(len(m.GetFaceVertexCountsAttr().Get()) for m in meshes),
        }
    for frame in (0, 100):
        cache = UsdGeom.BBoxCache(frame, [UsdGeom.Tokens.default_])
        for name, mount in mounts.items():
            data[name]["open_bounds_m" if frame else "closed_bounds_m"] = bound(cache, mount)
    for name, displacement in [("Fixed", 0.0), ("Moving", -0.5)]:
        closed, opened = data[name]["closed_bounds_m"], data[name]["open_bounds_m"]
        for i in range(2):
            for axis in range(3):
                expected = displacement if axis == 0 else 0.0
                if abs(opened[i][axis] - closed[i][axis] - expected) > 1.0e-7:
                    raise ValueError(f"Bad {name} mount transform")
    data["stroke_m"] = 0.5
    data["min_axial_clearance_between_open_bounds_m"] = (
        data["Fixed"]["open_bounds_m"][0][0] - data["Moving"]["open_bounds_m"][1][0]
    )
    if data["min_axial_clearance_between_open_bounds_m"] < 0.29:
        raise ValueError("Open halves do not have the expected clearance")
    if sum(data[k]["triangles"] for k in mounts) != 988318:
        raise ValueError("Incomplete CAD geometry")
    report = json.dumps(data, indent=2) + "\n"
    if args.json:
        args.json.write_text(report, encoding="utf-8")
    print(report)


if __name__ == "__main__":
    main()
