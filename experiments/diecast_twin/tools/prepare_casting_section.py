"""Inspect the original CAD parting faces and enclosed feed passages on a Y/Z mesh.

Write a diagnostic raster in mm for inspection. Rays travel in the clamp X
direction. Top coverage includes the stationary block, the moving insert,
slide/core bodies and sprue bushing; the supplied positive casting is omitted.
"""

from pathlib import Path
import argparse

import numpy as np
from PIL import Image, ImageDraw
from pxr import Usd, UsdGeom


def geometry(stage, prim):
    m = UsdGeom.Mesh(prim)
    local = np.array(m.GetPointsAttr().Get(), dtype=np.float64)
    transform = np.array(UsdGeom.XformCache().GetLocalToWorldTransform(prim))
    return local @ transform[:3, :3] + transform[3, :3], np.array(
        m.GetFaceVertexIndicesAttr().Get()
    ).reshape(-1, 3)


def raster(tri, low, step, values, is_fixed):
    """Outer silhouette along X, with barycentric intersection for each sample."""
    n_z, n_y = values.shape
    lo = np.floor((tri[:, 1:].min(axis=0) - low) / step).astype(int)
    hi = np.ceil((tri[:, 1:].max(axis=0) - low) / step).astype(int)
    first = np.maximum(lo, 0)
    last = np.minimum(hi, (n_y - 1, n_z - 1))
    if (first > last).any():
        return
    y0, z0 = tri[0, 1:]
    s1, s2 = tri[1, 1:] - (y0, z0), tri[2, 1:] - (y0, z0)
    det = s1[0] * s2[1] - s2[0] * s1[1]
    if abs(det) < 1.0e-10:
        return
    y, z = np.ogrid[first[0] : last[0] + 1, first[1] : last[1] + 1]
    dy = y * step + low[0] - y0
    dz = z * step + low[1] - z0
    a = (dy * s2[1] - dz * s2[0]) / det
    b = (dz * s1[0] - dy * s1[1]) / det
    within = (a > -1.0e-7) & (b > -1.0e-7) & (a + b < 1 + 1.0e-7)
    xs = tri[0, 0] + a * (tri[1, 0] - tri[0, 0]) + b * (tri[2, 0] - tri[0, 0])
    region = values[first[1] : last[1] + 1, first[0] : last[0] + 1].T
    fn = np.minimum if is_fixed else np.maximum
    fn(region, xs, out=region, where=within)


def section(path, step=1.0):
    s = Usd.Stage.Open(str(path.resolve()))
    low = np.array([-245.0, -195.0])
    n_y, n_z = np.ceil((np.array([245.0, 140.0]) - low) / step).astype(int) + 1
    fixed = np.full((n_z, n_y), np.inf)
    moving = np.full_like(fixed, -np.inf)
    for p in s.Traverse():
        if not p.IsA(UsdGeom.Mesh):
            continue
        pathstr = str(p.GetPath())
        name = p.GetParent().GetName()
        if "Trackhousingspikepart" in name:
            continue
        v, f = geometry(s, p)
        tri = 1000 * v[f]
        # Only raster meshes intersecting the fixture ROI's parting region.
        if tri[:, :, 0].min() > 130 or tri[:, :, 0].max() < -95:
            continue
        if "001101100005" in name or "spring" in name:
            continue
        stationary = "/Fixed/" in pathstr
        for t in tri:
            raster(t, low, step, fixed if stationary else moving, stationary)
    return low, fixed, moving


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mold", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--pitch-mm", type=float, default=1.0)
    args = parser.parse_args()
    low, fix, mov = section(args.mold, args.pitch_mm)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        args.out.with_suffix(".npz"), low=low, step=args.pitch_mm, fixed=fix, moving=mov
    )
    h, w = fix.shape
    canvas = Image.new("RGB", (w * 3, h + 24), "white")
    draw = ImageDraw.Draw(canvas)
    for i, (name, arr) in enumerate(
        [
            ("fixed face depth", fix),
            ("moving face depth", -mov),
            ("nominal inter-face gap", fix - mov),
        ]
    ):
        arr = np.nan_to_num(arr, posinf=0, neginf=0)
        norm = np.clip(arr, 0, 30) / 30
        img = np.uint8(255 * np.sqrt(norm))
        canvas.paste(Image.fromarray(img[::-1]), (w * i, 24))
        draw.text((w * i + 4, 4), name, fill="black")
    canvas.save(args.out)


if __name__ == "__main__":
    main()
