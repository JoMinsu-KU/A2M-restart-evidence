"""Recover the author's positive cast housing and reconstruct the metal feed tree.

All geometry is expressed in the die's closed-pose, metre, Z-up frame. The
runner is an estimate of the free space above the moving die, rather than a
positive CAD body supplied by the designer. Sampling follows connected metal
volume and produces a *visual* arrival order, not a Navier–Stokes solution.
"""

import argparse
import json
from pathlib import Path

import cv2
import numpy as np
from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, Vt
from scipy import ndimage
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra
from scipy.spatial import cKDTree
import trimesh

from prepare_casting_section import geometry, section


CAST_BODY = "tn__Trackhousingspikepart_wLDJ"
DENSITY = 2680.0  # Assumed aluminium alloy, not a material record from CAD.


def metal_material(stage, path):
    mat = UsdShade.Material.Define(stage, path)
    shader = UsdShade.Shader.Define(stage, path + "/Alloy")
    shader.CreateIdAttr("UsdPreviewSurface")
    for name, typ, value in [
        ("diffuseColor", Sdf.ValueTypeNames.Color3f, Gf.Vec3f(0.56, 0.58, 0.60)),
        ("metallic", Sdf.ValueTypeNames.Float, 0.86),
        ("roughness", Sdf.ValueTypeNames.Float, 0.27),
    ]:
        shader.CreateInput(name, typ).Set(value)
    mat.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(), "surface")
    return mat


def write_mesh(stage, path, vertices, faces, material, normals=None):
    mesh = UsdGeom.Mesh.Define(stage, path)
    mesh.CreatePointsAttr(Vt.Vec3fArray.FromNumpy(vertices.astype("f4")))
    mesh.CreateFaceVertexIndicesAttr(Vt.IntArray.FromNumpy(faces.ravel().astype("i4")))
    mesh.CreateFaceVertexCountsAttr(Vt.IntArray.FromNumpy(np.full(len(faces), 3, dtype="i4")))
    mesh.CreateSubdivisionSchemeAttr("none")
    mesh.CreateExtentAttr([Gf.Vec3f(*vertices.min(axis=0)), Gf.Vec3f(*vertices.max(axis=0))])
    if normals is not None:
        mesh.CreateNormalsAttr(Vt.Vec3fArray.FromNumpy(normals.astype("f4")))
        mesh.SetNormalsInterpolation(UsdGeom.Tokens.vertex)
    UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(material)
    return mesh


def runner_column_bounds(low, pitch, fixed, moving):
    zz, yy = np.indices(moving.shape)
    ys, zs = low[0] + yy * pitch, low[1] + zz * pitch
    # Biscuit front is cut by the original moving-side sprue spreader;
    # 10 mm of biscuit beyond the 35 mm tip is an explicit stroke assumption.
    radial = np.hypot(ys, zs + 127.5)
    sprue_region = radial <= 37.5
    top = np.where(sprue_region, np.minimum(45.0, fixed), 0.0)
    lower = moving.copy()
    depth = top - lower
    region = (abs(ys) <= 111) & (zs >= -111) & (zs <= 49)
    eligible = (sprue_region | region) & (depth > 0.48) & (depth < 90.0)
    components, _ = ndimage.label(eligible, structure=np.ones((3, 3)))
    mask = components == components[round((-75 - low[1]) / pitch), round(-low[0] / pitch)]
    return lower, top, mask, sprue_region, ys, zs


