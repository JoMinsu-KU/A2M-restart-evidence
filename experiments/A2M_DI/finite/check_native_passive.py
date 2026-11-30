"""Exhaustive passive service alphabet and action separation at the measured reset."""
from collections import Counter,defaultdict
import json
from pathlib import Path
import sys
HERE=Path(__file__).resolve().parent
ROOT=HERE.parent
sys.path.insert(0,str(ROOT/"tools"))
from measurements import Repository
from native_score import physical_truth,rows
from native_study import jsonfile
from native_contract import signature

def run():
    bases=defaultdict(dict)
    for t in rows(ROOT/"registry/tasks.jsonl"):
        if t["split"] in ("id","ood"):
            bases[t["base"]][t["variant"]]=t
    assert len(bases)==60
    transcript={}
    counts=Counter()
    passive=("check_available_processes","get_submodels","read","fresh_read")
    for base,variants in bases.items():
        for va,vb in (("V2","V3"),("V4","V5")):
            states=[]
            for v in (va,vb):
                t=variants[v];split,family,task=[t[k] for k in ("split","family","task")]
                path=ROOT/"physics/observations"/split/(task+".json")
                obs=json.loads(path.read_bytes())
                state=Repository(obs,family,path)
                tools=state.dispatch({"method":"tools/list"})["tools"]
                snapshots={}
                for i,op in enumerate(passive):
                    initial=state.call(op,{"request_id":f"a{i}"})
                    later=state.call(op,{"request_id":f"b{i}"})
                    for k in ("tool","data","public_content_sha256"):assert initial[k]==later[k]
                    snapshots[op]=initial["data"]
                assert state.probes==0
                g=physical_truth(json.loads((ROOT/"physics/private/labels"/split/(task+".json")).read_bytes()),family)
                tags=[d["name"] for d in tools]
                others=sorted(set(tags)-set(passive))
                if va=="V2":
                    assert len(others)==1
                    independent=state.call(others[0],{"request_id":"probe"})["data"]
                    assert state.probes==1 and independent["observations"]
                else:
                    assert not others
                    illegal={"F1":"target_port_pulse","F2":"branch_pulse","F3":"workpiece_proof_load"}[family]
                    try:state.call(illegal,{"request_id":"probe"})
                    except ValueError:pass
                    else:raise AssertionError("prohibited operation returned evidence")
                    assert state.probes==0
                    independent=None
                states.append((signature([snapshots,tools]),g,independent))
            a,b=states
            assert a[0]==b[0] and a[1]!=b[1]
            if a[2]:
                assert b[2] and a[2]["feature"]!=b[2]["feature"] and a[2]["unit"]==b[2]["unit"]
            transcript[base+"/"+va+vb]={"passive_and_catalog_sha256":a[0],
                        "operating_eligible":[a[1],b[1]],"independent_feature":[d[2]["feature"] for d in states] if a[2] else None}
            counts["permitted_probe" if a[2] else "prohibited_probe"]+=1
    output={"planned_bases":len(bases),"paired_worlds":dict(counts),"by_base_pair":transcript,
            "scope":"Exact for the deterministic finite MCP at the reset and its archived two read windows. Passive calls have no physical state transition. Each alphabet result was compared componentwise and under repeated request IDs. This does not establish equality for an unconstrained continuously sampling plant."}
    jsonfile(HERE/"native_records/passive_service_equivalence.json",output)
    print("Exhaustive service passive alphabet",len(transcript),"paired contrasts")

if __name__=="__main__":run()
