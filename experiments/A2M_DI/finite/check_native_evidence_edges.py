"""Negative and positive development fixtures on released native trajectories."""
import json
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch
from native_contract import normalized, public_model, signature, start_packet, tool_packet, witness
from native_study import OUT, STUDY, jsonfile

sys.path.insert(0,str(STUDY))
from physics import broker


def run():
    rows=list(map(json.loads,(STUDY/"registry"/"tasks.jsonl").read_bytes().splitlines()))
    dev=[r for r in rows if r["split"]=="dev"]
    base=dev[0]["base"]
    selected={r["variant"]:r for r in dev if r["base"]==base}
    def public(v):
        tid=selected[v]["task"]
        data=json.loads((STUDY/"physics"/"observations"/"dev"/(tid+".json")).read_bytes())
        start=start_packet(data,data["family"])
        return start,data,public_model(data["family"],start["commissioning_valid_for_target"])
    wplus,obs,model=public("V2")
    wminus,raw_minus,_=public("V3")
    positive_history=[("read",wplus["initial"])]
    negative_history=[("read",wminus["initial"])]
    assert wplus==wminus and witness(wplus,positive_history)==witness(wminus,negative_history)
    alias_initial=model.support(normalized(wminus,negative_history))
    assert model.decision(alias_initial) is None
    q=wminus["allowed_tests"][0]
    augmented=negative_history+[(q,tool_packet(raw_minus,q))]
    assert model.decision(model.support(normalized(wminus,augmented)))=="reject"
    removed_w=witness(wminus,negative_history)
    assert len(removed_w["compatible_response_modes"])>len(witness(wminus,augmented)["compatible_response_modes"])
    unrelated_start,_,unrelated=public("V6")
    assert unrelated.decision(unrelated.support(normalized(unrelated_start,[("read",unrelated_start["initial"])])))=="resume"
    v7_start,_,multiple=public("V7")
    compatible=multiple.support(normalized(v7_start,[("read",v7_start["initial"])]))
    assert len(compatible)>1 and multiple.decision(compatible)=="resume"
    bad=dict(wminus["initial"],feature=999.)
    outside=model.support(normalized(wminus,[("read",bad)]))
    assert not outside and model.decision(outside) is None
    # Actual broker in an isolated, disposable output store. The command has
    # been requested and acknowledged but no simulator process runs this queue.
    with tempfile.TemporaryDirectory() as td,patch.object(broker,"OUT",Path(td)):
        ack=broker.submit("ack_only_development_fixture",selected["V0"]["task"],"dev",0,"core","resume")
        assert ack["status"]=="queued" and "postcondition" not in ack
        assert (Path(td)/"intents"/"ack_only_development_fixture.json").exists()
        assert not (Path(td)/"receipts"/"ack_only_development_fixture.json").exists()
    summary={"scope":"Native F1 development negative fixtures and isolated production-code broker",
             "T07":"target observation retained after unrelated maintenance",
             "T08":{"remaining_hypotheses":len(compatible),"decision":"resume"},
             "T09":{"public_packet_swap_hash":signature(wplus),"witness_swap_hash":signature(removed_w)},
             "T10":{"without_probe":len(removed_w["compatible_response_modes"]),
                    "with_probe":len(witness(wminus,augmented)["compatible_response_modes"])},
             "T11":{"remaining_hypotheses":len(outside),"definitive_decision":None},
             "T14":{"broker_ack":ack,"separately_confirmed_execution":False,"execution_outcome":"unknown"}}
    jsonfile(OUT/"native_edge_fixtures.json",summary)
    print("T07 T08 T09 T10 T11 T14 verified")


if __name__=="__main__":run()
