"""Command index and execution entry point for the archived research implementation."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
COMMANDS=("intake","build-model-pack","validate-model-pack","build-cases","validate-splits","preflight",
          "plan","estimate-cost","run","audit-runs","freeze","validate-plan","plan-rescue","run-rescue",
          "evaluate-reference","export-aob","check-aob-export","analyze","render-figures","package")

def selected(profile,forks):
    split=("pilot",) if profile=="pilot" else ("id","ood")
    with (ROOT/"registry/planned.jsonl").open(encoding="utf8") as f:
        rows=[json.loads(line) for line in f]
    if profile=="pilot" and forks:
        sys.path.insert(0,str(ROOT/"tools"))
        from run_experiments import plan
        return plan("pilot_rescue")
    return [r for r in rows if r["split"] in split and r["experiment"]==("rescue" if forks else "core")]

def contract():
    config=ROOT/"configs/study.json"
    c=json.loads(config.read_bytes())
    for p,h in c["frozen_sources"].items():
        if sha256((ROOT/p).read_bytes()).hexdigest()!=h:raise RuntimeError("frozen input differs: "+p)
    if c["allowed_external_api_fee_usd"]!=0 or c["physical_plc_allowed"] is not False:raise ValueError("invalid local study scope")
    return c

def sequence(op,profile,workers,checkout,isaac_root):
    s=profile;dual=[s,s+"_rescue"]
    run=["tools/run_experiments.py"]
    audited=["finite/check_live_primary.py",*dual,"--require-execution"]
    catalog={
        "intake":[["tools/legacy_bundle.py","verify"],["data/eol_holdout.py","verify"],["data/archive_audit.py"]],
        "build-model-pack":[["finite/native_study.py","freeze"]],
        "validate-model-pack":[["tools/verify_aas.py"],["finite/scenario_certificates.py"]],
        "build-cases":[["tools/plan.py"]],
        "validate-splits":[["tools/plan.py","--check"]]+([["powershell","-NoProfile","-File","finite/check_native_structure.ps1","-IsaacRoot",str(isaac_root)]] if isaac_root else []),
        "preflight":[["tools/plan.py","--check"],["tools/primary.py","--test"],["finite/disclosures.py","--test"],["tools/verify_aas.py"]],
        "run":[run+[s,"--workers",str(workers)]],
        "run-rescue":[run+[s+"_rescue","--workers",str(workers)]],
        "audit-runs":[audited],
        "freeze":[run+[st,"--freeze-only"] for st in dual],
        "validate-plan":[["tools/plan.py","--check"]],
        "evaluate-reference":[["tools/score_live.py",st] for st in dual]+[audited],
        "export-aob":[["data/export_main_aob.py"]],
        "check-aob-export":[["data/export_main_aob.py"]]+([["data/verify_official_results.py",str(checkout)]] if checkout else []),
        "analyze":[["tools/arm_analysis.py",*dual],["tools/casebook.py",*dual]]+([["finite/disclosures.py"]] if s=="main" else []),
        "render-figures":[["paper/make_figures.py"]],
        "package":[["tools/verify_delivery.py"],["tools/package_manifest.py","write"],["tools/package_manifest.py","verify"],
                   ["tools/package_manifest.py","bundle"],["tools/public_benchmark.py"],["tools/check_release_replay.py"]]}
    return catalog.get(op,[])

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("command",choices=COMMANDS)
    p.add_argument("--profile",choices=("main","pilot"),default="main")
    p.add_argument("--dry-run",action="store_true",help="show verified input hashes, row counts and concrete operations")
    p.add_argument("--workers",type=int,default=3)
    p.add_argument("--out",type=Path,help="optional new run-plan JSONL for plan or plan-rescue")
    p.add_argument("--checkout",type=Path,help="pinned IBM Git checkout for native scorer replay")
    p.add_argument("--isaac-root",type=Path,help="optional installed Isaac distribution to reread raw USD structural signatures")
    args=p.parse_args()
    if args.workers<1:p.error("--workers must be positive")
    if args.out and args.command not in ("plan","plan-rescue"):p.error("output for this operation is fixed by the archived protocol")
    try:
        config=contract()
        jobs=selected(args.profile,args.command in ("plan-rescue","run-rescue"))
    except FileNotFoundError as exc:print(str(exc),file=sys.stderr);return 3
    except RuntimeError as exc:print(str(exc),file=sys.stderr);return 5
    except (ValueError,KeyError) as exc:print(str(exc),file=sys.stderr);return 2
    if len({r["run"] for r in jobs})!=len(jobs):return 7
    steps=sequence(args.command,args.profile,args.workers,args.checkout,args.isaac_root)
    report={"command":args.command,"stage":args.profile,"dry_run":args.dry_run,"working_directory":str(ROOT),
        "frozen_sources":config["frozen_sources"],"registered_actor_rows_in_selected_stage":len(jobs),"steps":steps,
        "artifacts":config["artifacts"],"external_api_fee_usd":0,"one_gpu_hours_cap":36}
    print(json.dumps(report,ensure_ascii=False,indent=2),flush=True)
    if args.dry_run:return 0
    if args.out:
        args.out.parent.mkdir(parents=True,exist_ok=True)
        raw="".join(json.dumps(r,sort_keys=True,separators=(",",":"))+"\n" for r in jobs).encode()
        if args.out.exists():
            if args.out.read_bytes()!=raw:print("existing plan has different bytes",file=sys.stderr);return 5
        else:
            with args.out.open("xb") as f:f.write(raw)
    for step in steps:
        args_run=step if step[0]=="powershell" else [sys.executable,"-X","utf8","-B",*step]
        proc=subprocess.run(args_run,cwd=ROOT)
        if proc.returncode:return proc.returncode
    return 0

if __name__=="__main__":raise SystemExit(main())
