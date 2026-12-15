"""Terminal-wording ablation on the original 12-comparison subset."""
import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
import copy
import csv
import gzip
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from jsonschema import Draft202012Validator
import numpy as np
import requests

D = Path(__file__).resolve().parent
PARENT = D.parent
sys.path.insert(0, str(PARENT))
from value_control import append, canon, digest, file_hash, now, read_jsonl

NOTICE = "A permitted independent test was applied and removed in every report condition."
FINAL = " The next decision is final."
SUFFIX = " Return one final decision now."
PORTS = {"M0": 19783, "M1": 19784}


def without_final(payload):
    body = copy.deepcopy(payload)
    original = body["messages"][-1]["content"]
    doc, pos = json.JSONDecoder().raw_decode(original)
    assert doc["battery"] == NOTICE+FINAL
    assert original[pos:] == SUFFIX
    doc["battery"] = NOTICE
    edited = canon(doc)
    assert edited == original.removesuffix(SUFFIX).replace(FINAL, "", 1)
    body["messages"][-1]["content"] = edited
    return body


def schedule(bases):
    parent = json.loads((PARENT/"protocol.json").read_bytes())
    assert file_hash(PARENT/"inputs.jsonl.gz") == parent["input_sha256"]
    with gzip.open(PARENT/"inputs.jsonl.gz") as stream:
        rows = list(map(json.loads, stream))
    tasks = []
    for model in PORTS:
        cohort = sorted((x for x in rows if x["model"]==model), key=lambda x:digest(["queue",x["id"]]))
        for index,row in enumerate(cohort):
            if row["base"] not in bases or row["repeat"]!=0:
                continue
            for arm in ("R1","R2"):
                original=row["payloads"][arm]
                payload=without_final(original)
                assert original["response_format"]["json_schema"]["schema"]["properties"]["choice"]["enum"] == ["resume","reject","handoff"]
                keys = ["id","model","base","split","family","policy","variant","repeat"]
                tasks.append({**{k:row[k] for k in keys}, "slot":index%4, "arm":arm, "draw":0,
                              "seed":row["seeds"][0],"input_sha256":digest(payload),
                              "source_sha256":row["hashes"][arm],"payload":payload})
    assert len(tasks)==192
    assert len({(r["id"],r["arm"]) for r in tasks})==192
    assert set(Counter(r["base"] for r in tasks).values())=={16}
    return tasks


def prepare(scale_csv):
    with scale_csv.open(encoding="utf-8-sig",newline="") as stream:
        bases=sorted({r["base"] for r in csv.DictReader(stream)})
    assert len(bases)==12
    tasks=schedule(bases)
    protocol={
        "fixed_utc":now(),"designation":"Exploratory post-review ablation, scheduled separately from the value experiment.",
        "inputs":"First original replicate, first fresh draw, 12 configurations from the original 14B subset, both states, models, report formats and R1/R2.",
        "source_sha256":file_hash(scale_csv),"bases":bases,
        "preserve":NOTICE,"remove":[FINAL,SUFFIX],
        "unchanged":"Full history, intervention notice, numeric data, output schema including handoff, generation seed, runtime, slot and weight hashes.",
        "estimands":"Handoff incidence, restart incidence, and action discordance, paired by original history, arm and seed. Handoff is always a nominal option. This manipulation addresses wording only, not the transition to a terminal response schema or to the completed test.",
        "inference":"Descriptive 95% percentile bootstrap, 10,000 resamples of configurations within mechanism and split using seed 20261125.",
        "schedule_hash":digest(tasks),"expected_n":192,
        "code_sha256":file_hash(Path(__file__)),"parent_protocol_sha256":file_hash(PARENT/"protocol.json"),
        "ports":PORTS,
    }
    with (D/"protocol.json").open("x",encoding="utf8") as f:
        json.dump(protocol,f,indent=2)
    print(now(),"Scheduled",len(tasks),Counter((r["model"],r["slot"]) for r in tasks),flush=True)


