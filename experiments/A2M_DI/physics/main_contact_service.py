"""Collect main contact histories and execute submitted fixture operations in one resident Kit."""
import argparse
from collections import defaultdict
from pathlib import Path
import sys
import time
import traceback

HERE=Path(__file__).resolve().parent
sys.path[:0]=[str(HERE),str(HERE.parent)]
from config import FORKS,ROOT,SPLITS,parameters,save
from dispatch import dispatch,dispatch_lock
from isaac_capture import PROFILES,author,run_fork
from serve_intents import waiting


def next_fixture_group():
    by_group=defaultdict(list)
    for intent,case in waiting():
        if case["family"]=="F3":
            key=(case["split"],intent["arm"]!="core",intent["n"])
            by_group[key].append(intent["intent_id"])
    if not by_group:return [],None
    # Pilot closes first. A single operating condition per batch keeps admission
    # and monitor timing reproducible while histories are collected between jobs.
    group=min(by_group,key=lambda k:(k[0] not in ("dev","pilot"),k[0]!="pilot",-len(by_group[k]),k))
    return by_group[group][:80],group


def serve_one(app):
    ids,group=next_fixture_group()
    if not ids:return False
    try:
        with dispatch_lock():
            dispatch(app,ids,80)
    except OSError as ex:
        if getattr(ex,"winerror",None) not in (32,33,36) and ex.errno not in (11,13):raise
        return False
    print("CONTACT_OPERATIONS",group,len(ids),flush=True)
    return True


def acquire(app,split,n):
    out=ROOT/"private"/"F3"/split/f"hz240_prefix{n}"
    out.mkdir(parents=True,exist_ok=True)
    stage=out/f"fixture_{SPLITS[split]}.usda"
    layout=author(stage,split,range(SPLITS[split]),240)
    from isaacsim.core.version import get_version
    save(out/"runtime.json",{"isaac":list(get_version()),"hz":240,"forks":list(FORKS),
        "bases":SPLITS[split],"reset":"reopen authored USD; new World and PhysX contact/filter subscribers per fork"})
    for fork in FORKS:
        paths=[out/parameters(split,"F3",i)["base"]/profile/(fork+".json.gz")
               for i in range(SPLITS[split]) for profile in PROFILES]
        if all(p.is_file() for p in paths):continue
        if any(p.is_file() for p in paths):
            raise ValueError("Partial primary acquisition would overwrite preserved raw: "+str(out))
        run_fork(app,stage,layout,240,fork,out,n)
        # Genuine terminal operations may arrive while a complete fork battery is underway.
        serve_one(app)
    print("CONTACT_HISTORIES",split,n,flush=True)


def main():
    cli=argparse.ArgumentParser()
    cli.add_argument("--prefix",type=int,nargs="+",choices=range(2,9),default=list(range(2,9)))
    cli.add_argument("--splits",nargs="+",choices=("id","ood"),default=["id","ood"])
    cli.add_argument("--idle-minutes",type=int,default=3)
    args=cli.parse_args()
    sys.argv=sys.argv[:1]
    from isaacsim import SimulationApp
    app=SimulationApp({"headless":True,"multi_gpu":False,"width":320,"height":240,"extra_args":[
        "--/app/vulkan=false","--/app/extensions/registryEnabled=false","--/crashreporter/enabled=false"]})
    try:
        # Clear the initial pilot backlog before opening main secondary histories.
        for _ in range(12):
            if not serve_one(app):break
        for n in args.prefix:
            for split in args.splits:
                acquire(app,split,n)
                for _ in range(3):
                    if not serve_one(app):break
        last=time.monotonic()
        while time.monotonic()-last<args.idle_minutes*60:
            if serve_one(app):last=time.monotonic()
            else:time.sleep(4)
        print("MAIN CONTACT OPERATIONS DRAINED",flush=True)
    except BaseException:
        traceback.print_exc()
        raise
    finally:app.close()


if __name__=="__main__":main()
