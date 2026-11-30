"""Queue deep fixture histories only when archived, real core-model selections show those probes."""
import argparse
import gzip
import hashlib
import json
from pathlib import Path
import sys
import time

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent))
from physics import broker


def rows(file):
    if not file.exists():return []
    return [json.loads(line) for line in file.read_bytes().splitlines()]


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--hours",type=int,default=9)
    args=cli.parse_args()
    root=HERE.parent
    cases=[r for name in ("registry/planned.jsonl","analysis/scale_control/jobs.jsonl")
           for r in rows(root/name) if r["experiment"]=="core" and r["split"] in ("id","ood") and r["family"]=="F3"]
    permanently_closed=set();demanded=set()
    deadline=time.monotonic()+3600*args.hours
    while len(permanently_closed)<len(cases) and time.monotonic()<deadline:
        for r in cases:
            u=r["run"]
            if u in permanently_closed:continue
            responses=root/"responses"/r["split"]/u
            terminal=root/"live"/r["split"]/"core"/r["policy"]/r["model"]/(u+".json.gz")
            closed=terminal.is_file()
            if (responses/"2.json.gz").is_file():
                n=0
                for turn in sorted((p for p in responses.glob("*.json.gz") if p.name.split(".")[0].isdigit()),
                                   key=lambda p:int(p.name.split(".")[0])):
                    body=turn.read_bytes()
                    ans=json.loads(gzip.decompress(body))["result"]
                    if (ans.get("parsed") or {}).get("choice")!="workpiece_proof_load":continue
                    n+=1
                    k=(r["split"],n)
                    if n<3 or k in demanded:continue
                    if (HERE/"audits"/f"{r['split']}_F3_240_prefix{n}.json").exists():
                        demanded.add(k);continue
                    q={"task":r["task"],"split":r["split"],"n":n,"evidence_sha256":hashlib.sha256(body).hexdigest(),
                       "evidence_source":str(turn.relative_to(root)).replace("\\","/"),"source_run":u}
                    broker.publish_once(broker.OUT/"history_requests"/(broker.fingerprint(q)[:24]+".json"),q)
                    demanded.add(k)
                    print("ACTOR_HISTORY_REQUEST",k,u,flush=True)
            if closed:permanently_closed.add(u)
        if len(permanently_closed)<len(cases):time.sleep(35)
    print("Archived fixture core histories inspected",len(permanently_closed),"of",len(cases),flush=True)