def extrude_columns(low, pitch, lower, top, mask):
    """Closed boundary surface on a shared 2D grid. Adjacent cells share corners."""
    zi, yi = np.nonzero(mask)
    corners = np.stack(
        [np.column_stack((zi + dz, yi + dy)) for dz, dy in [(0, 0), (0, 1), (1, 1), (1, 0)]], axis=1
    )
    idx, inverse = np.unique(corners.reshape(-1, 2), axis=0, return_inverse=True)
    inverse = inverse.reshape(-1, 4)
    count = np.bincount(inverse.ravel(), minlength=len(idx))
    lyz = np.column_stack((low[0] + (idx[:, 1] - 0.5) * pitch, low[1] + (idx[:, 0] - 0.5) * pitch))
    vertices = []
    for heights in (lower, top):
        avg = (
            np.bincount(inverse.ravel(), weights=np.repeat(heights[zi, yi], 4), minlength=len(idx))
            / count
        )
        vertices.append(np.column_stack((avg, lyz)) / 1000)
    n = len(idx)
    a, b, c, d = inverse.T
    faces = [
        np.stack((a, c, b), axis=1),
        np.stack((a, d, c), axis=1),
        np.stack((a + n, b + n, c + n), axis=1),
        np.stack((a + n, c + n, d + n), axis=1),
    ]
    for k, (dz, dy) in enumerate([(-1, 0), (0, 1), (1, 0), (0, -1)]):
        exposed = ~mask[zi + dz, yi + dy]
        v = inverse[exposed, k]
        w = inverse[exposed, (k + 1) % 4]
        faces.extend([np.stack((v, w, w + n), axis=1), np.stack((v, w + n, v + n), axis=1)])
    mesh = trimesh.Trimesh(vertices=np.vstack(vertices), faces=np.vstack(faces), process=False)
    if not mesh.is_watertight or mesh.volume <= 0:
        raise ValueError("Invalid reconstructed runner mesh")
    return mesh


def trim_at_casting(primary, zs, ys, mask, top, lower, pitch):
    # Intersect the *positive CAD part*, rather than mistaking its wall
    # thickness for the continuation of the gate groove. A slight offset in
    # X avoids ray degeneracy on the triangulated parting plane.
    origins = np.column_stack((np.full(len(zs), -0.00035), np.zeros(len(zs)), zs[:, 0] / 1000))
    hit, indices, _ = primary.ray.intersects_location(
        origins, np.tile([0, -1.0, 0], (len(origins), 1))
    )
    edges = np.full(len(zs), np.inf)
    np.minimum.at(edges, indices, abs(hit[:, 1]) * 1000)
    mask = mask & (abs(ys) <= edges[:, None] + 0.25 * pitch)
    components, _ = ndimage.label(mask)
    mask = components == components[(abs(zs[:, 0] + 75)).argmin(), (abs(ys[0])).argmin()]
    depth = top - lower
    gate = []
    for i, edge in enumerate(edges):
        if not np.isfinite(edge) or zs[i, 0] < -47 or zs[i, 0] > 48:
            continue
        for side in (-1, 1):
            # The gate lands show a flat ~1 mm depth over a few mm in Y.
            # Interruptions between individual gate lands are left closed.
            within_land = (side * ys[i] > edge - 7) & (side * ys[i] < edge) & mask[i]
            heights = depth[i, within_land]
            flat = heights[(heights > 0.94) & (heights < 1.06)]
            if len(flat) >= 2:
                gate.append((i, side, float(np.median(flat))))
    return mask, gate


def projected_area(meshes, pitch=0.0001):
    """Union projection along clamp X; subtract 0.5 pixel boundary bias by using two pitches."""

    def area(step):
        yz = np.vstack([mesh.vertices[:, 1:] for mesh in meshes])
        origin = yz.min(axis=0) - 2 * step
        width, height = np.ceil((yz.max(axis=0) - origin) / step).astype(int) + 3
        mask = np.zeros((height, width), dtype="uint8")
        for mesh in meshes:
            points = np.rint((mesh.vertices[:, 1:] - origin) / step * 16).astype("i4")
            for tri in points[mesh.faces]:
                cv2.fillConvexPoly(mask, tri, 1, shift=4)
        return float(np.count_nonzero(mask) * step * step)

    coarse = area(2 * pitch)
    fine = area(pitch)
    return 2 * fine - coarse


