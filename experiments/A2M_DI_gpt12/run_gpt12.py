"""Run the frozen 12-configuration supplemental comparison on the original public MCP interface."""
import argparse
import concurrent.futures
import copy
import gzip
import hashlib
import json
import os
import sys
import time
from pathlib import Path

import requests
from jsonschema import ValidationError, validate

HERE = Path(__file__).resolve().parent
ORIGINAL = HERE.parent / "A2M_DI"
sys.path.insert(0, str(ORIGINAL / "tools"))
import model_run

MODEL = "gpt-5-mini-2025-08-07"
ENDPOINT = "https://api.openai.com/v1/chat/completions"
LOCK = HERE / "protocol.json"
SESSION_CONFIG = Path(os.environ["LOCALAPPDATA"]) / "A2M" / "diecast-twin" / ".env"


def config():
    lines = SESSION_CONFIG.read_text(encoding="utf-8-sig").splitlines()
    settings = {}
    for line in lines:
        if "=" in line and not line.lstrip().startswith("#"):
            k,v = line.split("=",1)
            settings[k.strip()] = v.strip().strip('"').strip("'")
    if settings.get("OPENAI_MODEL", "gpt-5-mini") not in (MODEL,"gpt-5-mini"):
        raise ValueError("Configured model does not match the study lock")
    return settings["OPENAI_API_KEY"]


def store(path, data):
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    payload = (model_run.canonical(data)+"\n").encode("utf-8")
    tmp.write_bytes(gzip.compress(payload,mtime=0) if path.suffix==".gz" else payload)
    tmp.replace(path)


def load(path):
    raw = path.read_bytes()
    return json.loads(gzip.decompress(raw) if path.suffix==".gz" else raw)


def file_sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def make_request(messages, schema, strip_length):
    grammar = copy.deepcopy(schema)
    if strip_length:
        for name in ("reason","missing"):
            grammar["properties"][name].pop("maxLength", None)
    return {"model":MODEL, "messages":messages,"store":False,"reasoning_effort":"low",
            "max_completion_tokens":2048,"service_tier":"default",
            "response_format":{"type":"json_schema","json_schema":{"name":"inspection","strict":True,"schema":grammar}}}


def transmit(payload, destination):
    h = model_run.sha(payload)
    if destination.exists():
        archived = load(destination)
        if archived["request_sha256"] != h:
            raise ValueError("Previously saved request differs: "+str(destination))
        return archived
    headers = {"Authorization":"Bearer "+config(),"Content-Type":"application/json"}
    for i in range(4):
        started = time.time()
        # HTTP credentials live only in memory and are never part of a saved request.
        try:
            r = requests.post(ENDPOINT,json=payload,headers=headers,timeout=(12,125),allow_redirects=False)
        except requests.RequestException as e:
            store(destination.parent/(destination.name+f".transport-{time.time_ns()}.json"),
                  {"request_sha256":h,"error":type(e).__name__,"started":started})
            if i==3: raise RuntimeError("Network error: "+type(e).__name__) from None
            time.sleep(2**i);continue
        if r.status_code != 200:
            try:
                err = r.json()["error"]
            except (ValueError,KeyError,TypeError):
                err = {}
            safe = {"http":r.status_code,"code":err.get("code"),"param":err.get("param"),
                    "type":err.get("type"),"id":r.headers.get("x-request-id"),"request_sha256":h}
            if r.status_code==400:
                safe["schema_error"] = str(err.get("message","")).replace(headers["Authorization"][7:],"[redacted]")[:700]
            store(destination.parent/(destination.name+f".http-{time.time_ns()}.json"),safe)
            if r.status_code in (408,429,500,502,503,504) and err.get("code")!="insufficient_quota" and i<3:
                try: delay=float(r.headers.get("retry-after",0))
                except ValueError: delay=0
                time.sleep(min(60,max(2**(i+1),delay)));continue
            raise RuntimeError(json.dumps(safe))
        data = r.json()
        if data.get("model")!=MODEL:
            raise RuntimeError("Provider returned an unexpected model snapshot")
        result = {"request_sha256":h,"request":payload,"response":data,"started":started,
                  "finished":time.time(),"provider_request_id":r.headers.get("x-request-id")}
        store(destination,result)
        return result


def parsed_result(archived, schema):
    response = archived["response"]
    choice = response["choices"][0]
    brief = {"usage":response["usage"],"provider_id":response["id"],"finish_reason":choice["finish_reason"],
             "request_sha256":archived["request_sha256"],"elapsed":archived["finished"]-archived["started"]}
    if choice["finish_reason"] != "stop" or choice["message"].get("refusal"):
        return dict(brief,status="no_decision")
    try:
        output = json.loads(choice["message"]["content"]); validate(output,schema)
    except (ValueError,ValidationError) as error:
        return dict(brief,status="invalid_model_output",detail=str(error)[:450])
    return dict(brief,status="ok",parsed=output)


