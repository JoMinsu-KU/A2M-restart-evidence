"""Import one complete policy ledger and audit all its physically executed or no-drive decisions."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import time

HERE=Path(__file__).resolve().parent
sys.path[:0]=[str(HERE),str(HERE.parent)]
from physics import broker
from dispatch import import_intents


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("ledger",type=Path)
    cli.add_argument("--split",required=True,choices=["dev","pilot","id","ood"])
    cli.add_argument("--expected",required=True,type=int)
    cli.add_argument("--name",required=True)
    cli.add_argument("--hours",type=int,default=8)
    args=cli.parse_args()
    deadline=time.monotonic()+args.hours*3600
    while time.monotonic()<deadline:
        if args.ledger.exists():
            rows=args.ledger.read_text(encoding="utf8").splitlines()
            if len(rows)==args.expected and len({json.loads(r)["intent_id"] for r in rows})==args.expected:break
        time.sleep(10)
    else:raise SystemExit("Complete intent ledger not ready")
    ids=import_intents(args.ledger,args.split)
    print("Imported",len(ids),"actual terminal intents",flush=True)
    pending=set(ids)
    while time.monotonic()<deadline:
        pending={u for u in pending if not (broker.OUT/"receipts"/(u+".json")).exists()}
        if not pending:break
        time.sleep(15)
    if pending:raise SystemExit(f"Final operational receipts pending: {len(pending)}")
    for script in ("audit_dispatch.py","compare_postconditions.py"):
        subprocess.run([sys.executable,"-B",str(HERE/script),str(args.ledger),"--name",args.name],check=True)