def body_samples(mesh, pitch=0.0028):
    """Intersect parallel rays with the real watertight housing, including its bore."""
    lo, hi = mesh.bounds
    ys = np.arange(lo[1] + pitch * 0.472, hi[1], pitch)
    zs = np.arange(lo[2] + pitch * 0.319, hi[2], pitch)
    gy, gz = np.meshgrid(ys, zs)
    origins = np.column_stack((np.full(gy.size, lo[0] - 0.01), gy.ravel(), gz.ravel()))
    hits, rays, _ = mesh.ray.intersects_location(
        origins, np.tile([1.0, 0, 0], (len(origins), 1)), multiple_hits=True
    )
    samples = []
    weights = []
    for rid in np.unique(rays):
        crosses = np.unique(hits[rays == rid, 0].round(9))
        for x0, x1 in zip(crosses[::2], crosses[1::2]):
            count = max(1, int(np.ceil((x1 - x0) / pitch)))
            for x in x0 + (np.arange(count) + 0.5) * (x1 - x0) / count:
                samples.append([x, *origins[rid, 1:]])
                weights.append((x1 - x0) * pitch * pitch / count)
    weights = np.asarray(weights)
    return np.array(samples), weights * mesh.volume / weights.sum()


def runner_samples(low, pitch, lower, upper, mask, target_volume):
    samples = []
    weights = []
    # One YZ column every 3 mm; thin gates still receive one through-depth point.
    stride = max(1, round(3 / pitch))
    zi, yi = np.nonzero(mask)
    for iz, iy in zip(zi, yi):
        if iz % stride or iy % stride:
            continue
        thickness = upper[iz, iy] - lower[iz, iy]
        count = max(1, int(np.ceil(thickness / (pitch * stride))))
        for k in range(count):
            samples.append(
                [
                    (lower[iz, iy] + (k + 0.5) * thickness / count) / 1000,
                    (low[0] + iy * pitch) / 1000,
                    (low[1] + iz * pitch) / 1000,
                ]
            )
            weights.append(thickness * (pitch * stride) ** 2 / count / 1e9)
    weights = np.array(weights)
    return np.array(samples), weights * target_volume / weights.sum()


