"""Start only a loopback inference process and save its PID and console log."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import time
import requests
from local_models import CACHE, MODELS

def launch(name, slots=4, port=None):
    if port is None: port={"qwen":18321,"granite":18322}[name]
    logs=Path(__file__).resolve().parents[1]/"logs"
    logs.mkdir(exist_ok=True)
    url=f"http://127.0.0.1:{port}"
    alias=name+"-di"
    try:
        resp=requests.get(url+"/v1/models",timeout=2)
        if resp.ok and any(m["id"]==alias for m in resp.json().get("data",[])):
            print("already ready",alias);return
        raise RuntimeError(f"port {port} is occupied")
    except requests.ConnectionError:
        pass
    binary=next((CACHE/"runtime").rglob("llama-server.exe"))
    weights=CACHE/MODELS[name][2]
    if not weights.is_file(): raise FileNotFoundError(weights)
    cmd=[str(binary),"-m",str(weights),"--alias",alias,"--host","127.0.0.1","--port",str(port),
         "-np",str(slots),"-c",str(8192*slots),"-ngl","99","--no-webui","--no-warmup",
         "--metrics","--jinja","--threads","4","-b","1024","-ub","256"]
    with (logs/(name+"-service.log")).open("ab") as log:
        proc=subprocess.Popen(cmd,stdin=subprocess.DEVNULL,stdout=log,stderr=log,cwd=binary.parent,
                               creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    (logs/(name+"-service.json")).write_text(json.dumps({"pid":proc.pid,"port":port,"snapshot":MODELS[name][1],
                        "weight_sha256":MODELS[name][3],"alias":alias,"args":cmd},indent=2))
    for _ in range(120):
        if proc.poll() is not None: raise RuntimeError(f"llama-server exited {proc.returncode}, see log")
        try:
            if requests.get(url+"/health",timeout=2).ok: print("ready",alias,proc.pid);return
        except requests.RequestException: pass
        time.sleep(1)
    proc.terminate()
    raise TimeoutError("local server initialization timeout")

if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("name",choices=tuple(MODELS))
    cli.add_argument("--slots",type=int,default=4)
    a=cli.parse_args()
    launch(a.name,a.slots)
