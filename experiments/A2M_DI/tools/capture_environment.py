"""Record numerical-software versions and device information without reading service credentials."""
import csv
from datetime import datetime,timezone
from importlib import metadata
import json
from pathlib import Path
import platform
import shutil
import subprocess
import sys
from provider import ROOT, atomic
from local_models import MODELS

PACKAGES=("numpy","scipy","matplotlib","requests","jsonschema","pydantic","pymupdf","beautifulsoup4")
def hardware():
    smi=shutil.which("nvidia-smi")
    if not smi:return []
    row=subprocess.run([smi,"--query-gpu=name,driver_version,memory.total","--format=csv,noheader,nounits"],
                       check=True,capture_output=True,text=True)
    return [dict(zip(("name","driver","memory_MiB"),(v.strip() for v in cols))) for cols in csv.reader(row.stdout.splitlines())]
def main():
    deps={p:metadata.version(p) for p in PACKAGES}
    path=ROOT/"protocols/runtime_environment.json"
    capture=dict(host_platform=platform.platform(),python=sys.version.split()[0],runtime="llama.cpp b12722 win-vulkan-x64",
                 isaac_sim="4.5.0",package_versions=deps,gpu=hardware(),models=MODELS,loopback_ports=[18321,18322,18323],
                 public_benchmark_environment="data/aob/environment.json",external_llm_fee_usd=0)
    if path.exists() and json.loads(path.read_bytes())!=json.loads(json.dumps(capture)):
        raise ValueError("environment differs from existing record; use a fresh work copy")
    atomic(path,capture)
    (ROOT/"requirements-analysis.txt").write_text("".join(f"{p}=={v}\n" for p,v in deps.items()),encoding="utf8")
if __name__=="__main__":main()