def order_front(points, comp, weights):
    """Connected-distance proxy. Only thin near-parting interfaces can feed the cavities."""
    tree = cKDTree(points)
    pairs = tree.query_pairs(0.0065, output_type="ndarray")
    a, b = pairs.T
    # Keep intra-component edges; restrict cross-material edges to the actual
    # runner/casting gate seam, avoiding imaginary transfer through adjacent walls.
    same = comp[a] == comp[b]
    seam = (
        (abs(points[a, 0]) < 0.0035)
        & (abs(points[b, 0]) < 0.0035)
        & (np.abs(points[a, 1]) > 0.083)
        & (np.abs(points[a, 1]) < 0.108)
        & (points[a, 2] > -0.046)
        & (points[a, 2] < 0.048)
    )
    keep = same | seam
    pairs = pairs[keep]
    a, b = pairs.T
    distances = np.linalg.norm(points[a] - points[b], axis=1)
    graph = csr_matrix(
        (np.r_[distances, distances], (np.r_[a, b], np.r_[b, a])), shape=(len(points), len(points))
    )
    seeds = np.where(
        (comp == 0)
        & (points[:, 0] > 0.039)
        & (np.hypot(points[:, 1], points[:, 2] + 0.1275) < 0.020)
    )[0]
    if not len(seeds):
        raise ValueError("Missing inlet fill samples")
    distance = dijkstra(graph, directed=False, indices=seeds, min_only=True)
    if not np.isfinite(distance).all():
        raise ValueError(
            f"{np.count_nonzero(~np.isfinite(distance))} casting samples are disconnected from inlet"
        )
    order = np.argsort(distance, kind="stable")
    wf = weights[order] / weights.sum()
    return order, np.cumsum(wf) - 0.5 * wf


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mold", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--section", type=Path, help="Reuse prepare_casting_section.py .npz")
    args = parser.parse_args()
    out = args.out
    out.mkdir(parents=True, exist_ok=True)
    src = Usd.Stage.Open(str(args.mold.resolve()))
    body = next(p for p in src.Traverse() if p.GetName() == CAST_BODY)
    v, f = geometry(src, body.GetChild("Mesh"))
    primary = trimesh.Trimesh(vertices=v, faces=f, process=True)
    if (
        not primary.is_watertight
        or not primary.is_winding_consistent
        or len(primary.faces) != 11406
    ):
        raise ValueError("Unexpected casting CAD")
    mirror = primary.copy()
    mirror.apply_transform(np.diag([1.0, -1.0, 1.0, 1.0]))
    if args.section:
        with np.load(args.section) as sec:
            low, pitch, fixed, moving = sec["low"], float(sec["step"]), sec["fixed"], sec["moving"]
    else:
        pitch = 1.0
        low, fixed, moving = section(args.mold, pitch)
    lower, top, mask, sprue, ys, zs = runner_column_bounds(low, pitch, fixed, moving)
    mask, gate_rows = trim_at_casting(primary, zs, ys, mask, top, lower, pitch)
    runner = extrude_columns(low, pitch, lower, top, mask)
    stage = Usd.Stage.CreateNew(str((out / "shot.usdc").resolve()))
    root = UsdGeom.Xform.Define(stage, "/Shot").GetPrim()
    stage.SetDefaultPrim(root)
    UsdGeom.SetStageMetersPerUnit(stage, 1)
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    UsdGeom.Xform.Define(stage, "/Shot/Casting")
    for name, mesh in [("Primary", primary), ("Paired", mirror), ("Runner", runner)]:
        path = "/Shot/Runner" if name == "Runner" else "/Shot/Casting/" + name
        # Keep the material below each independently referenceable body.
        mat = metal_material(stage, path + "/DiecastAlloy")
        write_mesh(stage, path, mesh.vertices, mesh.faces, mat, mesh.vertex_normals)
    rp, rw = runner_samples(low, pitch, lower, top, mask, runner.volume)
    pp, pw = body_samples(primary)
    mp = pp * np.array([1, -1, 1])
    mw = pw.copy()
    points = np.vstack((rp, pp, mp))
    w = np.r_[rw, pw, mw]
    comp = np.repeat([0, 1, 2], [len(rp), len(pp), len(mp)]).astype("i4")
    order, arrival = order_front(points, comp, w)
    points = points[order].astype("f4")
    w = w[order]
    comp = comp[order]
    arrival = arrival.astype("f4")
    cloud = UsdGeom.Points.Define(stage, "/Shot/FillSamples")
    cloud.CreatePointsAttr(Vt.Vec3fArray.FromNumpy(points))
    cloud.CreateWidthsAttr([0.003])
    cloud.SetWidthsInterpolation("constant")
    cloud.CreateVisibilityAttr("invisible")
    pv = UsdGeom.PrimvarsAPI(cloud)
    for name, typ, val in [
        ("component", Sdf.ValueTypeNames.IntArray, Vt.IntArray.FromNumpy(comp)),
        ("arrivalFraction", Sdf.ValueTypeNames.FloatArray, Vt.FloatArray.FromNumpy(arrival)),
        ("volumeM3", Sdf.ValueTypeNames.FloatArray, Vt.FloatArray.FromNumpy(w.astype("f4"))),
    ]:
        pv.CreatePrimvar(name, typ, UsdGeom.Tokens.vertex).Set(val)
    stage.GetRootLayer().Save()
    np.savez_compressed(
        out / "fill_samples.npz",
        points=points,
        arrival_fraction=arrival,
        component=comp,
        volume_m3=w.astype("f4"),
    )
    gate_area = sum(item[2] for item in gate_rows) * pitch / 1e6
    if not gate_area > 0:
        raise ValueError(
            "No thin metal gate was found from the reconstructed runner to the original casting"
        )
    body_area = projected_area([primary])
    total_area = projected_area([primary, mirror, runner])
    combined = primary.volume * 2 + runner.volume
    share = float((top[mask & sprue] - lower[mask & sprue]).sum() / (top[mask] - lower[mask]).sum())
    biscuit_region = share * runner.volume
    zone = (ys >= 89) & (ys <= 154) & (zs >= -47) & (zs <= 61)
    sym = np.abs(moving[zone] - moving[:, ::-1][zone])
    info = {
        "schema_version": 1,
        "units": "m, m2, m3, kg",
        "source": "jaibirphour, HPDC Mold Assemble, CC BY 4.0, Cad Crowd",
        "source_mesh": str(body.GetChild("Mesh").GetPath()),
        "source_photo": "comp.png / comp1.png in original ZIP",
        "cavity_count": 2,
        "per_part_volume_m3": float(primary.volume),
        "volume_m3": float(primary.volume * 2),
        "cavity_volume_m3": float(primary.volume * 2),
        "per_part_projected_area_m2": body_area,
        "cavities_projected_area_m2": 2 * body_area,
        "projected_area_m2": total_area,
        "shot_projected_area_m2": total_area,
        "runner_volume_m3": float(runner.volume),
        "runner_includes_biscuit": True,
        "biscuit_region_volume_m3": biscuit_region,
        "shot_volume_m3": float(combined),
        "gate_area_m2": gate_area,
        "gate_area_scope": "Sum for BOTH sides. 1 mm raster Z spacing times throat height of each thin gate land next to the measured CAD housing border. Interrupted sections excluded. Approximation of effective flow area.",
        "gate_area_by_side_m2": {
            str(side): sum(r[2] for r in gate_rows if r[1] == side) * pitch / 1e6
            for side in (-1, 1)
        },
        "biscuit_region_scope": "Portion of reconstructed feed inside r<=37.5 mm around sleeve centre, includes transition into runner; rear plane x=45 mm is assumed.",
        "geometry_source": {
            "Primary": "Watertight positive Parasolid, 11406 original source faces; volume enclosed by triangle mesh.",
            "Paired": "Mirrored primary in the matching second cavity; positive part absent on that side. Moving-tool face depth symmetry checked within the product envelope.",
            "Runner": "Cavity-facing depth sampled on the original moving steel, capped at nominal x=0 parting plane; circular biscuit capped at the lesser of stationary face and x=45 mm. Outboard overflows excluded.",
            "projected_area": "Union of both positive parts and connected feed normal to X, rasterized at 0.1 and 0.2 mm and extrapolated.",
            "fill_order": "Mass-ranked connected-distance ordering within the reconstructed runner and original housing shell. Geometric visualization, not CFD.",
        },
        "paired_face_symmetry_p95_mm": float(np.percentile(sym, 95)),
        "section_pitch_mm": pitch,
        "primary_bounds_m": primary.bounds.tolist(),
        "paired_bounds_m": mirror.bounds.tolist(),
        "runner_bounds_m": runner.bounds.tolist(),
        "shot_bounds_m": np.array(
            [
                np.vstack([m.bounds[0] for m in (primary, mirror, runner)]).min(0),
                np.vstack([m.bounds[1] for m in (primary, mirror, runner)]).max(0),
            ]
        ).tolist(),
        "primary_center_of_mass_m": primary.center_mass.tolist(),
        "assumed_aluminium_density_kg_m3": DENSITY,
        "per_part_mass_kg": float(primary.volume * DENSITY),
        "shot_mass_kg": float(combined * DENSITY),
        "fill_samples": len(points),
        "component_ids": {
            "0": "runner and biscuit",
            "1": "original housing",
            "2": "paired housing",
        },
        "pose": "Closed die at origin; positive X faces shot end, moving half opens toward negative X. Add cell mount +1.35 m to local Z.",
    }
    (out / "shot.json").write_text(
        json.dumps(info, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(json.dumps(info, indent=2))


if __name__ == "__main__":
    main()
