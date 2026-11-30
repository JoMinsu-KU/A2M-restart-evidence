"""Independently re-read each newly released three-family native history when available."""
import argparse
from pathlib import Path
import subprocess
import sys
import time

HERE=Path(__file__).resolve().parent


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--splits",required=True,nargs="+",choices=["dev","pilot","id","ood"])
    cli.add_argument("--prefix",nargs="+",type=int,required=True)
    cli.add_argument("--hours",type=int,default=8)
    args=cli.parse_args()
    pending=[(s,n) for n in args.prefix for s in args.splits]
    deadline=time.monotonic()+args.hours*3600
    while pending and time.monotonic()<deadline:
        for split,n in list(pending):
            if (HERE/"audits"/f"independent_{split}_{n}.json").exists():
                pending.remove((split,n))
                continue
            if not all((HERE/"audits"/f"{split}_{family}_240_prefix{n}.json").exists()
                       for family in ("F1","F2","F3")):continue
            subprocess.run([sys.executable,"-B",str(HERE/"independent_audit.py"),
                            "--split",split,"--prefix",str(n)],check=True)
            pending.remove((split,n))
        if pending:time.sleep(15)
    if pending:raise SystemExit(f"Native audits still missing: {pending}")
