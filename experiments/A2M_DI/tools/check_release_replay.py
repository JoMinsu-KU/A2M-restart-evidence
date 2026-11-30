"""Re-score a fixed cross-section from the public ZIP alone in a new temporary working tree."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from zipfile import ZipFile
from package_manifest import OUT

REPLAY="""
import json,sys
from pathlib import Path
sys.path.insert(0,str(Path("tools").resolve()))
from score_live import score
from model_run import ROOT
if ROOT!=Path.cwd():raise ValueError("import came from original workspace")
rows=json.loads(Path("../replay_jobs.json").read_bytes())
for job, expected in rows:
    v=score(job)
    if v!=expected:raise ValueError("portable score mismatch: "+job["run"])
print(len(rows))
"""
def check():
    public=OUT/"A2M_DI_benchmark.zip"
    with ZipFile(public) as z:
        registry=[json.loads(v) for v in z.read("A2M_DI/registry/planned.jsonl").splitlines()]
        cells={}
        for r in sorted(registry,key=lambda r:r["order"]):
            if r["split"] not in ("id","ood") or r["model"] not in ("M0","M1"):continue
            key=(r["split"],r["family"],r["model"],r["policy"],r["experiment"],r["fork"])
            cells.setdefault(key,r)
        if len(cells)!=120:raise ValueError("expected 24 core and 96 fork samples")
        selected=[]
        needed={n for n in z.namelist() if n.endswith(".py") or n.startswith("A2M_DI/registry/")}
        needed.add("A2M_DI/finite/native_records/protocol.json")
        scores={}
        for s in ("main","main_rescue"):
            for line in z.read("A2M_DI/analysis/"+s+"/scores.jsonl").splitlines():
                v=json.loads(line);scores[v["run"]]=v
        for j in cells.values():
            run=j["run"];task=j["task"];s=j["split"];score=scores[run];selected.append((j,score))
            needed.update((f"A2M_DI/live/{s}/{j['experiment']}/{j['policy']}/{j['model']}/{run}.json.gz",
                           f"A2M_DI/physics/observations/{s}/{task}.json",f"A2M_DI/physics/private/labels/{s}/{task}.json"))
            label=json.loads(z.read(f"A2M_DI/physics/private/labels/{s}/{task}.json"))
            needed.add("A2M_DI/physics/"+label["raw_relative"])
            rpath=f"A2M_DI/physics/dispatch/receipts/{run}.json"
            rec=json.loads(z.read(rpath));needed.add(rpath)
            if rec["status"]=="executed":needed.add("A2M_DI/physics/"+rec.get("raw_relative",f"dispatch/raw/{run}.json.gz"))
        with tempfile.TemporaryDirectory(prefix="a2m-release-replay-") as td:
            base=Path(td).resolve()
            if base.parent!=Path(tempfile.gettempdir()).resolve():raise ValueError("unexpected temporary destination")
            for name in sorted(needed):
                target=(base/name).resolve()
                if not target.is_relative_to(base):raise ValueError("invalid member name")
                target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(z.read(name))
            (base/"replay_jobs.json").write_text(json.dumps(selected),encoding="utf8")
            subprocess.run([sys.executable,"-I","-B","-c",REPLAY],cwd=base/"A2M_DI",check=True)
    report={"replayed":len(cells),"unit":"one minimum registered order per split, mechanism, model, scaffold and core/R0/R1/R2/R3",
            "expected_from_source":"all score fields, including observed postcondition for each true operating command","mismatches":0,
            "package":"A2M_DI_benchmark.zip","selection_before_reading_score":True}
    (OUT/"clean_replay.json").write_text(json.dumps(report,indent=2)+"\n",encoding="utf8")
    print("Public ZIP clean-directory replay verified",report["replayed"])
if __name__=="__main__":check()
