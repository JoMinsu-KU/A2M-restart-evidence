"""Evaluate frozen graph search and a patched/unpatched written inspection on the real stand API."""
from collections import Counter
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from control.adapt_contract import PROFILES, environment
from control.adapt_planners import (HYPOTHESES, Step, conclusion, feasible_steps, graph_catalogue,
                                   issue, kg_plan, observe_fact, score_trial, warranted)
from control.adapt_tools import NativeTransport, load_capture
from tools.compare_meters import save_json

OUT = ROOT/"evidence/adaptive/benchmark"
METHODS = ("kg","legacy_frozen","legacy_rebound","legacy_repaired")


def make_sop(facts,steps):
    ops={s.fact:s for s in steps}
    if any(k not in ops for k in facts):
        return None
    return [{"fact":k,"endpoint":ops[k].endpoint,"phase":ops[k].phase} for k in facts]


FROZEN_SOP = make_sop(("position","command"),feasible_steps(graph_catalogue(environment("position",0))))


def apply_edits(before,edits):
    out = [dict(row) for row in before]
    for edit in edits:
        i=edit["index"]
        if edit["op"]=="remove":
            out.pop(i)
        elif edit["op"]=="add":
            out.insert(i,dict(edit["value"]))
        else:
            out[i]=dict(edit["value"])
    return out


def edits_between(before,after):
    # A commissioning ticket can replace, add or remove a whole numbered procedure
    # row. Use minimum edit distance at this explicitly declared granularity.
    n,m=len(before),len(after)
    distance=[[0]*(m+1) for _ in range(n+1)]
    for i in range(n,-1,-1):
        for j in range(m,-1,-1):
            if i==n or j==m:
                distance[i][j]=n-i+m-j
            else:
                distance[i][j]=min(distance[i+1][j+1]+(before[i]!=after[j]),
                                   1+distance[i+1][j],1+distance[i][j+1])
    i=j=0
    edits=[]
    while i<n or j<m:
        if i<n and j<m and distance[i][j]==distance[i+1][j+1]+(before[i]!=after[j]):
            if before[i]!=after[j]:
                edits.append({"op":"replace","index":j,"before":before[i],"value":after[j]})
            i+=1; j+=1
        elif i<n and distance[i][j]==1+distance[i+1][j]:
            edits.append({"op":"remove","index":j,"before":before[i]})
            i+=1
        else:
            edits.append({"op":"add","index":j,"value":after[j]})
            j+=1
    if apply_edits(before,edits)!=after:
        raise ValueError("Procedure patch cannot reproduce proposed operator changes")
    return edits


def corrected_sop(steps,before=FROZEN_SOP):
    # Operator substitute is selected before any live measurement. The library is
    # disclosed so these maintenance counts are not mistaken for measured human time.
    candidates=[]
    for recipe in (("position","command"),("branch","command"),("force","retime","force_after"),
                   ("force","common","retime","common_after")):
        plan=make_sop(recipe,steps)
        if plan:
            edits=edits_between(before,plan)
            candidates.append((len(edits),len(plan),plan,edits))
    if not candidates:
        plan=make_sop(("force",),steps)
        return plan,edits_between(before,plan)
    _,_,plan,edits=min(candidates,key=lambda c:c[:2])
    return plan,edits


def scripted(send,env,plan):
    ops=graph_catalogue(env)
    facts,raw,ids,choices={},{},[],[]
    trial=None
    for row in plan:
        step=Step(row["fact"],row["endpoint"],row["phase"],1)
        try:
            result=issue(step,send,trial)
        except ValueError as err:
            choices.append({**row,"rejected":str(err)})
            break
        if step.fact=="retime":
            trial=result["trial"]
        facts[step.fact]=observe_fact(step,result,ops,raw)
        raw[step.fact]=result
        ids.append(result["receipt_id"])
        choices.append({**row,"observation":facts[step.fact]})
        if warranted(facts):
            break
    return {**conclusion(facts,ids),"choices":choices}


def cases():
    for profile,cause,variant in product(PROFILES,HYPOTHESES,range(2)):
        uid=sha256(f"adaptive-cases-v1/{profile}/{cause}/{variant}".encode()).hexdigest()[:9]
        yield {"id":"A"+uid,"profile":profile,"cause":cause,"variant":variant}


