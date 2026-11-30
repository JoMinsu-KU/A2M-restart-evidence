"""Dispatch frozen policy intents, executing each resume on a separate simulated plant instance."""
import argparse
from collections import defaultdict
from contextlib import contextmanager
import hashlib
from pathlib import Path
import sys
import traceback

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent))
sys.path.insert(0,str(HERE))
from physics import broker
from physics.config import FLOW_LIMIT,MAX_WORK_TRAVEL_MM,ROOT,load,parameters,save
from isaac_capture import author,run_fork
from hydraulic_capture import acquire
from verify_physics import PROFILES


def import_intents(path,split):
    import json
    ids=[]
    for line in path.read_text(encoding="utf8").splitlines():
        rec=json.loads(line)
        uid=rec["intent_id"]
        task=rec.get("task",rec.get("task_id"))
        broker.submit(uid,task,split,rec.get("prefix_physical_tests",rec.get("n",0)),
                      rec.get("arm","core"),rec["action"])
        ids.append(uid)
    return ids


def record_result(intent,raw_path):
    data=load(raw_path)
    if "sim_dispatch_intent" in data and data["sim_dispatch_intent"]!=intent["intent_id"]:
        raise ValueError("Replay bound to a different submitted intent")
    family=broker.registry()[intent["task_id"]]["family"]
    f="coupon_mm" if family=="F3" else "target_lpm"
    ix=data["field"].index(f)
    measured=[r[ix] for r in data["rows"] if 525<r[0]<=575]
    if len(measured)!=50:raise ValueError("Operation window missing")
    level=max(measured) if family=="F3" else min(measured)
    threshold=MAX_WORK_TRAVEL_MM if family=="F3" else FLOW_LIMIT[family]
    passed=level<=threshold if family=="F3" else level>=threshold
    if family=="F3":
        contacts=sum(r[data["field"].index("coupon_stop_events")] for r in data["rows"] if 525<r[0]<=575)
        if passed!=(contacts>0):raise ValueError("Retention displacement and engaged contact disagree")
    else: contacts=None
    obj={"intent_id":intent["intent_id"],"intent_sha256":broker.fingerprint(intent),"status":"executed",
        "action":"resume","command_count":1,"postcondition":passed,"measurement":level,"threshold":threshold,
        "unit":"mm" if family=="F3" else "L/min","window_count":len(measured),
        "window_global_s":[5.25+2*intent["n"],5.75+2*intent["n"]],"contact_events":contacts,
        "engine":"Isaac Sim PhysX rigid contact" if family=="F3" else "USD-linked hydraulic state integration",
        "raw_sha256":hashlib.sha256(raw_path.read_bytes()).hexdigest(),"raw_relative":raw_path.relative_to(ROOT).as_posix(),
        "acquisition":"new simulation dispatched after frozen intent; independent target monitor"}
    broker.publish_once(broker.OUT/"receipts"/(intent["intent_id"]+".json"),obj)


@contextmanager
def dispatch_lock():
    import msvcrt
    broker.OUT.mkdir(parents=True,exist_ok=True)
    with (broker.OUT/"worker.lock").open("a+b") as stream:
        if stream.tell()==0:stream.write(b"L");stream.flush()
        stream.seek(0)
        msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1)
        try:yield
        finally:
            stream.seek(0)
            msvcrt.locking(stream.fileno(),msvcrt.LK_UNLCK,1)


def usd_ports(task,stage_path):
    from pxr import Usd
    stage=Usd.Stage.Open(str(stage_path))
    if not stage:raise ValueError("Missing frozen native circuit stage")
    nodes=stage.GetPrimAtPath("/World/Ports").GetChildren()
    tree={}
    for n in nodes:
        rel=n.GetRelationship("circuit:children")
        tree[n.GetName()]=[p.name for p in rel.GetTargets()] if rel else []
    def terminal(prim):
        return stage.GetPrimAtPath("/World/Instruments/"+prim).GetRelationship("instrument:physicalPort").GetTargets()[0].name
    return {"primary":terminal("M1"),"probe":terminal("IndependentProbe"),"target":"Target" if "Target" in tree else "A",
            "operator":tree,"leaves":[n for n,k in tree.items() if not k]}


