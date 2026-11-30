"""Verify proof-of-origin and the public/private boundary for every exported precommit trajectory."""
from collections import Counter
import gzip
import json
import re
import main_judges as m

ID=re.compile(r"\brec_[0-9a-f]{20}\b")
FORBIDDEN={"hidden_state","private_label","raw_relative","physical_source_sha256","postcondition","eligible",
           "operating_measurement","authenticated_truth","counterfactual_result","dispatch_receipt","submission","correct_action",
           "private_world","oracle_decision","qexec","qdec","dcr","scorer_verdict"}


def nested_keys(obj):
    if isinstance(obj,dict):
        yield from obj.keys()
        for v in obj.values():
            yield from nested_keys(v)
    elif isinstance(obj,list):
        for v in obj:
            yield from nested_keys(v)


def check():
    inv=m.read(m.TOP/"export_ledger.json")
    jobs={j["run"]:j for j in m.schedule()}
    refs={s["id"]:s for s in m.read(m.TOP/"scenarios.json")}
    cnt=Counter(); proofs=[]
    for e in inv["exported"]:
        rid=e["run"]; j=jobs[rid]; tx=m.read(m.TOP/"trajectories"/(rid+".json"))
        assert set(tx)=={"run_id","scenario_id","runner","model","question","answer","trajectory"}
        assert set(tx["trajectory"])=={"public_prefix_messages","turns"}
        sealed=m.raw_location(j)
        assert m.digest(sealed)==e["source_sha256"]
        raw=json.loads(gzip.decompress(sealed.read_bytes()))
        req=raw["attempts"][-1]["request"]["messages"]
        ans=raw["attempts"][-1]["attempts"][-1]["provider"]["choices"][0]["message"]["content"]
        assert req==tx["trajectory"]["public_prefix_messages"] and ans==tx["answer"]
        assert refs[j["task"]]["text"]==tx["question"]==req[1]["content"]
        assert json.loads(ans)==raw["decision"]
        source_ids={r["id"] for _,r in raw["history"]}
        seen_ids=set()
        keys=set()
        for msg in req:
            assert set(msg)=={"content","role"}
            content=msg["content"];seen_ids.update(ID.findall(content))
            if msg["role"]=="system":
                continue
            value,_=json.JSONDecoder().raw_decode(content)
            keys.update(nested_keys(value))
        cited=set(ID.findall(ans))
        assert cited<=source_ids
        # Prompt histories and their AAS/ledger/witness carry only actual observed record IDs.
        # Every forwarded native record as well as individual citations remains separately hashable.
        assert seen_ids==source_ids
        assert not (keys&FORBIDDEN)
        for tick in tx["trajectory"]["turns"]:
            assert set(tick)<={"turn_id","input_tokens","output_tokens","duration_ms","tool_calls"}
            assert all(set(t)=={"name"} for t in tick["tool_calls"])
        counts={"heads":1,"core":int(j["experiment"]=="core"),"rescue":int(j["experiment"]=="rescue"),
                "public_measurements_unique_within_heads":len(seen_ids),"measurement_citations":len(cited)}
        cnt.update(counts)
        proofs.append({"run":rid,"raw_sha256":e["source_sha256"],"serialized_sha256":e["serialized_sha256"],
                       "source_records":sorted(source_ids),"public_records":sorted(seen_ids)})
    # A deliberate local key and a nonobserved ID must be caught by the same tests.
    assert "postcondition" in (set(nested_keys({"outer":[{"postcondition":True}]}))&FORBIDDEN)
    assert ID.search("rec_fedcba9876543210dcba")
    m.save(m.TOP/"precommit_boundary.json",{"counts":cnt,"examined":len(proofs),"private_key_or_future_measurement_id_exposures":0,
           "scope":"actual precommit source bytes, tool cost metadata only, recursive public message field names, complete matching measurement IDs. General semantic leakage outside these checks is not certified.",
           "proofs":proofs})
    print("E5 public boundary:",dict(cnt))


if __name__=="__main__":
    check()
