"""One resident simulator for submitted fixture commands and actually requested diagnostic histories."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import re
import sys
import time
import traceback

HERE=Path(__file__).resolve().parent
sys.path[:0]=[str(HERE),str(HERE.parent)]
from physics import broker
from config import FORKS,ROOT,SPLITS,parameters,save
from dispatch import dispatch,dispatch_lock
from isaac_capture import PROFILES,author,run_fork
from serve_intents import waiting


def take_jobs():
    groups=defaultdict(list)
    for intent,case in waiting():
        if case["family"]!="F3":continue
        uid=intent["intent_id"]
        sent=(broker.OUT/"intents"/(uid+".json")).stat().st_mtime
        key=(case["split"],intent["n"],intent["arm"]!="core")
        groups[key].append((sent,uid))
    if not groups:return [],None
    for group in groups.values():group.sort()
    # Age ordering gives a small, slow-arriving history group bounded waiting time.
    key=min(groups,key=lambda k:groups[k][0])
    return [u for _,u in groups[key][:80]],key


def requested(histories,offsets,observed):
    for p in (broker.OUT/"history_requests").glob("*.json"):
        if p.name in observed:continue
        r=json.loads(p.read_bytes())
        c=broker.case(r["task"],r["split"],r["n"],"core")
        if c["family"]!="F3":raise ValueError("Non-fixture history in contact queue")
        histories.add((r["split"],r["n"]))
        observed.add(p.name)
    for p in (ROOT.parent/"logs").glob("main*-attempts.jsonl"):
        with p.open("r",encoding="utf8") as stream:
            stream.seek(offsets.get(p.name,0))
            while True:
                before=stream.tell();line=stream.readline()
                if not line:break
                try:r=json.loads(line)
                except json.JSONDecodeError:
                    stream.seek(before)
                    break
                if r.get("status")!="infrastructure_interruption":continue
                s=r.get("detail","").replace("\\","/")
                a=re.search(r"observations/prefix([1-8])/(id|ood)/([0-9a-f]{20})",s)
                b=re.search(r"(id|ood)_F3_240_prefix([1-8])",s)
                if a and broker.registry().get(a[3],{}).get("family")=="F3":
                    histories.add((a[2],int(a[1])))
                if b:histories.add((b[1],int(b[2])))
            offsets[p.name]=stream.tell()


def acquisition_step(app,split,n):
    """Reacquire one missing fork, retaining any complete data from an interrupted batch."""
    from isaacsim.core.version import get_version
    out=ROOT/"private"/"F3"/split/f"hz240_prefix{n}"
    out.mkdir(parents=True,exist_ok=True)
    for fork in FORKS:
        targets=[Path(parameters(split,"F3",i)["base"])/profile/(fork+".json.gz")
                 for i in range(SPLITS[split]) for profile in PROFILES]
        missing=[rel for rel in targets if not (out/rel).is_file()]
        if not missing:continue
        working=out if len(missing)==len(targets) else ROOT/"private/recovered_batches"/split/f"prefix{n}_{fork}"
        working.mkdir(parents=True,exist_ok=True)
        stage=working/f"fixture_{SPLITS[split]}.usda"
        layout=author(stage,split,range(SPLITS[split]),240)
        if not (out/"runtime.json").exists():
            save(out/"runtime.json",{"isaac":list(get_version()),"hz":240,"forks":list(FORKS),"bases":SPLITS[split],
                "reset":"reopen authored USD; new World and PhysX contact/filter subscribers per fork"})
        run_fork(app,stage,layout,240,fork,working,n)
        if working!=out:
            for rel in missing:
                target=out/rel
                if target.exists():raise ValueError("Concurrent writer touched preserved history")
                target.parent.mkdir(parents=True,exist_ok=True)
                (working/rel).replace(target)
        print("REQUESTED_HISTORY",split,n,fork,flush=True)
        return True
    return False


def main():
    cli=argparse.ArgumentParser()
    cli.add_argument("--idle-minutes",type=int,default=15)
    args=cli.parse_args()
    sys.argv=sys.argv[:1]
    from isaacsim import SimulationApp
    app=SimulationApp({"headless":True,"multi_gpu":False,"width":320,"height":240,"extra_args":[
        "--/app/vulkan=false","--/app/extensions/registryEnabled=false","--/crashreporter/enabled=false"]})
    last=time.monotonic();offsets={};histories=set();observed=set();previous_history=last-60
    try:
        while time.monotonic()-last < 60*args.idle_minutes:
            if (broker.OUT/"contact_release.request").exists():break
            requested(histories,offsets,observed)
            histories={k for k in histories if not (ROOT/"audits"/f"{k[0]}_F3_240_prefix{k[1]}.json").exists()}
            ids,key=take_jobs()
            if ids:
                if key[1]>1 and not (ROOT/"audits"/f"{key[0]}_F3_240_prefix{key[1]}.json").exists():
                    histories.add((key[0],key[1]))
                with dispatch_lock():dispatch(app,ids,80)
                last=time.monotonic()
                print("DEMAND_OPERATIONS",key,len(ids),flush=True)
            if histories and (not ids or time.monotonic()-previous_history>60):
                split,n=min(histories,key=lambda item:(item[1],item[0]))
                if acquisition_step(app,split,n):last=time.monotonic()
                previous_history=time.monotonic()
            elif not ids:time.sleep(4)
        print("DEMAND CONTACT SERVICE RELEASED",flush=True)
    except BaseException:
        traceback.print_exc()
        raise
    finally:app.close()


if __name__=="__main__":main()