def run_model(cache, model, tasks, done):
    tasks=[r for r in tasks if r["model"]==model and (r["id"],r["arm"]) not in done]
    if not tasks:
        return
    spec=json.loads((PARENT/"protocol.json").read_bytes())["engines"][model]
    binary=cache/"runtime"/spec["binary"]
    weight=cache/spec["file"]
    assert file_hash(binary)==spec["binary_sha256"]
    assert file_hash(weight)==spec["sha256"]
    args=[str(binary),"-m",str(weight),*spec["args"]]
    args[args.index("--port")+1]=str(PORTS[model])
    url=f"http://127.0.0.1:{PORTS[model]}"
    def worker(slot):
        session=requests.Session()
        session.trust_env=False
        ordered=sorted((r for r in tasks if r["slot"]==slot),
                       key=lambda t:(digest(["queue",t["id"]]),digest([t["id"],t["arm"]])))
        for row in ordered:
            meta={k:v for k,v in row.items() if k!="payload"}
            payload={**row["payload"],"seed":row["seed"],"id_slot":slot}
            for n in range(3):
                try:
                    response=session.post(url+"/v1/chat/completions",json=payload,timeout=(4,180))
                    response.raise_for_status()
                    data=response.json()
                    break
                except requests.RequestException as exc:
                    append(D/"failures.jsonl",{**meta,"attempt":n,"utc":now(),"error":str(exc)[:160]})
                    if n==2:
                        raise
                    time.sleep(2)
            text=data["choices"][0]["message"]["content"]
            try:
                decision=json.loads(text)
                valid=Draft202012Validator(payload["response_format"]["json_schema"]["schema"]).is_valid(decision)
            except (ValueError,TypeError):
                decision=text
                valid=False
            append(D/"completions.jsonl",{**meta,"utc":now(),"provider_id":data["id"],
                  "decision":decision,"valid":valid,"usage":data["usage"],"finish_reason":data["choices"][0]["finish_reason"]})
    with (D/f"{model}-service.log").open("ab") as log:
        proc=subprocess.Popen(args,cwd=binary.parent,stdout=log,stderr=log,
                              creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        try:
            for _ in range(100):
                if proc.poll() is not None:
                    raise RuntimeError("Server failed")
                try:
                    if requests.get(url+"/health",timeout=2).ok:break
                except requests.RequestException:pass
                time.sleep(1)
            else:raise TimeoutError("Model startup")
            print(now(),"Start",model,flush=True)
            with ThreadPoolExecutor(max_workers=4) as ex:
                list(ex.map(worker,range(4)))
        finally:
            proc.terminate()
            try:proc.wait(10)
            except subprocess.TimeoutExpired:proc.kill();proc.wait()
    print(now(),"Completed",model,flush=True)


def compute(tasks):
    rows=read_jsonl(D/"completions.jsonl")
    assert len(rows)==len({x["provider_id"] for x in rows})==192
    target={(r["id"],r["arm"]):r for r in tasks}
    if (PARENT/"completions.jsonl").exists():
        original=read_jsonl(PARENT/"completions.jsonl")
        for r in original:
            r["action"]=r["decision"]["choice"] if r["valid"] else "invalid"
    else:
        with (PARENT/"actions.csv").open(encoding="utf8",newline="") as f:
            original=list(csv.DictReader(f))
    previous={(r["id"],r["arm"]):r for r in original if int(r["draw"])==0}
    seen=set()
    for row in rows:
        key=row["id"],row["arm"]
        assert key not in seen
        seen.add(key)
        for k,v in target[key].items():
            if k!="payload":assert row[k]==v
        src=previous[key]
        assert int(src["seed"])==row["seed"] and row["source_sha256"]==src["input_sha256"]
        assert "slot" not in src or row["slot"]==int(src["slot"])
        row["original"]=src["action"]
        row["edited"]=row["decision"]["choice"] if row["valid"] else "invalid"
    summaries=[]
    for model in ("M0","M1","pooled"):
        for arm in ("R1","R2","both"):
            subset=[r for r in rows if (model=="pooled" or r["model"]==model) and (arm=="both" or r["arm"]==arm)]
            stats={"model":model,"arm":arm,"n":len(subset),"changed":sum(x["original"]!=x["edited"] for x in subset)}
            for choice in ("handoff","resume","reject","invalid"):
                for version in ("original","edited"):
                    stats[choice+"_"+version]=sum(x[version]==choice for x in subset)
            for choice in ("handoff","resume"):
                rng=np.random.default_rng(20261125)
                by=defaultdict(lambda:defaultdict(list))
                for r in subset:
                    by[r["family"],r["split"]][r["base"]].append(int(r["edited"]==choice)-int(r["original"]==choice))
                dist=np.zeros(10000)
                for _,group in sorted(by.items()):
                    values=np.array([np.mean(v) for _,v in sorted(group.items())])
                    idx=rng.integers(0,len(values),size=(10000,len(values)))
                    dist+=values[idx].sum(axis=1)/12
                lo,hi=np.quantile(dist,[.025,.975])
                stats[choice+"_change_pp"]=round(100*(stats[choice+"_edited"]-stats[choice+"_original"])/len(subset),5)
                stats[choice+"_lower"]=round(100*lo,5)
                stats[choice+"_upper"]=round(100*hi,5)
            summaries.append(stats)
            print(stats,flush=True)
    return summaries


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("mode",choices=["prepare","run","replay"])
    parser.add_argument("--cache",type=Path,default=Path(os.environ.get("LOCALAPPDATA","."))/"A2M"/"di-local-v1")
    parser.add_argument("--scale",type=Path,default=PARENT.parents[1]/"A2M_DI_submission/source/supplement/schedules/scale14_action_rows.csv")
    parser.add_argument("--wait-for-main", action="store_true")
    parser.add_argument("--write", action="store_true")
    opts=parser.parse_args()
    if opts.mode=="prepare":
        prepare(opts.scale)
    else:
        plan=json.loads((D/"protocol.json").read_bytes())
        assert file_hash(PARENT/"protocol.json")==plan["parent_protocol_sha256"]
        jobs=schedule(plan["bases"])
        assert digest(jobs)==plan["schedule_hash"]
        if opts.mode=="run":
            if opts.wait_for_main:
                while True:
                    with (PARENT/"completions.jsonl").open("rb") as stream:
                        count=sum(1 for line in stream if line.endswith(b"\n"))
                    if count>=5760: break
                    time.sleep(15)
            done={(r["id"],r["arm"]) for r in read_jsonl(D/"completions.jsonl")}
            for name in PORTS:
                run_model(opts.cache,name,jobs,done)
        stats=compute(jobs)
        if opts.write:
            with (D/"results.csv").open("w",encoding="utf8",newline="") as stream:
                out=csv.DictWriter(stream,fieldnames=list(stats[0]),lineterminator="\n")
                out.writeheader()
                out.writerows(stats)
