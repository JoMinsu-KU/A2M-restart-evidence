"""Run the pre-registered fork jobs as sealed ancestors become available."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from collections import Counter
import json
import threading
import time
from run_experiments import ROOT, plan, frozen
from model_run import location,load,run_one,sha,canonical
from physics import broker

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--overlap-workers",type=int,default=3)
    ap.add_argument("--standalone-workers",type=int,default=8)
    args=ap.parse_args()
    if not json.loads((ROOT/"protocols/main_admission.json").read_bytes())["admitted"]:raise SystemExit("awaiting admission")
    jobs=plan("main_rescue")
    lock=frozen("main_rescue",jobs)
    core=plan("main")
    lookup={(j["task"],j["model"],j["policy"],j["repeat"]):j for j in core}
    path=ROOT/"logs/main_rescue-attempts.jsonl"
    guard=threading.Lock()
    def key(j):return (j["task"],j["model"],j["policy"],j["repeat"])
    def one(j):
        start=time.time()
        try: status=run_one(j,lookup);extra={}
        except Exception as e:status="infrastructure_interruption";extra={"error":type(e).__name__,"detail":str(e)[:250]}
        log=dict(run=j["run"],status=status,protocol=sha(lock),started=start,finished=time.time(),**extra)
        with guard,path.open("a",encoding="utf8") as f:f.write(canonical(log)+"\n")
        return status
    while True:
        pending=[j for j in jobs if not location(j).is_file()]
        if not pending:print("All 7680 scheduled forks stored",flush=True);return
        parents={key(j):lookup[key(j)] for j in pending}
        ready={k for k,j in parents.items() if location(j).is_file()}
        batch=[j for j in pending if key(j) in ready][:192]
        if not batch:
            time.sleep(20);continue
        active=args.standalone_workers if len(ready)==len(parents) else args.overlap_workers
        with ThreadPoolExecutor(active) as pool:counts=Counter(pool.map(one,batch))
        print("remaining before batch",len(pending),"workers",active,"batch",dict(counts),flush=True)
        if counts.get("infrastructure_interruption",0)==len(batch):time.sleep(25)
if __name__=="__main__":main()
