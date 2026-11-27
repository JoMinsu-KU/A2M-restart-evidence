"""Loopback-only research transport, with raw response retention and schema validation."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import time
import requests
from jsonschema import validate, ValidationError
from local_models import MODELS

ROOT=Path(__file__).resolve().parents[1]
ROUTES={"M0":("qwen",18321),"M1":("granite",18322)}

def canonical(value):
    return json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False)
def sha(value): return hashlib.sha256(canonical(value).encode()).hexdigest()
def atomic(path,obj):
    path.parent.mkdir(exist_ok=True,parents=True)
    temp=path.with_suffix(path.suffix+".tmp")
    temp.write_text(canonical(obj)+"\n",encoding="utf8")
    temp.replace(path)
def query(slot,messages,schema,seed,max_tokens=160):
    name,port=ROUTES[slot]
    payload={"model":name+"-di","messages":messages,"temperature":0.35,"top_p":0.95,"seed":int(seed)%2147483647,
             "max_tokens":max_tokens,"response_format":{"type":"json_schema","json_schema":{"name":"response","strict":True,"schema":schema}}}
    attempts=[]
    for i in range(3):
        t=time.time()
        try:
            r=requests.post(f"http://127.0.0.1:{port}/v1/chat/completions",json=payload,timeout=(4,240))
            data=r.json()
            attempts.append({"started":t,"elapsed":time.time()-t,"status":r.status_code,"provider":data})
            if r.status_code in (408,429,502,503,504) and i<2:
                time.sleep(1+i);continue
            r.raise_for_status()
            raw=data["choices"][0]["message"]["content"]
            try:
                parsed=json.loads(raw)
                validate(parsed,schema)
            except (ValueError,ValidationError) as exc:
                return {"status":"invalid_model_output","reason":str(exc)[:300],"attempts":attempts,"request":payload}
            return {"status":"ok","parsed":parsed,"attempts":attempts,"request":payload}
        except (requests.RequestException,KeyError,IndexError,ValueError) as exc:
            attempts.append({"started":t,"elapsed":time.time()-t,"exception":type(exc).__name__,"message":str(exc)[:500]})
            if isinstance(exc,(requests.ConnectionError,requests.Timeout)) and i<2:
                time.sleep(1+i);continue
            break
    return {"status":"infrastructure_failure","attempts":attempts,"request":payload}

def smoke(slot):
    name,_=ROUTES[slot]
    dest=ROOT/"smoke"/slot
    schema={"type":"object","properties":{"handle":{"type":"string","enum":["alpha","beta"]}},"required":["handle"],"additionalProperties":False}
    def worker(i):
        path=dest/f"{i:02}.json"
        if path.exists() and json.loads(path.read_bytes()).get("status")=="ok":return
        choice=["alpha","beta"][i%2]
        messages=[{"role":"system","content":"Test interface only. Return the requested handle as JSON."},
                  {"role":"user","content":f"Requested handle {choice}. Connection test {i}."}]
        record=query(slot,messages,schema,20261125+i,36)
        record["snapshot"]=MODELS[name][1]
        record["weights"]=MODELS[name][3]
        atomic(path,record)
    with ThreadPoolExecutor(4) as pool: list(pool.map(worker,range(10)))
    records=[json.loads(p.read_bytes()) for p in sorted(dest.glob("[0-9][0-9].json"))]
    print(slot,len(records),sum(r["status"]=="ok" for r in records))
    if len(records)!=10 or any(r["status"]!="ok" for r in records): raise SystemExit(3)
if __name__=="__main__":
    cli=argparse.ArgumentParser();cli.add_argument("slot",choices=ROUTES);smoke(cli.parse_args().slot)
