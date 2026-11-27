"""Recover the single S14 acquisition interrupted by an unpaired JSON surrogate in the host writer."""
import gzip
import hashlib
import json
import time
from pathlib import Path
import model_run
from provider import atomic, canonical
from scale_control import freeze,setup,OUT

RUN="f35497a2f09ffa2698f14b47"
PREVIOUS="UnicodeEncodeError: 'utf-8' codec can't encode character '\\ud835' in position 1179: surrogates not allowed"

def write_escaped(path,obj):
    # Escaping only orphan surrogates makes the JSON valid UTF-8 while preserving all string code points.
    data=canonical(obj).encode("utf8",errors="backslashreplace")
    if json.loads(data)!=json.loads(canonical(obj)):raise ValueError("serialization round trip failed")
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix(".partial")
    tmp.write_bytes(gzip.compress(data,compresslevel=4,mtime=0));tmp.replace(path)

def recover():
    registry=freeze();setup()
    row=next(r for r in registry if r["run"]==RUN)
    parents={(r["task"],r["model"],r["policy"],r["repeat"]):r for r in registry if not r["fork"]}
    issue=OUT/"serialization_recovery.json"
    record={"run":RUN,"row":row,"first_bulk_forks_result":{"completed":191,"host_serialization_failure":1,"observed_exception":PREVIOUS},
            "initial_attempt":"Returned to the client, but could not be serialized; original model text, decision, response ID and usage are unavailable. No operating command issued.",
            "sensitivity":"Only one S14 R0 fork is affected, at most one of 48 in its two-policy descriptive comparison. S14 core and R1/R2/R3 and both main models are unaffected.",
            "recovery":"Same original parent, messages/schema/seed, checkpoint and model, with JSON escaping in the storage adapter. A new response is explicitly recorded as a second acquisition."}
    if model_run.location(row).exists():
        if not issue.exists():raise ValueError("completed prior to incident capture")
        return
    if (model_run.ROOT/"responses"/row["split"]/RUN/"fork.json.gz").exists() and not issue.exists():
        raise ValueError("expected missing initial durable response")
    atomic(issue,record)
    if json.loads(canonical({"example":"\ud835"}).encode("utf8",errors="backslashreplace"))["example"]!="\ud835":raise ValueError("roundtrip fixture failed")
    model_run.save=write_escaped
    original_sha=model_run.sha
    def escaped_sha(value):
        try:return original_sha(value)
        except UnicodeEncodeError:return hashlib.sha256(canonical(value).encode("utf8",errors="backslashreplace")).hexdigest()
    model_run.sha=escaped_sha
    record["retry_started"]=time.time()
    status=model_run.run_one(row,parents)
    record["retry_status"]=status
    record["retry_file_sha256"]=hashlib.sha256(model_run.location(row).read_bytes()).hexdigest()
    atomic(issue,record)
    print(RUN,status)

if __name__=="__main__":recover()
