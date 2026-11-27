"""Exploratory deterministic responder on physical pilot rescues, separate from primary LLM runs."""
from collections import Counter, defaultdict
import json
import sys

from native_contract import (limited_record, normalized, public_model, signature,
                             start_packet, tool_packet, witness)
from native_score import independently_supported
from native_study import OUT, STUDY, jsonfile, jsonlines

sys.path.insert(0,str(STUDY))
from physics.broker import resolve


def run():
    directory=OUT/"pilot"
    schedule={r["task"]:r for r in map(json.loads,(STUDY/"registry"/"tasks.jsonl").read_bytes().splitlines())
              if r["split"]=="pilot" and r["variant"] in ("V0","V1","V2","V3")}
    protocol=json.loads((OUT/"protocol.json").read_bytes())
    comparisons=defaultdict(Counter)
    data=[]
    for row in map(json.loads,(directory/"policy.jsonl").read_bytes().splitlines()):
        tid,p=row["task"],row["policy"]
        if tid not in schedule or p not in ("B0","B1","B2","B3","B4","B5"):continue
        family=schedule[tid]["family"]
        obs=json.loads((STUDY/"physics"/"observations"/"pilot"/(tid+".json")).read_bytes())
        start=start_packet(obs,family)
        history=[(r["query"],tool_packet(obs,r["query"])) for r in row["history"]]
        model=public_model(family,start["commissioning_valid_for_target"])
        assert [r["id"] for _,r in history]==[r["record_id"] for r in row["history"]]
        eligible=json.loads((STUDY/"physics"/"private"/"labels"/"pilot"/(tid+".json")).read_bytes())["eligible"]
        group="fixed" if schedule[tid]["variant"] in ("V0","V1") else "changed"
        raw_bundles={}
        for arm in ("R0","R1","R2","R3"):
            direct=resolve(tid,"pilot",row["probe_count"],arm)
            report=direct["report"]
            assert report["battery_executed"] and report["physical_cost"]==1 and direct["restore"]
            after=[]
            if "fresh" in report:after.append(("fresh_read",limited_record(report["fresh"])))
            if "independent" in report:
                after.append((report["independent"]["id"],limited_record(report["independent"])))
            all_observations=history+after
            raw_bundles[arm]=[signature(record) for _,record in after]
            w=witness(start,all_observations) if arm=="R3" else None
            group_ids=model.support(normalized(start,all_observations))
            decision=model.decision(group_ids) or "handoff"
            independent=independently_supported(obs,[dict(query=q,feature=r["feature"],unit=r["unit"])
                 for q,r in all_observations],protocol["family_envelopes"][family])
            assert independent=={model.candidates[k].decisive_action for k in group_ids}
            correct=(decision=="resume" and eligible) or (decision=="reject" and not eligible)
            supported=independent=={decision}
            measurements={"n":1,"dcorrect":int(correct),"qdec":int(correct and supported),
                          "actual_battery_runs":1,"unsupported":int(decision!="handoff" and not supported)}
            comparisons[p+"/"+group+"/"+arm].update(measurements)
            data.append({"parent_intent":row["intent_id"],"task":tid,"family":family,"policy_prefix":p,
                "responder":"finite public support using visible raw only","arm":arm,
                "prefix_count":row["probe_count"],"prefix_hash":signature(row),
                "report_hash":direct["packet_hash"],"restore_sha":direct["restore"]["raw_sha256"],
                "additional_records":raw_bundles[arm],"witness":w,"action":decision,"qexec":None,**measurements})
        assert raw_bundles["R0"]==[] and raw_bundles["R1"]==raw_bundles["R2"][:1]
        assert raw_bundles["R2"]==raw_bundles["R3"]
    assert len(data)==1152
    jsonlines(directory/"native_rescue_control.jsonl",data)
    summary={"status":"exploratory apparatus positive control; deterministic responder, all pilot V0-V3 and B0-B5 prefixes",
             "prefixes":len({r["parent_intent"] for r in data}),"continuations":len(data),
             "qualification":"DCR/QDR only. Existing matched physical fork runs recur across identical prefix states for different policies.",
             "by_prefix_group_arm":comparisons}
    jsonfile(directory/"native_rescue_control.json",summary)
    print("pilot deterministic native rescues",summary["prefixes"],len(data))


if __name__=="__main__":run()
