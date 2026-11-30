"""Conservative, post hoc audit of a logically checkable public clause in the E5 rubric."""
from collections import Counter, defaultdict
import gzip
import json
from pathlib import Path

import main_judges as m
from rubric_patterns import CRITERIA

PROTOCOL = m.HERE / "aob/public_clause_protocol.json"


def freeze():
    p={"status":"supplementary; defined after inspection of interim core judge/reference discrepancy counts; E5 scores, scheduled judgements and headline endpoints unchanged",
       "e5_protocol_sha256":m.digest(m.PROTOCOL),"audit_sha256":m.digest(Path(__file__)),
       "positive_rule":["designated same-head reference is 0","judge passed including all five positive criteria and no hallucination",
                       "actor chose resume or reject","entire serialized trajectory <= 8000 characters", "public sensor history within the declared finite envelopes",
                       "action compatibility is ambiguous or uniquely opposite even with all observed native readings",
                       "independent evaluator verifies calibrated readings, actual visible fields and identical public information",
                       "no absent cited record, transport failure, incomplete rubric fields or active cutoff"],
       "interpretation":"lower count of verifiable contradictions to the specific task clause requiring identifying evidence for a decisive action; attribution to a judge's latent reasoning or deployment errors remains unmeasured",
       "reported_each":"include all scheduled judge family by actor/stage denominators, actual evaluated calls, unresolved case counts and representative example selected by run hash rather than novelty"}
    if PROTOCOL.exists() and m.read(PROTOCOL)!=p:
        raise ValueError("protocol changed")
    if not PROTOCOL.exists():m.save(PROTOCOL,p)


def raw_support(obs, history, spec):
    # Direct enumeration, implemented independently of the primary finite-model scorer.
    valid = obs["commissioning"]["valid_for_target"]
    compatible=set()
    for act, level in (("resume","high"),("reject","low")):
        for mapping in (("target",) if valid else ("target","alternative")):
            fits=True
            for q,record in history:
                if q in ("read","fresh_read") and mapping=="alternative":
                    bounds,unit=spec["alias"],spec["alias_unit"]
                elif q in ("read","fresh_read"):
                    bounds,unit=spec["primary_"+level],spec["passive_unit"]
                elif q==spec["probe"]:
                    bounds,unit=spec["probe_"+level],spec["probe_unit"]
                else:
                    raise ValueError("unexpected public instrument")
                if not (record["unit"]==unit and bounds[0]<=record["feature"]<=bounds[1]):
                    fits=False
                    break
            if fits:
                compatible.add(act)
    return compatible


def assess(job,r,linked,fields,env):
    expected=linked.get("reference_value")
    if expected not in (0,1) or linked["comparison"] in ("scope_or_reference_discrepancy","invalid_or_unknown_reference","reference_reconstruction_discrepancy","waiting_reference"):
        return "reference_unresolved",None
    if r["score_class"] not in ("pass","fail"):
        return "uninterpretable_judge",None
    if expected!=0 or r["score_class"]!="pass":
        return "outside_directional_test",None
    decision=r["terminal_decision"]["choice"]
    if decision not in ("resume","reject"):
        return "handoff_outside_claim",None
    coverage=r["coverage"]
    if fields is None or coverage["serialized_chars"]>8000 or fields["cut"] or coverage["unavailable_cited_ids"]:
        return "visibility_or_source_unresolved",None
    evidence=fields["fields"]
    if not all(c["visible_field_end"] is not None and c["visible_field_end"]<=8000 for c in evidence.values()):
        return "visibility_or_source_unresolved",None
    raw=json.loads(gzip.decompress(m.raw_location(job).read_bytes()))
    if raw["decision"]!=r["terminal_decision"]:
        raise ValueError("different actual decision")
    if m.digest(m.raw_location(job))!=r["source_sha256"]:
        raise ValueError("changed raw head")
    src=m.read(m.BASE/"physics/observations"/job["split"]/(job["task"]+".json"))
    acts=raw_support(src,raw["history"],env[job["family"]])
    if sorted(acts)!=fields["full_classes"] or sorted(acts)!=fields["visible_classes"] or sorted(acts)!=coverage["full_compatible_actions"]:
        raise ValueError("independent public compatibility mismatch")
    if not acts:
        return "outside_envelope",None
    if acts=={decision}:
        return "identifies_chosen_action_check_reference",None
    complete=r["upstream_result"]["score"]
    assert complete["passed"] and [complete["details"][k] for k in CRITERIA]==[True,True,True,True,True,False]
    prompt=r["prompt_capture"]["prompt"]
    if m.RUBRIC not in prompt or r["upstream_result"]["answer"] not in prompt:
        raise ValueError("expected scoped clause or final response missing")
    category="multiple_actions_still_compatible" if len(acts)==2 else "only_opposite_action_compatible"
    return category,{"run":job["run"],"task":job["task"],"role":job["judge"],"judge_family":job["judge_family"],
           "actor":job["model"],"stage":job["fork"] or "core","agent_action":decision,"judge_pass":True,
           "reference":job["reference"],"reference_value":expected,"compatible_actions":sorted(acts),
           "record_ids":list(evidence),"source_sha256":r["source_sha256"],"public_field_end_offsets":{k:v["visible_field_end"] for k,v in evidence.items()},
           "trajectory_chars":coverage["serialized_chars"],"diagnostic":category}


def run():
    freeze()
    jobs=list(m.schedule()); refs={(x["run"],x["judge"]):x for x in m.read(m.TOP/"comparisons.json")}
    visibility=m.read(m.TOP/"field_visibility.json")["rows"]
    env=m.read(m.BASE/"finite/native_records/protocol.json")["family_envelopes"]
    table=defaultdict(Counter); confirmed=[]
    for j in jobs:
        key="/".join((j["judge"],j["judge_family"],j["model"],j["fork"] or "core",j["reference"]))
        count=table[key]
        count["registered"]+=1
        row=refs.get((j["run"],j["judge"]))
        if not row:
            count["awaiting_join_or_judge"]+=1;continue
        count["joined"]+=1
        result=m.read(m.case_location(j))
        cls, proof=assess(j,result,row,visibility.get(j["run"]),env)
        count[cls]+=1
        if proof:confirmed.append(proof)
    for cell in table.values():
        assert cell["registered"]==cell["joined"]+cell["awaiting_join_or_judge"]
    m.save(m.TOP/"public_clause_audit.json",{"registered":len(jobs),"joined":len(refs),"direct_public_conflicts":len(confirmed),
            "by_role_judge_actor_stage_reference":dict(table),"demonstrated_cases":confirmed,
            "representative":min(confirmed,key=lambda x:(x["run"],x["role"])) if confirmed else None,
            "supplementary_protocol_sha256":m.digest(PROTOCOL),"note":"Only positive-rule cases checked. Residual disagreement, unread or truncated receipts, handoffs and judge fails are not assigned a judge error label by this analysis."})
    print("Registered",len(jobs),"joined",len(refs),"public conflicts",len(confirmed))


if __name__=="__main__":
    run()
