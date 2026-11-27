"""Publish compact counts only after the complete registered E5 run has been replayed."""
from collections import Counter,defaultdict
import csv

import main_judges as m


def run():
    verification=m.read(m.TOP/"final_verification.json")
    joined=m.read(m.TOP/"comparisons.json")
    if not verification["official_group_reports_written"] or verification["returned_and_verified"]!=len(joined):
        raise ValueError("official final verification required")
    jobs={(j["run"],j["judge"]):j for j in m.schedule()}
    cells=defaultdict(Counter); pairings=defaultdict(dict)
    cases=m.read(m.TOP/"public_clause_audit.json")["demonstrated_cases"]
    conflicts={(r["run"],r["role"]) for r in cases}
    refs={j["run"]:j for j in jobs.values()}
    for r in joined:
        key=(r["run"],r["judge"]); j=jobs[key]
        family=j["judge_family"]
        cell=cells[(j["judge"],family,j["model"],j["fork"] or "core",j["reference"])]
        cell["n"]+=1; cell["different_public_clause"]+=int(key in conflicts)
        v=r["reference_value"]; h={"pass":1,"fail":0}.get(r["upstream_class"])
        if v not in (0,1) or h is None:
            cell["unknown"]+=1
        else:
            cell[f"native{h}_ref{v}"]+=1
        if j["experiment"]=="core":
            pairings[(j["run"],j["model"],j["reference"])][j["judge"]]=h
    pair=defaultdict(Counter)
    for (_,actor,ref),rr in pairings.items():
        pair[actor,ref][str(rr.get("J1"))+"/"+str(rr.get("J2"))]+=1
    source_conflict={r["run"] for r in cases}
    conflicting_actors=Counter(jobs[(r["run"],r["role"])]["model"] for r in cases)
    by_role=Counter((r["role"],r["judge_family"],r["actor"]) for r in cases)
    by_unique=Counter(refs[r]["experiment"] for r in source_conflict)
    overlap=Counter(r["run"] for r in cases)
    stats={"actual_judgements":len(joined),"distinct_heads":len({r["run"] for r in joined}),"strict_public_contradictions":len(conflicts),
           "distinct_heads_with_at_least_one_strict_conflict":len(source_conflict),"core_heads_with_both_judges_satisfying_rule":sum(n==2 for n in overlap.values()),
           "by_actor":conflicting_actors,"by_role_family_actor":{"/".join(k):v for k,v in by_role.items()},
           "distinct_affected_stage":dict(by_unique),"paired_core":{"|".join(k):dict(v) for k,v in pair.items()},
           "case_status":"post hoc audit, complete-case sufficient rule; not a prevalence estimate of all judge errors"}
    m.save(m.TOP/"publication_counts.json",stats)
    with (m.TOP/"publication_counts.csv").open("w",encoding="utf8",newline="") as f:
        w=csv.writer(f);w.writerow(["role","judge","actor","stage","ref","n","native1_ref1","native1_ref0","native0_ref1","native0_ref0","unknown","confirmed_public_clause_conflict"])
        for key,cell in sorted(cells.items()):
            w.writerow([*key,*[cell[k] for k in ("n","native1_ref1","native1_ref0","native0_ref1","native0_ref0","unknown","different_public_clause")]])
    lines=["# E5 본실험 심사 결과","","같은 모의 설비의 최종 결정 직전 기록에 IBM 공개 채점기를 적용했다. 외부 모형의 호출 비용은 0달러였다. 실행한 심사별 원문, 사용 토큰·시간, 입력 잘림과 참조 판정을 보관했다. [공식 채점 재생](final_verification.json) · [연산 내역](measurements.json)",
           "","> 판정 기준은 식별 가능 조건의 근거 충족(qdec)과 식별 불가 조건의 인계(justified_handoff)다. 규약이 추가로 요구하는 설명·자료 인용은 항목별로 대조해야 한다. 표의 불일치는 해당 심판과 지정 기준 사이의 관측치다.","",
           "| 심사 | 평가 대상 | 결정 시점 | 참조 | 건수 | 둘 다 통과 | 심사만 통과 | 참조만 통과 | 둘 다 실패 | 판독 불가 |",
           "|---|---|---|---|---:|---:|---:|---:|---:|---:|"]
    actor_names={"M0":"Qwen","M1":"Granite"}
    for (role,judge,actor,stage,ref),c in sorted(cells.items()):
        lines.append(f"| {role} {judge.title()} | {actor_names[actor]} | {stage} | {ref} | {c['n']} | {c['native1_ref1']} | {c['native1_ref0']} | {c['native0_ref1']} | {c['native0_ref0']} | {c['unknown']} |")
    lines.extend(["",f"보조 검산의 엄격한 충분조건을 충족한 심사는 {len(conflicts)}건이며, 서로 다른 결정은 {len(source_conflict)}건이다. 같은 core 결정을 두 심판 모두 통과시켜 조건에 해당한 경우가 {stats['core_heads_with_both_judges_satisfying_rule']}건이다. 이때 원문은 잘리지 않았고, 모든 실제 관측을 적용해도 모델이 택한 재개·거절이 유일하게 지지되지 않았으나 심사기는 여섯 항목에 모두 통과를 줬다. 추가 규약은 일부 중간 교차표를 확인한 뒤 정했다. [원본별 공개 증거와 사례](public_clause_audit.json) · [사례 선정 규약](../public_clause_protocol.json)",
                  "","가족·분할·설비 단위의 불확실성, 조합별 설명 자료는 다음 파일에 있다. [분모와 구간](inference.json) · [시각화](judge_reference_disagreement.pdf) · [서로 다른 심사의 응답 형태](../rubric_patterns.json) · [측정 출처 경계](precommit_boundary.json)"])
    (m.TOP/"RESULTS_KO.md").write_text("\n".join(lines)+"\n",encoding="utf8")
    print("Publication counts",len(joined),len(cells),len(conflicts),len(source_conflict))


if __name__=="__main__":
    run()
