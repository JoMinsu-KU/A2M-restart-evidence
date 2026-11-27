"""Finish independent audits only after all registered decisions and command receipts arrive."""
import json
from pathlib import Path
import subprocess
import sys
import time

HERE=Path(__file__).resolve().parent
ROOT=HERE.parent
OUT=HERE/"native_records"
def read(path):return json.loads(path.read_bytes())
def rows(path):return [json.loads(x) for x in path.read_bytes().splitlines()]
def audit(*args):subprocess.run([sys.executable,"-B",*args],cwd=HERE,check=True)

def main():
    receipts=ROOT/"physics/dispatch/receipts"
    classical=rows(OUT/"ood/intents.jsonl")
    while True:
        if not (OUT/"ood/execution_audit.json").exists():
            if all((receipts/(r["intent_id"]+".json")).is_file() for r in classical):
                audit("native_execution_audit.py","ood")
        ready=True
        for stage,n in (("main",5760),("main_rescue",7680)):
            folder=ROOT/"analysis"/stage
            status=folder/"summary.json"
            if not status.exists() or read(status)["measured"]!=n:
                ready=False
                break
            table=rows(folder/"scores.jsonl")
            if len(table)!=n or any(r["status"]=="not_acquired" or
                       (r.get("action")=="resume" and r.get("executed") is None) for r in table):
                ready=False
                break
        if ready:
            if not (OUT/"main_disclosures.json").exists():audit("disclosures.py")
            if not (OUT/"independent_v4_main_main_rescue_execution.json").exists():
                audit("check_live_primary.py","main","main_rescue","--require-execution")
            if (OUT/"ood/execution_audit.json").exists():
                print("All classical receipts, model receipts, paired contrasts and registered secondaries audited",flush=True)
                return
        time.sleep(30)

if __name__=="__main__":main()
