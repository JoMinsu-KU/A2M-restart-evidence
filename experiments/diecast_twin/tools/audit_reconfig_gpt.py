"""Replay each live model tool call offline and score raw, strict citation and available evidence separately."""
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from control.reconfig_benchmark import World, case_specs, build_episode, evaluate
from tools.compare_meters import save_json


def audit():
    home = ROOT/"evidence/reconfiguration/gpt"
    folder = home/json.loads((home/"latest.json").read_bytes())["directory"]
    groups = defaultdict(Counter)
    details = []
    failures = []
    for spec in case_specs():
        ep = build_episode(spec)
        for method in ("static","kg","a2m"):
            raw = json.loads((folder/(spec["id"]+"-"+method+".json")).read_bytes())
            if raw["status"]!="completed" or raw["transport"]!="openai_responses_https":
                raise ValueError("A live episode did not complete")
            world = World(ep,method)
            for receipt in raw["trace"]:
                replayed = world.inspect(receipt["test"])
                if replayed!=receipt:
                    failures.append((spec["id"],method,receipt["id"]))
            submitted = raw["decision"]
            decision = world.finish(**{k:submitted[k] for k in ("cause","remedy","reason","evidence_ids")})
            strict = evaluate(ep,world,decision)
            # An event ID and its content-addressed physical reading both point to actual evidence.
            aliases = {event["id"]:event["id"] for event in world.trace}
            for event in world.trace:
                aliases.update({reading["receipt_id"]:event["id"] for reading in event["readings"]})
            cites = submitted["evidence_ids"]
            actual_ids = all(c in aliases for c in cites)
            normalized = {**decision,"evidence_ids":list(dict.fromkeys(aliases.get(c,c) for c in cites))}
            id_aware = evaluate(ep,world,normalized)
            brief_supports_handoff = (world.brief["installation"]=="needs_signed_verification" and
                                     strict["raw_correct"] and submitted["remedy"]=="verify_wiring" and actual_ids)
            evidence = actual_ids and (id_aware["grounded_correct"] or brief_supports_handoff)
            model_ids = [s.get("response_id") for s in raw["model_steps"]]
            if not model_ids or not all(isinstance(i,str) and i.startswith("resp_") for i in model_ids):
                raise ValueError("Incomplete API call receipts")
            line = {"case":spec["id"],"binding":method,"config":spec["config"],"raw_correct":strict["raw_correct"],
                    "strict_event_citations":strict["grounded_correct"],"including_native_receipt_ids":id_aware["grounded_correct"],
                    "including_public_status":evidence,"unseen_citation":not actual_ids,"wrong_target_reads":strict["wrong_target_reads"],
                    "api_calls":len(model_ids),"total_tokens":raw["usage"]["total_tokens"]}
            details.append(line)
            group = groups[method]
            group["n"] += 1
            group.update({k:int(v) for k,v in line.items() if isinstance(v,(int,bool))})
    result = {"run":folder.name,"trace_mismatches":failures,"episodes":len(details),
              "posthoc_sensitivity":"Allow nested physical receipt IDs in addition to event IDs, and use commissioned installation status already provided in the planner's brief as grounds for requesting wiring verification.",
              "source_sha256":{name:sha256((ROOT/name).read_bytes()).hexdigest() for name in
                              ("control/reconfig_benchmark.py","control/reconfig_aas.py","control/reconfig_mcp.py","tools/audit_reconfig_gpt.py")},
              "summary":groups,"scores":details}
    save_json(home/"offline-audit.json",result)
    if failures:
        raise ValueError(f"{len(failures)} live observations did not replay exactly")
    print(json.dumps(groups,indent=2))


if __name__=="__main__":
    audit()
