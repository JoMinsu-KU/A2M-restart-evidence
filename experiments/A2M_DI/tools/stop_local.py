"""Release only this study's recorded, loopback-only llama.cpp processes."""
import argparse
import json
from pathlib import Path
import psutil
from local_models import CACHE

def stop(name):
    root=Path(__file__).resolve().parents[1]
    p=root/"logs"/(name+"-service.json")
    if not p.exists():return
    doc=json.loads(p.read_bytes())
    try:proc=psutil.Process(doc["pid"])
    except psutil.NoSuchProcess:return
    args=proc.cmdline()
    if (not args or Path(args[0]).resolve()!=Path(doc["args"][0]).resolve()
            or not Path(args[0]).resolve().is_relative_to((CACHE/"runtime").resolve())
            or args[1:]!=doc["args"][1:] or args[args.index("--host")+1]!="127.0.0.1"
            or args[args.index("--alias")+1]!=name+"-di"):
        raise ValueError("process identity differs from the recorded study service")
    proc.terminate()
    proc.wait(timeout=30)
    print("released",name,doc["pid"])
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("name",nargs="+",choices=["qwen","granite","phi","qwen14"])
    for n in p.parse_args().name:stop(n)