def schedule():
    source = ORIGINAL/"analysis/scale_control/jobs.jsonl"
    old = [json.loads(x) for x in source.read_bytes().splitlines()]
    jobs=[]
    for r in old:
        if r["experiment"]!="core":continue
        if r["variant"] not in ("V2","V3") or r["repeat"]!=0:
            raise ValueError("Source cohort changed")
        rid = model_run.sha(["gpt12-v1",MODEL,r["run"]])[:24]
        jobs.append(dict(r,run=rid,source_run=r["run"],model=MODEL))
    if len(jobs)!=48 or len({r["base"] for r in jobs})!=12 or len({r["task"] for r in jobs})!=24:
        raise ValueError("Unbalanced source cohort")
    return jobs


def prepare():
    if LOCK.exists():return load(LOCK)
    jobs=schedule()
    smoke_schema=model_run.schema(["alpha","beta"],["rec_neutral"])
    smoke_messages=[{"role":"user","content":"Transport test only. Select alpha. Use no evidence and leave reason and missing empty."}]
    strip=False
    try:
        result=transmit(make_request(smoke_messages,smoke_schema,False),HERE/"control/interface.json.gz")
    except RuntimeError as exc:
        if 'maxLength' not in str(exc) or '"http": 400' not in str(exc):raise
        strip=True
        result=transmit(make_request(smoke_messages,smoke_schema,True),HERE/"control/interface.json.gz")
    if parsed_result(result,smoke_schema).get("parsed",{}).get("choice")!="alpha":
        raise RuntimeError("Neutral transport check failed")
    paths=["tools/model_run.py","tools/measurements.py","finite/native_contract.py",
           "analysis/scale_control/jobs.jsonl","analysis/scale_control/protocol.json"]
    lock={"kind":"supplemental exploratory GPT transfer after all earlier main results were known",
          "model":MODEL,"temperature":"provider default","seed":"not submitted","reasoning_effort":"low",
          "max_completion_tokens_including_reasoning":2048,"action_budget":{"model_turns":12,"instrument_probes":8},
          "strip_unsupported_maxLength_from_wire_only":strip,"offline_schema":"unmodified di-agent-3",
          "conditions":"Original model_run.core, no named-test direction. Same public AAS, tools and initial observations. L1 adds only the original asset ledger.",
          "primary_comparison":"paired counts of any verified independent probe, first choice, correct decision, supported correct decision, wrong resume and handoff; cluster is base, two states per base",
          "selection":"unchanged 12 bases, 24 tasks (V2,V3), L0/L1, repeat 0; four configurations per family",
          "sampling_note":"One independent dialogue per condition; ledger differences descriptive. No R0-R3 forced disclosure, no adaptive case selection.",
          "locked_utc":time.strftime("%Y-%m-%dT%H:%M:%SZ",time.gmtime()),"jobs_sha256":model_run.sha(jobs),
          "inputs":{rel:file_sha(ORIGINAL/rel) for rel in paths},
          "driver_sha256":file_sha(Path(__file__)),"interface_response_id":result["response"]["id"]}
    store(HERE/"jobs.json",jobs);store(LOCK,lock)
    return lock


def run_all(workers):
    lock=prepare()
    jobs=load(HERE/"jobs.json")
    if model_run.sha(jobs)!=lock["jobs_sha256"] or lock["driver_sha256"]!=file_sha(Path(__file__)):
        raise ValueError("Frozen schedule or execution code has changed")
    for rel,expected in lock["inputs"].items():
        if file_sha(ORIGINAL/rel)!=expected: raise ValueError("Frozen input changed: "+rel)

    def recorded_query(row,messages,output_schema,rng,turn):
        request=make_request(messages,output_schema,lock["strip_unsupported_maxLength_from_wire_only"])
        dest=HERE/"responses"/row["run"]/f"{turn}.json.gz"
        return parsed_result(transmit(request,dest),output_schema)

    # Original core supplies every prompt, tool choice, MCP dispatch and stopping rule.
    # Only the model transport is replaced. Offline physical scoring is a separate step.
    model_run.recorded_query=recorded_query
    def run(job):
        path=HERE/"traces"/(job["run"]+".json.gz")
        if path.exists():
            if load(path)["job"]!=job:raise ValueError("Saved job changed")
            return
        started=time.time()
        result=model_run.core(job)
        result.update(job=job,started=started,finished=time.time(),model_snapshot=MODEL,
                      prompt_revision=model_run.PROMPT_REV)
        store(path,result)
        print(job["run"],job["family"],job["policy"],result["status"],flush=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        for _ in pool.map(run,jobs):pass


if __name__=="__main__":
    args=argparse.ArgumentParser(description=__doc__)
    args.add_argument("command",choices=("prepare","run"))
    args.add_argument("--workers",type=int,choices=range(1,9),default=4)
    a=args.parse_args()
    if a.command=="prepare":print(json.dumps(prepare(),indent=2))
    else:run_all(a.workers)
