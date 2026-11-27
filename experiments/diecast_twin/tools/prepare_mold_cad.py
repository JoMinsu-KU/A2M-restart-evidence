"""Tessellate the supplied Parasolid assembly with Isaac Sim's HOOPS importer.

Run with a normal Python, e.g. ``python tools/prepare_mold_cad.py archive.zip
--isaac-root C:/isaacsim/... --output raw.usdc``. The intermediate stage keeps
the CAD bodies separate so the two die halves can be mounted independently.
"""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import zipfile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--isaac-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    kit = args.isaac_root.resolve() / "kit"
    extcache = args.isaac_root.resolve() / "extscache"
    kit_exe = kit / ("kit.exe" if os.name == "nt" else "kit")
    if not kit_exe.is_file():
        parser.error(f"Isaac Kit executable unavailable at {kit_exe}")
    tmp = Path(tempfile.mkdtemp(prefix="hpdc_mold_"))
    with zipfile.ZipFile(args.archive) as archive:
        models = [p for p in archive.namelist() if p.lower().endswith(".x_t")]
        if len(models) != 1:
            raise ValueError(f"Expected one Parasolid assembly, got {models!r}")
        (tmp / "mold.x_t").write_bytes(archive.read(models[0]))
    print(f"CAD conversion working directory: {tmp}", flush=True)
    opts = {
        "bInstancing": "false",
        "bGlobalXforms": "true",
        "bOptimize": "false",
        "bDedup": "true",
        "iTessLOD": "3",
        "bUseNormals": "true",
        "bUseMaterials": "true",
        "bUseCurrentStage": "false",
        "bConvertMetadata": "true",
        "bConvertHidden": "false",
        "bConvertCurves": "false",
    }
    (tmp / "convert.py").write_text(
        """import json, os, traceback
from pathlib import Path
import omni.kit.app
p = Path(os.environ['DIECAST_CAD_JOB'])
try:
    from omni.kit.converter.common import initialize_connect_sdk
    from omni.converter import hoops
    initialize_connect_sdk('omni.kit.converter.hoops_core')
    result = hoops.Converter(str(p / 'mold.x_t')).convert(str(p / 'mold.usdc'), json.loads((p / 'options.json').read_text()), 'HPDC die conversion')
    (p / 'result.txt').write_text(str(result))
except Exception:
    (p / 'result.txt').write_text(traceback.format_exc())
finally:
    omni.kit.app.get_app().post_quit()
""",
        encoding="utf-8",
    )
    (tmp / "options.json").write_text(json.dumps(opts))
    command = [
        str(kit_exe),
        "--no-window",
        "--portable-root",
        str(tmp / "kitdata"),
        "--ext-folder",
        str(extcache),
        "--ext-folder",
        str(args.isaac_root / "exts"),
        "--enable",
        "omni.kit.converter.hoops_core",
        "--/app/extensions/registryEnabled=false",
        "--exec",
        f'"{tmp / "convert.py"}"',
    ]
    env = dict(os.environ, DIECAST_CAD_JOB=str(tmp))
    with (tmp / "kit.log").open("wb") as log:
        subprocess.run(command, cwd=kit, env=env, stdout=log, stderr=subprocess.STDOUT, check=False)
    result = tmp / "result.txt"
    print(result.read_text() if result.exists() else "No conversion status", flush=True)
    converted = tmp / "mold.usdc"
    if not converted.is_file() or converted.stat().st_size < 1024:
        raise RuntimeError(f'CAD conversion failed. Inspect {tmp / "kit.log"}')
    args.output.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(converted, args.output)
    # The converter needs a short, local path on Windows. The parent owns the
    # single fresh directory from mkdtemp; retain it only for failed runs.
    if tmp.parent.resolve() == Path(tempfile.gettempdir()).resolve() and tmp.name.startswith(
        "hpdc_mold_"
    ):
        shutil.rmtree(tmp)


if __name__ == "__main__":
    main()