def run():
    specs=sorted(cases(),key=lambda s:s["id"])
    rows=[]
    manual={}
    protocol={"cases":specs,"methods":METHODS,"budget":8,"legacy_template":FROZEN_SOP,
              "policy":"All policies receive exactly the same native AAS and MCP, actual observations are hidden until a test is picked.",
              "maintenance":"For each manifest reset to the original two-row procedure. A replacement/addition/removal edits one complete numbered row. Frozen-to-repair tickets were actually applied using scripted operator substitutes. No human times measured. Also count changes from an address-matched original recipe to isolate the procedure change from address renaming.",
              "source_sha256":{name:sha256((ROOT/name).read_bytes()).hexdigest() for name in
                        ("control/adapt_planners.py","control/adapt_scoring.py","control/adapt_contract.py","control/adapt_tools.py","tools/compare_adapt.py")}}
    save_json(OUT/"protocol.json",protocol)
    for spec in specs:
        cfg,cause,variant=(spec[k] for k in ("profile","cause","variant"))
        base=load_capture(cfg,cause,variant,"baseline")
        after=load_capture(cfg,cause,variant,"retime") if cfg=="aggregate_trial" else None
        for method in METHODS:
            log=[]
            with NativeTransport(cfg,cause,variant) as wire:
                env=wire.call("get_aas",{})
                actual_env=environment(cfg,variant)
                if env!=actual_env:
                    raise ValueError("Input AAS snapshot differs by arm")
                def send(name,args):
                    try:
                        value=wire.call(name,args)
                    except ValueError as err:
                        log.append(dict(name=name,arguments=args,error=str(err)))
                        raise
                    log.append(dict(name=name,arguments=args,result=value))
                    return value
                if method=="kg":
                    dec=kg_plan(send,env)
                    edits=[]
                elif method=="legacy_frozen":
                    dec=scripted(send,env,FROZEN_SOP)
                    edits=[]
                elif method=="legacy_rebound":
                    rebound=make_sop(("position","command"),feasible_steps(graph_catalogue(env)))
                    if rebound:
                        dec=scripted(send,env,rebound)
                    else:
                        dec={**conclusion({},[]),"choices":[{"missing":"current aux valve position or command"}]}
                    edits=[]
                else:
                    plan,edits=corrected_sop(feasible_steps(graph_catalogue(env)))
                    applied=apply_edits(FROZEN_SOP,edits)
                    dec=scripted(send,env,applied)
                    matched_before=make_sop(("position","command"),feasible_steps(graph_catalogue(environment("position",variant))))
                    matched_plan,matched_edits=corrected_sop(feasible_steps(graph_catalogue(env)),matched_before)
                    if apply_edits(matched_before,matched_edits)!=applied or matched_plan!=applied:
                        raise ValueError("Address-matched repair fails to reproduce executed instructions")
                    manual[f"{cfg}-v{variant}"]={"before":FROZEN_SOP,"after":applied,"edits":edits,"rows_edited":len(edits),
                            "address_matched_original":matched_before,"edits_from_address_matched":matched_edits,
                            "address_matched_rows_edited":len(matched_edits)}
                score=score_trial(spec,env,log,dec,base,after)
                rows.append({"case":spec,"method":method,"score":score,"trace":log,"decision":dec,"rows_edited":len(edits)})
    summary={}
    for method in METHODS:
        arm=[r for r in rows if r["method"]==method]
        fields=("raw_correct","grounded_correct","first_attempt_grounded","targeted_handoff","unsupported_definite","calls","cost","invalid_calls","distractor_reads")
        summary[method]={"n":len(arm),**{k:sum(r["score"][k] for r in arm) for k in fields}}
        summary[method]["no_sop_edit_and_grounded"]=sum(r["score"]["grounded_correct"] and r["rows_edited"]==0 for r in arm)
        summary[method]["paths_by_profile"]={p:dict(Counter(" + ".join(r["score"]["paths"]) or "unsupported"
                                                                for r in arm if r["case"]["profile"]==p)) for p in PROFILES}
    save_json(OUT/"sop-edits.json",manual)
    save_json(OUT/"trials.json",rows)
    save_json(OUT/"summary.json",summary)
    print(json.dumps(summary,indent=2))


if __name__=="__main__":
    run()
