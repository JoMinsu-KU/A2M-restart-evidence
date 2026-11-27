"""§6.4 separately certifies finite optimality, passive aliases, native envelope resolution and operating observations."""
from collections import Counter,defaultdict
from functools import lru_cache
import json
from pathlib import Path
from native_score import independently_supported,physical_truth,rows
from native_study import filehash,jsonfile

HERE=Path(__file__).resolve().parent
ROOT=HERE.parent
OUT=HERE/"native_records"

def candidate_matches(record,unit,interval):
    return record["unit"]==unit and interval[0]<=record["feature"]<=interval[1]

def direct_enumeration(obs,config):
    before=[];after=[]
    permitted=obs["permissions"]["probe"]
    for level in ("high","low"):
        act="resume" if level=="high" else "reject"
        scopes=("target",) if obs["commissioning"]["valid_for_target"] else ("target","other")
        for scope in scopes:
            field="primary_"+level if scope=="target" else "alias"
            unit=config["passive_unit" if scope=="target" else "alias_unit"]
            for adjacent in ("nominal","offset"):
                candidate=(act,scope,adjacent)
                if not candidate_matches(obs["passive"],unit,config[field]):continue
                before.append(candidate)
                if not candidate_matches(obs["fresh_core"],unit,config[field]):continue
                if permitted and not candidate_matches(obs["probe"],config["probe_unit"],config["probe_"+level]):continue
                after.append(candidate)
    assert before and after
    classes={c[0] for c in before}
    if len(classes)==1:return before,after,0,1.
    if not permitted:return before,after,None,0.
    high,low=config["probe_high"],config["probe_low"]
    assert high[1]<low[0] or low[1]<high[0]
    # The action classes alone determine the distinct outcomes of this only admissible active test.
    by_band=defaultdict(set)
    for act,scope,adjacent in before:
        band="probe_high" if act=="resume" else "probe_low"
        by_band[tuple(config[band])].add(act)
    assert len(by_band)==2 and all(len(c)==1 for c in by_band.values())
    return before,after,1,1.

def main():
    all_tasks=[t for t in rows(ROOT/"registry/tasks.jsonl") if t["split"] in ("id","ood")]
    shapes=json.loads((OUT/"protocol.json").read_bytes())["family_envelopes"]
    pairs=json.loads((OUT/"passive_service_equivalence.json").read_bytes())["by_base_pair"]
    refs={v["task"]:v for split in ("id","ood") for v in rows(OUT/split/"reference.jsonl")}
    records=[];families=defaultdict(list);counts=defaultdict(Counter)
    for task in all_tasks:
        tid,family,split,v=(task[k] for k in ("task","family","split","variant"))
        o=json.loads((ROOT/"physics/observations"/split/(tid+".json")).read_bytes())
        label=json.loads((ROOT/"physics/private/labels"/split/(tid+".json")).read_bytes())
        adequate=physical_truth(label,family);cfg=shapes[family]
        before,after,cost,prob=direct_enumeration(o,cfg)
        r=refs[tid];dp=r["exact_bound_on_public_discrete_response_model"]
        assert (len(before),len(after))==(r["initial_candidates"],r["full_candidates"])
        assert (dp["expected"],dp["worst"],dp["resolution_probability"])==(cost,cost,prob)
        acts={c[0] for c in after}
        result="identified" if len(acts)==1 else "ambiguous"
        assert result==r["resolution"]
        if result=="identified":assert acts=={"resume" if adequate else "reject"}
        full=[{"query":k,"feature":d["feature"],"unit":d["unit"]} for k,d in (
            ("read",o["passive"]),("fresh_read",o["fresh_core"]),(cfg["probe"],o["probe"])) if d]
        assert acts==independently_supported(o,full,cfg)
        alias=next((tag for tag in ("V2V3","V4V5") if v in (tag[:2],tag[2:])),None)
        passive=None
        if alias:
            pair=pairs[task["base"]+"/"+alias]
            assert pair["operating_eligible"][0]!=pair["operating_eligible"][1]
            assert (pair["independent_feature"] is not None)==o["permissions"]["probe"]
            passive=pair["passive_and_catalog_sha256"]
        condition_class="interface_structural" if result=="ambiguous" else "envelope_conditional"
        if result=="ambiguous":assert alias=="V4V5" and not o["permissions"]["probe"]
        row={**task,"native_action_resolvability":condition_class,"resolution":result,
             "native_public_envelope_readout":"envelope_conditional",
             "finite_tabular_optimality":"finite_exact","finite_exact_cost":cost,"finite_exact_budget_probability":prob,
             "paired_passive_equivalence":"interface_structural" if passive else "not_claimed",
             "matched_passive_sha256":passive,"sampled_operating_eligibility":"empirical_only",
             "observed_eligibility":adequate,"operating_raw_sha256":label["physical_source_sha256"]}
        records.append(row);families[family,v].append(row)
        for k in ("native_action_resolvability","native_public_envelope_readout","finite_tabular_optimality",
                  "paired_passive_equivalence","sampled_operating_eligibility"):counts[k][row[k]]+=1
    assert len(records)==480 and len(families)==24
    mapping={}
    for (f,v),group in families.items():
        c=group[0]
        stable=("native_action_resolvability","native_public_envelope_readout","resolution","finite_tabular_optimality",
                "finite_exact_cost","finite_exact_budget_probability","paired_passive_equivalence","sampled_operating_eligibility")
        assert all(all(r[k]==c[k] for k in stable) for r in group)
        assert len(group)==20 and Counter(r["split"] for r in group)=={"id":10,"ood":10}
        mapping.setdefault(f,{})[v]={k:c[k] for k in stable}|{"tasks":len(group),"operating_eligible_count":sum(r["observed_eligibility"] for r in group)}
    assert dict(counts["native_action_resolvability"])=={"envelope_conditional":360,"interface_structural":120}
    evidence=[OUT/"protocol.json",OUT/"passive_service_equivalence.json",ROOT/"tools/measurements.py",
              ROOT/"physics/verify_physics.py",HERE/"native_score.py",Path(__file__)]
    for s in ("id","ood"):evidence.extend([OUT/s/"reference.jsonl",ROOT/"physics/audits"/("independent_"+s+"_0.json")])
    jsonfile(OUT/"scenario_certificates.json",{"spec":"6.4","tasks":len(records),"scenario_types":24,"counts_by_claim":counts,
             "scope":"The grade describes the specified proposition, not confidence in a plant. Finite candidate costs are exact only on the discrete response table. Native positive identification assumes its calibrated instruments/response bands. Unresolvable V4/V5 have an indistinguishability witness at the actual deterministic public interface and no active diagnostic. No extrapolation from observed operating traces to new loads, plants or sensors.",
             "source_hashes":{p.relative_to(ROOT).as_posix():filehash(p) for p in evidence},"family_by_variant":mapping,"per_task":records})
    print("Independently classified",len(records),"tasks across",len(families),"family-variant cells",dict(counts["native_action_resolvability"]))

if __name__=="__main__":main()
