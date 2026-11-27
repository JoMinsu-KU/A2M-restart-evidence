"""Drain already-submitted simulator intents during a study, bounded by host memory and wall time."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import ctypes
import json
from pathlib import Path
import subprocess
import sys
import time

HERE=Path(__file__).resolve().parent
sys.path[:0]=[str(HERE),str(HERE.parent)]
from physics import broker
from physics.config import load,save
from dispatch import dispatch_lock
from dispatch_flow_cpu import execute


class Memory(ctypes.Structure):
    _fields_=[("length",ctypes.c_uint32),("load",ctypes.c_uint32)]+[
        (name,ctypes.c_uint64) for name in ("total_physical","free_physical","total_page","free_page",
                                            "total_virtual","free_virtual","extended")]


def capacity():
    m=Memory();m.length=ctypes.sizeof(m)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):raise OSError("Can't read host memory capacity")
    return m.free_physical/2**30,m.free_page/2**30


@contextmanager
def hydraulic_lock():
    """An independent worker can operate disjoint F1/F2 intents while the fixture is stepping."""
    import msvcrt
    with (broker.OUT/"hydraulic-worker.lock").open("a+b") as stream:
        if stream.tell()==0:stream.write(b"H");stream.flush()
        stream.seek(0)
        msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1)
        try:yield
        finally:
            stream.seek(0)
            msvcrt.locking(stream.fileno(),msvcrt.LK_UNLCK,1)


def waiting():
    jobs=[]
    for path in (broker.OUT/"intents").glob("*.json"):
        if not (broker.OUT/"receipts"/path.name).is_file():
            intent=load(path)
            if intent["action"]=="resume":
                desc=broker.registry()[intent["task_id"]]
                jobs.append((intent,desc))
    # Finish development/pilot before allocating best-effort holdout jobs.
    return sorted(jobs,key=lambda x:(x[0]["split"] not in ("dev","pilot"),x[0]["split"]!="pilot",x[0]["intent_id"]))


def launcher(root,ids):
    suite=broker.OUT/"batches"
    suite.mkdir(parents=True,exist_ok=True)
    tag=broker.fingerprint(ids)[:20]
    ledger=suite/(tag+".txt")
    ledger.write_text("\n".join(ids)+"\n",encoding="utf8")
    output=(suite/(tag+".log")).open("w",encoding="utf8")
    proc=subprocess.Popen([str(root),str(HERE/"dispatch.py"),"--ids-file",str(ledger),"--batch-size","80"],
                          stdout=output,stderr=subprocess.STDOUT)
    output.close()
    print("Native batch",tag,len(ids),flush=True)
    return proc,tag


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--minutes",type=int,default=180)
    cli.add_argument("--native-after",type=Path,help="Let a priority acquisition finish before starting another Kit")
    cli.add_argument("--native-after-text",default="Simulation App Shutting Down")
    cli.add_argument("--max-batch",type=int,default=640)
    cli.add_argument("--isaac-python",type=Path,help="Standalone Isaac Sim 4.5 Python launcher")
    cli.add_argument("--independent-hydraulic-worker",action="store_true",
                     help="Use a separate hydraulic lock when a distinct service owns only fixture intents")
    args=cli.parse_args()
    stop=time.monotonic()+60*args.minutes
    runner=args.isaac_python or next(Path("C:/isaacsim").glob("*/python.bat"),None)
    if runner is None or not runner.is_file():
        cli.error("Supply your Isaac Sim 4.5 launcher via --isaac-python")
    cmd_stop=broker.OUT/"drain.stop"
    proc=None
    batch=None
    bad=set()
    while time.monotonic()<stop or proc:
        if proc and proc.poll() is not None:
            log=(broker.OUT/"batches"/(batch+".log")).read_text(encoding="utf8",errors="replace")
            if proc.returncode or "DISPATCH FINISHED" not in log:
                bad.add(batch);print("Native batch incomplete; preserved raw/log",batch,flush=True)
            proc=None
        jobs=waiting()
        flow=[j["intent_id"] for j,c in jobs if c["family"]!="F3"]
        if flow and (not proc or args.independent_hydraulic_worker):
            try:
                lock=hydraulic_lock if args.independent_hydraulic_worker else dispatch_lock
                with lock(),ThreadPoolExecutor(3) as pool:
                    completed=sum(pool.map(execute,flow))
                print("CPU dispatched",completed,flush=True)
            except OSError as exc: print("Worker lock or I/O busy",str(exc)[:110],flush=True)
        native=[j["intent_id"] for j,c in jobs if c["family"]=="F3"][:args.max_batch]
        ready=(args.native_after is None or (args.native_after.exists() and
            args.native_after_text in args.native_after.read_text(encoding="utf8",errors="replace")))
        dram,commit=capacity()
        if native and ready and not proc and dram>=7.5 and commit>=11.:
            if broker.fingerprint(native)[:20] not in bad:proc,batch=launcher(runner,native)
        pending=Counter((j["split"],c["family"]) for j,c in jobs)
        save(broker.OUT/"drain-status.json",{"pending":{str(k):v for k,v in pending.items()},
            "kit_batch":batch if proc else None,"free_physical_gib":dram,"free_commit_gib":commit,
            "priority_acquisition_complete":ready,"timestamp":time.time()})
        if cmd_stop.exists() and not proc:break
        time.sleep(12)
