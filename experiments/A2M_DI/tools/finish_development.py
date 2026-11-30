"""Replay only interrupted development-v2 inputs with the original prompt and code."""
import concurrent.futures as cf
import importlib.util
import hashlib
import json
from run_experiments import ROOT,plan
from model_run import location

if __name__=="__main__":
    source=ROOT/"protocols/development_v2/model_run.py"
    lock=json.loads((ROOT/"protocols/dev2.json").read_bytes())
    assert hashlib.sha256(source.read_bytes()).hexdigest()==lock["code_sha256"]["tools/model_run.py"]
    spec=importlib.util.spec_from_file_location("original_development_runner",source)
    runner=importlib.util.module_from_spec(spec);spec.loader.exec_module(runner)
    jobs=[j for j in plan("dev2") if not location(j).exists()]
    with cf.ThreadPoolExecutor(4) as pool:
        futs=[pool.submit(runner.run_one,j) for j in jobs]
        for f in futs:
            try: print(f.result(),flush=True)
            except Exception as exc: print("unavailable",str(exc)[:120],flush=True)
