"""Queue a verified missing fixture history after an actual actor has requested it."""
import argparse
from hashlib import sha256
from pathlib import Path
import sys

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent))
from physics import broker


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--task",required=True)
    p.add_argument("--n",required=True,type=int,choices=range(1,9))
    p.add_argument("--actor-record",required=True,type=Path,
                   help="The archived model turn, attempt log, or terminal checkpoint requesting this history")
    args=p.parse_args()
    r=broker.registry()[args.task]
    case=broker.case(args.task,r["split"],args.n,"core")
    if case["family"]!="F3":raise SystemExit("This service handles contact physics")
    source=args.actor_record.resolve(strict=True)
    marker={"task":args.task,"split":r["split"],"n":args.n,"evidence_sha256":sha256(source.read_bytes()).hexdigest(),
            "evidence_source":source.name}
    path=broker.OUT/"history_requests"/(broker.fingerprint(marker)[:24]+".json")
    broker.publish_once(path,marker)
    print(path,flush=True)