def dispatch(app,ids,batch_size):
    raw=broker.OUT/"raw"
    raw.mkdir(parents=True,exist_ok=True)
    by_group=defaultdict(list)
    jobs={}
    for uid in dict.fromkeys(ids):
        if broker.receipt(uid)["status"]!="queued":continue
        intent=load(broker.OUT/"intents"/(uid+".json"))
        if intent["action"]!="resume":raise ValueError("Queue includes a non-drive intent")
        desc=broker.case(intent["task_id"],intent["split"],intent["n"],intent["arm"])
        if (raw/(uid+".json.gz")).is_file():
            record_result(intent,raw/(uid+".json.gz"))
            continue
        by_group[(desc["split"],desc["family"],intent["n"],intent["arm"]!="core")].append(uid)
        jobs[uid]=(intent,desc)
    for (split,family,n,rescue),group in sorted(by_group.items()):
        fork="R0" if rescue else "counterfactual"
        for offset in range(0,len(group),batch_size):
            ids=group[offset:offset+batch_size]
            if family=="F3":
                stage=(broker.OUT/"stages")/(broker.fingerprint(ids)[:24]+".usda")
                stage.parent.mkdir(parents=True,exist_ok=True)
                selections=[(jobs[u][1]["index"],PROFILES[int(jobs[u][1]["variant"][1:])]) for u in ids]
                layout=author(stage,split,[],240,selections=selections)
                run_fork(app,stage,layout,240,fork,raw,n,dict(zip(layout,ids)))
            else:
                for u in ids:
                    intent,c=jobs[u]
                    p=parameters(split,family,c["index"])
                    v=int(c["variant"][1:])
                    doc=ROOT/"private"/family/split/p["base"]/f"v{v}.usda"
                    ports=usd_ports(c,doc)
                    capture=acquire(p,v,ports,240,fork,n,dispatch=True)
                    capture["sim_dispatch_intent"]=u
                    save(raw/(u+".json.gz"),capture)
            for u in ids:record_result(jobs[u][0],raw/(u+".json.gz"))
            print("Committed",len(ids),split,family,n,"rescue" if rescue else "core",flush=True)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--ids-file",type=Path,help="One already submitted opaque intent identifier per line")
    parser.add_argument("--intent-ledger",type=Path,help="Frozen decision JSONL for import+dispatch")
    parser.add_argument("--split",choices=("dev","pilot","id","ood"))
    parser.add_argument("--batch-size",type=int,default=64)
    args=parser.parse_args()
    if bool(args.ids_file)==bool(args.intent_ledger) or not 1<=args.batch_size<=160:parser.error("Specify one input and a bounded batch size")
    if args.intent_ledger and not args.split:parser.error("--split is required for ledger import")
    ids=import_intents(args.intent_ledger,args.split) if args.intent_ledger else args.ids_file.read_text(encoding="utf8").splitlines()
    sys.argv=sys.argv[:1]
    with dispatch_lock():
        from isaacsim import SimulationApp
        app=SimulationApp({"headless":True,"multi_gpu":False,"width":320,"height":240,"extra_args":[
            "--/app/vulkan=false","--/app/extensions/registryEnabled=false","--/crashreporter/enabled=false"]})
        try:
            dispatch(app,ids,args.batch_size)
            counts=defaultdict(int)
            for uid in ids:counts[broker.receipt(uid)["status"]]+=1
            print("DISPATCH FINISHED",dict(counts),flush=True)
            if set(counts)-{"no_drive","executed"}:raise ValueError("Incomplete dispatch")
        except BaseException:
            traceback.print_exc()
            raise
        finally:app.close()


if __name__=="__main__":main()
