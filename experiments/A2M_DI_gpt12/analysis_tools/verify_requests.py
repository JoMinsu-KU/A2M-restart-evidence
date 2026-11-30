"""Verify the exact sent API requests, the returned choices, and the resulting MCP operations."""
import hashlib
import json
from collections import Counter

from paired_analysis import PROJECT, read, write_csv


def digest(value):
    raw = json.dumps(value, sort_keys=True, separators=(",",":"), ensure_ascii=False, allow_nan=False).encode()
    return hashlib.sha256(raw).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def main():
    jobs=read(PROJECT/"jobs.json")
    lock=read(PROJECT/"protocol.json")
    require(len(jobs)==48 and digest(jobs)==lock["jobs_sha256"],"Frozen schedule mismatch")
    first_inputs={}
    finish=Counter()
    provider_ids=set()
    rows=[]
    for job in jobs:
        run=job["run"]
        trace=read(PROJECT/"traces"/(run+".json.gz"))
        rpc=trace["rpc"]
        require(trace["job"]==job,"Frozen job changed")
        require([r["tool"] for r in rpc[:2]]==["check_available_processes","get_submodels"],"Discovery mismatch")
        require(all(digest(r["data"])==r["public_content_sha256"] for r in rpc),"Invalid measurement receipt")
        require(trace["history"][0]==["read",rpc[1]["data"]["start"]["initial"]],"Initial read mismatch")
        require(trace["history"][1:]==[[r["tool"],r["data"]] for r in rpc[2:]],"Model observations and receipts differ")
        index=2
        for n,turn in enumerate(trace["attempts"]):
            raw=read(PROJECT/"responses"/run/(str(n)+".json.gz"))
            sent,received=raw["request"],raw["response"]
            require(turn["request_sha256"]==raw["request_sha256"]==digest(sent),"Changed wire request")
            require(received["model"]==lock["model"]==sent["model"],"Model did not match lock")
            require(received["id"]==turn["provider_id"] and received["id"] not in provider_ids,"Duplicate provider response")
            provider_ids.add(received["id"])
            require(received["usage"]==turn["usage"],"Usage mismatch")
            returned=received["choices"][0]
            require(returned["finish_reason"]==turn["finish_reason"],"Finish reason mismatch")
            finish[turn["finish_reason"]]+=1
            if n==0:
                first_inputs[job["task"],job["policy"]]=sent
            if turn["status"]=="ok":
                decoded=json.loads(returned["message"]["content"])
                require(decoded==turn["parsed"],"Saved choice differs from actual response")
                action=decoded["choice"]
                if action in ("resume","reject","handoff"):
                    require(n==len(trace["attempts"])-1 and trace["decision"]==decoded,"Terminal choice mismatch")
                else:
                    require(rpc[index]["tool"]==action,"Model choice differs from executed instrument")
                    index+=1
            else:
                require(n==len(trace["attempts"])-1 and trace.get("decision") is None,"Unexpected non-terminal response")
            rows.append({"run":run,"task":job["task"],"policy":job["policy"],"turn_zero_indexed":n,
                         "model":received["model"],"request_sha256":digest(sent),"provider_response_id":received["id"],
                         "finish_reason":returned["finish_reason"],"selected":(turn.get("parsed") or {}).get("choice"),
                         "input_tokens":turn["usage"]["prompt_tokens"],"output_tokens":turn["usage"]["completion_tokens"]})
        require(index==len(rpc),"Unattributed instrument call")
    for task in {j["task"] for j in jobs}:
        l0=first_inputs[task,"L0"]; l1=first_inputs[task,"L1"]
        common={k:v for k,v in l0.items() if k!="messages"}
        require(common=={k:v for k,v in l1.items() if k!="messages"},"Different model, budget, or choice schema")
        a,b=l0["messages"],l1["messages"]
        require(len(a)==2 and len(b)==3 and a==b[:2], "L0/L1 differ outside added ledger message")
        extra=json.loads(b[2]["content"])
        require(b[2]["role"]=="user" and set(extra)=={"asset_ledger"},"Non-ledger instruction added")
        first=json.loads(a[1]["content"])
        initial=first["initial_observation"]
        expected={"target_declared":first["commissioning"]["target"],"source_channel":initial["channel"],
                  "unit_observed":initial["unit"],"record_id":initial["id"],"feature_observed":initial["feature"]}
        require(extra["asset_ledger"]==[expected],"Ledger contains facts absent from common prefix")
    dest=PROJECT/"analysis"
    dest.mkdir(parents=True,exist_ok=True)
    write_csv(dest/"api_turns.csv",rows)
    result={"sessions":len(jobs),"identical_nonledger_first_requests":len(first_inputs)//2,
            "verified_unique_provider_responses":len(provider_ids),"finish_reasons":dict(finish),
            "all_executed_model_tool_choices_verified_against_mcp_receipts":True}
    (dest/"request_verification.json").write_text(json.dumps(result,indent=2)+"\n",encoding="utf8")
    print(json.dumps(result))


if __name__=="__main__":
    main()
