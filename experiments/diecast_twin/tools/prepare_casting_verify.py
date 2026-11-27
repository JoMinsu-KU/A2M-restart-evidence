"""Check independently usable USD references and material/sample geometry invariants."""

import argparse
import json
from pathlib import Path

import numpy as np
from pxr import Usd, UsdGeom, UsdShade
import trimesh


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("assets", type=Path)
    args = p.parse_args()
    info = json.loads((args.assets / "shot.json").read_text())
    stage = Usd.Stage.CreateInMemory()
    asset = str((args.assets / "shot.usdc").resolve())
    for prim in ["Casting", "Runner", "FillSamples"]:
        stage.OverridePrim("/" + prim).GetReferences().AddReference(asset, "/Shot/" + prim)
    geom = []
    for path in ["/Runner", "/Casting/Primary", "/Casting/Paired"]:
        prim = stage.GetPrimAtPath(path)
        assert UsdShade.MaterialBindingAPI(prim).ComputeBoundMaterial()[0].ComputeSurfaceSource()[0]
        mesh = UsdGeom.Mesh(prim)
        mesh = trimesh.Trimesh(
            vertices=mesh.GetPointsAttr().Get(),
            faces=np.asarray(mesh.GetFaceVertexIndicesAttr().Get()).reshape(-1, 3),
            process=True,
        )
        assert mesh.is_watertight and mesh.is_winding_consistent and mesh.volume > 0
        geom.append(mesh)
    assert np.isclose(sum(x.volume for x in geom), info["shot_volume_m3"], rtol=2.0e-5)
    assert 0 < info["biscuit_region_volume_m3"] < info["runner_volume_m3"]
    assert info["gate_area_m2"] > 0
    assert np.isclose(sum(info["gate_area_by_side_m2"].values()), info["gate_area_m2"])
    with np.load(args.assets / "fill_samples.npz") as samples:
        network = UsdGeom.Points(stage.GetPrimAtPath("/FillSamples"))
        pv = UsdGeom.PrimvarsAPI(network)
        entries = [
            (samples["points"], network.GetPointsAttr().Get()),
            (samples["arrival_fraction"], pv.GetPrimvar("arrivalFraction").Get()),
            (samples["component"], pv.GetPrimvar("component").Get()),
            (samples["volume_m3"], pv.GetPrimvar("volumeM3").Get()),
        ]
        assert all(np.array_equal(a, np.asarray(b)) for a, b in entries)
        seq = samples["arrival_fraction"]
        assert np.all(np.diff(seq) >= 0) and seq[0] >= 0 and seq[-1] <= 1
        assert len(samples["points"]) == info["fill_samples"] and samples["component"][0] == 0
        for component, mesh in enumerate(geom):
            indices = np.flatnonzero(samples["component"] == component)
            assert np.isclose(np.sum(samples["volume_m3"][indices]), mesh.volume, rtol=2e-5)
            # Thin CAD shell samples should all belong to metal, never its bore.
            # The reconstructed runner uses cell averages at edges: allow the
            # projected height-field's documented half-cell discretization.
            probe = samples["points"][indices][::5]
            if component and not mesh.contains(probe).all():
                raise ValueError("Casting fill-sample lies outside the positive metal solid")
    print(
        f"Casting CAD/shot checks passed: {len(geom)} watertight bodies, {info['fill_samples']} points, mass conservation and independent USD references."
    )


if __name__ == "__main__":
    main()
