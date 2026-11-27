"""Reconcile GPT replies, paired task inputs, measurement receipts and reported usage offline."""
import gzip
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

from jsonschema import validate

ROOT = Path(__file__).resolve().parents[1]


def read(path):
    value = path.read_bytes()
    return json.loads(gzip.decompress(value) if path.suffix == ".gz" else value)


def sha(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def check(test, message):
    if not test:
        raise ValueError(message)


def charges(records):
    counts = Counter()
    for raw in records:
        u = raw["response"]["usage"]
        counts.update({"input":u["prompt_tokens"], "cached_input":u["prompt_tokens_details"]["cached_tokens"],
                       "completion":u["completion_tokens"],"reasoning_included":u["completion_tokens_details"]["reasoning_tokens"]})
    estimate = ((counts["input"]-counts["cached_input"])*.25+counts["cached_input"]*.025+counts["completion"]*2)/1e6
    return {"responses":len(records),**counts,"estimated_usd":round(estimate,8)}


def main():
    protocol=read(ROOT/"protocol.json"); jobs=read(ROOT/"jobs.json")
    check(sha(jobs)==protocol["jobs_sha256"],"Frozen jobs mismatch")
    pairs=defaultdict(dict); replies=[]; ids=set(); service_calls=Counter()
    for j in jobs:
        rid=j["run"]; d=read(ROOT/"traces"/(rid+".json.gz"))
        check(d["job"]==j,"Trace job mismatch")
        check([v["tool"] for v in d["rpc"][:2]]==["check_available_processes","get_submodels"],"Initial discovery")
        for v in d["rpc"]:
            check(sha(v["data"])==v["public_content_sha256"],"MCP public receipt")
        check(d["start"]["initial"]==d["history"][0][1],"Initial measurement")
        check([(a["tool"],a["data"]) for a in d["rpc"][2:]]==[(q,r) for q,r in d["history"][1:]],"Tool history")
        service_calls.update(v["tool"] for v in d["rpc"][2:])
        for t,step in enumerate(d["attempts"]):
            raw=read(ROOT/"responses"/rid/(str(t)+".json.gz"));replies.append(raw)
            req,reply=raw["request"],raw["response"]
            check(raw["request_sha256"]==step["request_sha256"]==sha(req),"Request hash")
            check(reply["id"]==step["provider_id"] and reply["id"] not in ids,"Duplicate/mismatched provider ID")
            ids.add(reply["id"])
            check(req["model"]==reply["model"]==protocol["model"],"Snapshot")
            c=reply["choices"][0]
            check(c["finish_reason"]==step["finish_reason"] and reply["usage"]==step["usage"],"Finish or usage")
            if step["status"]=="ok":
                value=json.loads(c["message"]["content"])
                validate(value,req["response_format"]["json_schema"]["schema"])
                check(step["parsed"]==value,"Saved action differs from provider")
                check((value==d["decision"] if t==len(d["attempts"])-1 else value["choice"]==d["history"][t+1][0]),"Action dispatch")
            if t==0:
                pairs[j["task"]][j["policy"]]=req
            if t>0:
                inc=json.loads(req["messages"][-1]["content"])
                check(("asset_ledger" in inc)==(j["policy"]=="L1"),"Ledger update treatment")
                check(inc["observed_records"]==[{"tool":d["history"][t][0],"record":d["history"][t][1]}],"Public update")
    for task,pair in pairs.items():
        x,y=pair["L0"],pair["L1"]
        check(len(x["messages"])==2 and len(y["messages"])==3,"First-turn message count")
        check(y["messages"][:-1]==x["messages"] and list(json.loads(y["messages"][-1]["content"]))==["asset_ledger"],"Paired evidence differs")
        check({k:v for k,v in x.items() if k!="messages"}=={k:v for k,v in y.items() if k!="messages"},"Paired runtime settings differ")
    check(len(pairs)==24 and len(jobs)==48,"Cohort incomplete")
    controls=[read(ROOT/"control/interface.json.gz")]
    recorded=set((ROOT/"responses").glob("*/*.json.gz"))
    check(len(recorded)==len(replies),"Unaccounted stored response")
    summary={"checked_utc_protocol":protocol["locked_utc"],"matched_first_turn_inputs_except_ledger":len(pairs),
             "episode_count":len(jobs),"unique_study_provider_ids":len(ids),"model_initiated_calls":dict(service_calls),
             "study_usage":charges(replies),"neutral_check_usage":charges(controls),
             "price_basis":"Standard per million tokens: input USD 0.25, cached input 0.025, completion including reasoning 2.00.",
             "pricing_source":"https://developers.openai.com/api/docs/models/gpt-5-mini",
             "combined_estimated_usd":charges(replies+controls)["estimated_usd"]}
    out=ROOT/"analysis/transport_and_usage.json";out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(summary,indent=2)+"\n",encoding="utf8")
    print(json.dumps(summary,indent=2))


if __name__=="__main__":
    main()
