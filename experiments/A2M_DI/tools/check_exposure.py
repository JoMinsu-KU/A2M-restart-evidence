"""Check cumulative visibility, support invariance and frozen restoration before model forks."""
from collections import Counter
import json
from model_run import ROOT, packets, canonical, record_path
from finite.native_contract import start_packet, limited_record, signature, witness
from physics import broker
from provider import atomic
from run_experiments import readlines

def check(split="pilot"):
    seen=Counter()
    for r in readlines(ROOT/"registry/tasks.jsonl"):
        if r["split"]!=split or r["variant"] not in ("V0","V1","V2","V3"):continue
        o=json.loads(record_path(r).read_bytes()); start=start_packet(o,r["family"])
        ini=[("read",start["initial"])]
        arms={}
        for arm in ("R0","R1","R2","R3"):
            v=broker.resolve(r["task"],split,0,arm)
            assert v["restore"] and v["restore"]["raw_sha256"]
            arms[arm]=packets(start,ini,v["report"],arm)
        head=[arms[a][0]["report_time"] for a in arms];assert len(set(head))==1
        a,b,c,d=[arms[k][0]["report"] for k in arms]
        assert a==[] and len(b)==1 and b==c[:1] and c==d[:2]
        assert canonical(arms["R2"][1])==canonical(arms["R3"][1])
        assert canonical(d[2]["witness"])==canonical(witness(start,arms["R2"][1]))
        if r["variant"] in ("V2","V3"):
            assert len(witness(start,ini)["compatible_response_modes"])>len(d[2]["witness"]["compatible_response_modes"])
        seen[r["family"]]+=1
    assert min(seen.values())>0 and len(seen)==3
    out={"split":split,"fixed_checkpoints":sum(seen.values()),"by_family":seen,
         "T21_cumulative":True,"T22_raw_support_invariant":True,"T10_remove_decisive":True}
    atomic(ROOT/"protocols"/(split+"_exposure_audit.json"),out)
    print(out)
if __name__=="__main__":check()
