"""Value-swap and seed controls for the 960 archived V2/V3 checkpoints."""
import argparse
import collections
import concurrent.futures
import copy
import datetime
import gzip
import hashlib
import json
import os
from pathlib import Path
import subprocess
import threading
import time

import requests
from jsonschema import Draft202012Validator

HERE = Path(__file__).resolve().parent
MODEL_NAMES = {"M0": "qwen", "M1": "granite"}
PORTS = {"M0": 19781, "M1": 19782}
ARMS = ("R1", "R2", "swap")
LOCK = threading.Lock()
SEED_DOMAIN = "value-control-20261215-v1"


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def canon(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def digest(value):
    return hashlib.sha256(canon(value).encode()).hexdigest()


def file_hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def append(path, row):
    with LOCK, path.open("a", encoding="utf8", newline="\n") as stream:
        stream.write(canon(row) + "\n")


def read_jsonl(path):
    if not path.exists():
        return []
    with path.open(encoding="utf8") as f:
        return [json.loads(line) for line in f]


def swap_values(factual, twin):
    """Copy only the independent response values. Preserve the recipient record ID."""
    out = copy.deepcopy(factual)
    original = out["messages"][-1]["content"]
    doc, end = json.JSONDecoder().raw_decode(original)
    other = json.JSONDecoder().raw_decode(twin["messages"][-1]["content"])[0]
    assert original[:end] == canon(doc)
    assert doc["report"][1]["kind"] == other["report"][1]["kind"] == "independent_response"
    record, donor = (d["report"][1]["record"] for d in (doc, other))
    assert [t for t, _ in record["observations"]] == [t for t, _ in donor["observations"]]
    change = {"feature", "observations"}
    if "reference_position_mm" in record:
        change.add("reference_position_mm")
    assert record.keys() == donor.keys()
    assert {k for k in record if k != "id" and record[k] != donor[k]} == change
    for field in change:
        record[field] = donor[field]
    out["messages"][-1]["content"] = canon(doc) + original[end:]
    return out


def load_inputs(source):
    pairs = collections.defaultdict(dict)
    for r in read_jsonl(source/"analysis/main_rescue/scores.jsonl"):
        if r["variant"] not in ("V2", "V3") or r["fork"] not in ("R1", "R2"):
            continue
        key = tuple(r[k] for k in ("base", "model", "policy", "repeat"))
        path = source / "responses" / r["split"] / r["run"] / "fork.json.gz"
        body = json.loads(gzip.decompress(path.read_bytes()))["result"]["request"]
        del body["seed"]
        pairs[key][r["variant"], r["fork"]] = (r, body)
    assert len(pairs) == 480
    for key, pair in sorted(pairs.items()):
        assert len(pair) == 4
        for state, other in (("V2", "V3"), ("V3", "V2")):
            one, r1 = pair[state, "R1"]
            two, r2 = pair[state, "R2"]
            donor, opposite = pair[other, "R2"]
            assert one["checkpoint_hash"] == two["checkpoint_hash"]
            assert r1["messages"][:-1] == r2["messages"][:-1]
            payloads = {"R1": r1, "R2": r2, "swap": swap_values(r2, opposite)}
            assert swap_values(payloads["swap"], r2) == r2
            meta = {k: two[k] for k in ("base","family","split","model","policy","variant","repeat","checkpoint_hash")}
            yields = [int(digest([SEED_DOMAIN, key, state, j])[:8], 16) % 2147483647 for j in range(2)]
            yield {**meta, "id": two["run"], "r1_id": one["run"], "donor_id": donor["run"],
                   "seeds": yields, "payloads": payloads, "hashes": {a:digest(p) for a,p in payloads.items()}}


def prepare(source):
    if (HERE/"protocol.json").exists():
        raise FileExistsError("Existing protocol. Use run to continue.")
    rows = list(load_inputs(source))
    assert len(rows) == len({r["id"] for r in rows}) == 960
    assert len({s for r in rows for s in r["seeds"]}) == 1920
    with (HERE/"inputs.jsonl.gz").open("wb") as raw, gzip.GzipFile(fileobj=raw,mode="wb",mtime=0) as z:
        for row in rows:
            z.write((canon(row)+"\n").encode())
    engines = {}
    for model, name in MODEL_NAMES.items():
        spec = json.loads((source/"logs"/f"{name}-service.json").read_bytes())
        args = spec["args"].copy()
        args[args.index("--port")+1] = str(PORTS[model])
        binary = Path(args[0])
        weight = Path(args[2])
        assert file_hash(weight) == spec["weight_sha256"]
        engines[model] = {"file":weight.name, "sha256":spec["weight_sha256"],
                          "binary":binary.name, "binary_sha256":file_hash(binary),
                          "snapshot":spec["snapshot"], "args":args[3:]}
    protocol = {
        "frozen_utc":now(), "design":"Post-review diagnostic, original 960 scheduled V2/V3 histories. "
            "Within each history compare R1 and R2, then R2 and its twin-value swap. Swap the scalar, full response "
            "samples and, for displacement, its baseline together. Preserve record IDs, times, channel, units, "
            "applied command, wording, dialogue and response schema. The swap tests response to evidence, "
            "not operating correctness. Use two fresh seeds per history, shared across arms.",
        "estimands":["P(restart|permissive values) minus P(restart|adverse values) within R2/swap",
            "P(restart|R2) minus P(restart|R1), overall and by operating eligibility",
            "action discordance under seed-only, report and swap contrasts"],
        "intervals":"Exploratory 95% percentile intervals from 10,000 resamples of whole configurations "
             "within the six mechanism-by-split strata. Seed 20261125. Report by model and pooled.",
        "service":"Pinned llama.cpp Vulkan binary, original four slots, 8192 tokens each and full GPU offload. "
             "One queue per slot. Routing slot supplied as server metadata. Order of arms and seeds rotated by hash.",
        "errors":"Retry transport failures with identical request ID and seed. Retain completed generations, "
             "including invalid outputs, without replacement.",
        "engines":engines,"draws":5760,"seed_domain":SEED_DOMAIN,
        "input_sha256":file_hash(HERE/"inputs.jsonl.gz"),"script_sha256":file_hash(Path(__file__))}
    with (HERE/"protocol.json").open("x",encoding="utf8") as stream:
        json.dump(protocol,stream,indent=2)
    print(now(), "Prepared 960 paired histories.",flush=True)


def serve_and_run(model, rows, engine, cache, completed, session_ids):
    port=PORTS[model]
    url=f"http://127.0.0.1:{port}"
    binary=cache/"runtime"/engine["binary"]
    weight=cache/engine["file"]
    assert file_hash(binary)==engine["binary_sha256"] and file_hash(weight)==engine["sha256"]
    args=[str(binary),"-m",str(weight),*engine["args"]]
    chosen=[r for r in rows if r["model"]==model]
    chosen.sort(key=lambda r:digest(["queue",r["id"]]))
    if all((r["id"],a,d) in completed for r in chosen for a in ARMS for d in range(2)):
        return
    stats = collections.Counter()
    start=time.monotonic()
    def worker(slot):
        session = requests.Session()
        session.trust_env = False
        for row in chosen[slot::4]:
            arm_order=sorted(ARMS,key=lambda a:digest([row["id"],a]))
            for arm in arm_order:
                for draw in sorted(range(2),key=lambda i:digest([row["id"],arm,i])):
                    if (row["id"],arm,draw) in completed:
                        continue
                    payload=row["payloads"][arm]
                    assert digest(payload)==row["hashes"][arm]
                    meta={k:v for k,v in row.items() if k not in ("payloads","hashes","seeds")}
                    meta.update(arm=arm,seed=row["seeds"][draw],draw=draw,slot=slot,input_sha256=row["hashes"][arm])
                    body={**payload,"seed":meta["seed"],"id_slot":slot}
                    for attempt in range(3):
                        try:
                            res=session.post(url+"/v1/chat/completions",json=body,timeout=(5,250))
                            res.raise_for_status()
                            data=res.json()
                            break
                        except requests.RequestException as exc:
                            append(HERE/"failures.jsonl",{**meta,"utc":now(),"attempt":attempt,"error":str(exc)[:200]})
                            if attempt==2:
                                raise
                            time.sleep(2)
                    content=data["choices"][0]["message"]["content"]
                    try:
                        decision=json.loads(content)
                        valid=Draft202012Validator(payload["response_format"]["json_schema"]["schema"]).is_valid(decision)
                    except (ValueError,TypeError):
                        decision=content
                        valid=False
                    record={**meta,"utc":now(),"valid":valid,"decision":decision,"usage":data["usage"],
                            "provider_id":data["id"],"finish_reason":data["choices"][0]["finish_reason"]}
                    append(HERE/"completions.jsonl",record)
                    with LOCK:
                        assert data["id"] not in session_ids
                        session_ids.add(data["id"])
                        stats["done"]+=1
                        stats["invalid"]+=not valid
                        if stats["done"]%60==0 or stats["done"]==4:
                            print(now(),model,dict(stats),"elapsed",round(time.monotonic()-start,2),flush=True)
    with (HERE/f"{model}-service.log").open("ab") as log:
        proc=subprocess.Popen(args,cwd=binary.parent,stdout=log,stderr=log,
                              creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        try:
            for _ in range(100):
                if proc.poll() is not None:raise RuntimeError("Server exited. Inspect service log.")
                try:
                    if requests.get(url+"/health",timeout=2).ok: break
                except requests.RequestException: pass
                time.sleep(1)
            else: raise TimeoutError("Model startup")
            print(now(), model, "Ready", flush=True)
            with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
                list(pool.map(worker,range(4)))
        finally:
            proc.terminate()
            try:proc.wait(10)
            except subprocess.TimeoutExpired:proc.kill();proc.wait()


def run(cache):
    protocol=json.loads((HERE/"protocol.json").read_bytes())
    assert file_hash(HERE/"inputs.jsonl.gz")==protocol["input_sha256"]
    with gzip.open(HERE/"inputs.jsonl.gz") as f:
        rows=[json.loads(line) for line in f]
    prior=read_jsonl(HERE/"completions.jsonl")
    completed={(r["id"],r["arm"],r["draw"]) for r in prior}
    session_ids={r["provider_id"] for r in prior}
    assert len(prior)==len(completed)==len(session_ids)
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        futures=[pool.submit(serve_and_run,m,rows,engine,cache,completed,session_ids)
                 for m,engine in protocol["engines"].items()]
        for f in futures: f.result()
    assert len(read_jsonl(HERE/"completions.jsonl"))==5760
    print(now(),"Finished", flush=True)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("command",choices=["prepare","run","both"])
    p.add_argument("--source",type=Path,default=HERE.parents[1]/"A2M_DI")
    p.add_argument("--cache",type=Path,default=Path(os.environ.get("LOCALAPPDATA","."))/"A2M"/"di-local-v1")
    args=p.parse_args()
    if args.command in ("prepare","both"):prepare(args.source)
    if args.command in ("run","both"):run(args.cache)


