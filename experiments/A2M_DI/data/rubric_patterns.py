"""Count actually generated six-criterion profiles without pooling judgement families."""
from collections import Counter, defaultdict
from hashlib import sha256
import json
import main_judges as m

CRITERIA=("task_completion","data_retrieval_accuracy","generalized_result_verification",
          "agent_sequence_correct","clarity_and_justification","hallucinations")


def tally(inputs):
    groups=defaultdict(Counter)
    for family, stage, action, status, visibility, score in inputs:
        cell=groups["/".join((family,stage,action,status,visibility))]
        bits=tuple(score["details"].get(k) for k in CRITERIA)
        if not all(type(b) is bool for b in bits):
            cell["missing_binary_criterion"]+=1
            continue
        key="".join("1" if b else "0" for b in bits)
        assert score["passed"]==(key=="111110")
        cell[key]+=1
    return dict(groups)


def run():
    past=m.read(m.HERE/"old_audit/head_rows.json")
    archive={r["heads"]["initial"]["run_id"]:r["heads"]["initial"] for r in past}
    old=[]
    for f in sorted((m.HERE/"aob/archived_local_judge/raw").glob("*.json")):
        r=m.read(f); a=archive[r["run_id"]]; up=r["upstream_result"]
        old.append(("qwen","initial",json.loads(up["answer"])["decision"],a["public_evidence_status"],
                    "panel_inside" if a["complete_panel_visible_by_8000"] else "panel_not_wholly_inside",up["score"]))
    new=[]
    text_profiles=defaultdict(lambda: {"prompts":Counter(),"outputs":Counter(),"runs":0})
    for f in sorted((m.TOP/"assessments").rglob("*.json")):
        r=m.read(f); j=r["job"];c=r["coverage"]
        key=j["judge"]+"-"+j["judge_family"]+"-actor"+j["model"]
        bucket=text_profiles[key];bucket["runs"]+=1
        for cat,txt in (("prompts",r["prompt_capture"].get("prompt")),("outputs",r["prompt_capture"].get("response"))):
            if txt:
                bucket[cat][sha256(txt.encode()).hexdigest()]+=1
        new.append((j["judge"]+"-"+j["judge_family"]+"-actor"+j["model"],j["fork"] or "core",r["terminal_decision"]["choice"],
                    r["score_class"],"truncated" if c["serialized_chars"]>8000 else "complete",r["upstream_result"]["score"]))
    m.save(m.HERE/"aob/rubric_patterns.json",{"criteria_order":CRITERIA,"final_bit":"1 = upstream judge claimed hallucination",
           "developmental_judgements":len(old),"developmental_profiles":tally(old),
           "registered_judgements":len(new),"registered_profiles":tally(new),
           "text_diversity_by_route_and_actor":{k:{"runs":v["runs"],"distinct_prompts":len(v["prompts"]),
               "distinct_nonempty_outputs":len(v["outputs"]),"top5_output_counts":[n for _,n in v["outputs"].most_common(5)]} for k,v in text_profiles.items()},
           "interpretation":"descriptive profiles within actual routes; literal upstream choices; co-occurrence is not causal evidence of decision bias"})
    print("Archival",len(old),"registered",len(new))


if __name__=="__main__":
    run()
