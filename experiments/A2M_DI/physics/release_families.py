"""Verify completed acquisitions while a multi-prefix capture is still in progress."""
import argparse
from pathlib import Path
import subprocess
import sys
import time

from config import ROOT,SPLITS,parameters,task_id
from verify_physics import sample_path


def ready(split,family,n):
    for i in range(SPLITS[split]):
        p=parameters(split,family,i)
        for v in range(8):
            if n>=2 and family in ("F1","F2") and not (
                ROOT/"audits/sparse"/f"{task_id(p['base'],v)}_prefix{n}.json").is_file():return False
            for f in (("R0","R1","R2","R3","counterfactual") if v<4 else ("R0","counterfactual")):
                if not sample_path(p,v,240,f,n).is_file():return False
    return True


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--splits",nargs="+",choices=SPLITS,required=True)
    cli.add_argument("--families",nargs="+",default=["F1","F2","F3"])
    cli.add_argument("--prefix",nargs="+",type=int,required=True)
    cli.add_argument("--timeout-minutes",type=int,default=300)
    args=cli.parse_args()
    todo={(s,f,n) for s in args.splits for n in args.prefix for f in args.families}
    stop=time.monotonic()+args.timeout_minutes*60
    while todo and time.monotonic()<stop:
        done=set()
        for s,f,n in sorted(todo):
            audit=ROOT/"audits"/f"{s}_{f}_240_prefix{n}.json"
            if audit.is_file():done.add((s,f,n));continue
            if not ready(s,f,n):continue
            subprocess.run([sys.executable,"-B",str(ROOT/"verify_physics.py"),"--splits",s,"--families",f,"--prefix",str(n)],check=True)
            done.add((s,f,n))
        todo-=done
        if todo:time.sleep(10)
    if todo:raise SystemExit(f"Unverified captures: {sorted(todo)}")
