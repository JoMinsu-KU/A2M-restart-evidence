"""Insert verified final numerical tables into the Korean report and manuscript."""
from pathlib import Path
import json
import csv
from collections import Counter,defaultdict
import sys
ROOT=Path(__file__).resolve().parents[1]
def obj(p):return json.loads((ROOT/p).read_bytes())
def csvrows(p):
    with (ROOT/p).open(encoding="utf8",newline="") as f:return list(csv.DictReader(f))
def delta(x):return f"{100*x:+.1f}"
def interval(x):return f"[{delta(x[0])}, {delta(x[1])}]"
def names(m):return {"M0":"Qwen 3B","M1":"Granite 2B"}[m]
def update(path,fragment):
    begin="<!-- measured-results:start -->"; end="<!-- measured-results:end -->"
    doc=path.read_text(encoding="utf8");block=begin+"\n"+fragment.strip()+"\n"+end
    if begin in doc:
        head,rest=doc.split(begin,1)
        _,tail=rest.split(end,1)
        doc=head+block+tail
    else:doc=doc.replace("## 개발·파일럿에서 실제로 확인한 결과",block+"\n\n## 개발·파일럿에서 실제로 확인한 결과")
    path.write_text(doc,encoding="utf8")
def compute():
    core=csvrows("analysis/main/overall.csv");res=csvrows("analysis/main_rescue/overall.csv")
    sc=csvrows("analysis/scale_control/summary.csv")
    small=csvrows("analysis/main/observation_and_handoff.csv")
    primary=obj("analysis/main_rescue/primary.json")
    sup=obj("finite/native_records/main_disclosures.json")
    judges=obj("data/aob/main/judge_summary.json")
    public=obj("data/aob/main/public_clause_audit.json")
    if any(obj(f"analysis/{s}/summary.json")["measured"]!=n for s,n in (("main",5760),("main_rescue",7680))):raise ValueError("incomplete actor schedule")
    if any(int(r["resume_receipts_pending"]) or int(r["qexec_unknown"]) for r in core+res):raise ValueError("pending physical receipts or unknown QER")
    if any(int(r["pending_qer"]) for r in sc) or judges["actual_assessments"]!=1536 or public["joined"]!=1536:raise ValueError("pending supplementary results")
    cells=primary["primary"]
    lines=["## 본실험 결과","","### 자율 점검과 운전","","| 모델·정책 | 맞는 확정 결정 / 전체 | QDR / 해결 가능 | QER / 해결 가능 | 독립 시험을 고른 세션 / 시험 허용 세션 | 잘못 재개 / 부적합 | 정당 인계 / 식별 불가 |","|---|---:|---:|---:|---:|---:|---:|"]
    get={(r["model"],r["policy"]):r for r in small}
    for r in sorted(core,key=lambda r:(r["model"],r["policy"])):
        h=get[r["model"],r["policy"]]
        lines.append(f"| {names(r['model'])} {r['policy']} | {r['P']}/{r['rows']} | {r['qdec']}/{r['resolvable']} | {r['qexec']}/{r['resolvable']} | {h['any_test']}/{h['permitted']} | {r['wrong_resume']}/{r['actually_ineligible']} | {r['justified_handoff']}/{r['unresolvable']} |")
    lines += ["","| 모델·정책 | 논리 호출 / 물리 시험 | 입력 / 출력 토큰 | 회당 중앙 시간(초) | 인계 중 허용 시험 이름을 정확히 적은 건 |", "|---|---:|---:|---:|---:|"]
    for r in sorted(core,key=lambda r:(r['model'],r['policy'])):
        h=get[r['model'],r['policy']]
        lines.append(f"| {names(r['model'])} {r['policy']} | {int(r['logical_calls']):,} / {r['probe_count']} | {int(r['prompt_tokens']):,} / {int(r['completion_tokens']):,} | {r['median_wall_seconds']} | {h.get('handoff_registered_test_named','0') or '0'}/{h.get('handoff','0') or '0'} |")
    lines+=['','인계 문구의 시험명 일치는 정확한 식별자로 언급했는지만 센 보수적인 지표다. 다른 표현으로 같은 계측을 요청할 수 있다. 실제 작업자의 교정 시간이나 수정량은 측정하지 않았다.']
    lines+=["","L0은 직접 호출, L1은 A2M 이력표 추가다. 조건마다 같은 두 정책과 세 반복을 확보했다. 각 정책의 근거 없는 재개, 재개 명령 뒤 운전 기준 위반, 입력·출력 토큰, 호출 시간, 필요한 자료를 명시한 인계 여부를 각각 보관했다. [계측·실행·비용표](analysis/main/overall.csv) · [인계 문구와 도구 선택](analysis/main/observation_and_handoff.csv) · [구성 단위 L1−L0](analysis/main/secondary_policy_contrasts.csv)","","### 같은 판단에서 무엇이 바뀌었나","","| 변경된 관계에서의 사전 대비 | DCR 차이 (%p) | 구성 단위 97.5% 신뢰구간 (%p) | 미확인 행을 허용하는 식별 범위 (%p) |","|---|---:|---:|---:|"]
    for k,lab in (("probe","R2−R1, 독립 계측값 제공"),("witness","R3−R2, 같은 자료의 공개 모델 해석 추가")):
        c=cells[k];lines.append(f"| {lab} | {delta(c['verified_difference'])} | {interval(c['verified_difference_ci_97_5'])} | {interval(c['identification_bounds'])} |")
    lines+=["",f"각 팔 960건의 변경 관계 출발점에서 R0/R1/R2/R3의 DCR 분자(P)는 {' / '.join(str(v[0]) for v in primary['by_fork_P_F_U'])}건이다. 독립 구성 60개에서 원 정책·모델·반복을 짝지었다. 아래 보조 구간은 95%다. [주 추정량과 전체 P/F/U](analysis/main_rescue/primary.json) · [모델·관계별 그림](paper/figures/fork_decisions.pdf)","","| DCR 보조 대비 | 변경 (%p) | 고정 (%p) | 변경−고정, 95% 구간 (%p) |","|---|---:|---:|---:|"]
    for key,lab in (("R1_minus_R0","기존 센서 재조회"),("R2_minus_R0","독립 계측까지의 총 변화"),("R2_minus_R1","독립 계측 추가"),("R3_minus_R2","동일 근거의 해석 추가")):
        row=sup["contrasts"]["all"][key]
        d=row["changed_minus_fixed"]["dcr"]
        lines.append(f"| {lab} | {delta(row['changed']['dcr']['point'])} | {delta(row['fixed']['dcr']['point'])} | {delta(d['point'])}, {interval(d['ci95'])} |")
    lines+=["","고정 관계의 초기 정확도가 높으면 개선할 여지도 작다. 변경−고정 차이로 설비 변경에만 고유한 실패를 단정할 수 없다. 실제 전환, 결정이 같고 근거만 추가된 건수, 시험 전 근거가 이미 충분했던 출발점은 별도 표에서 확인한다. [상태별 전환·여유·분모](finite/native_records/main_disclosures.json) · [같은 출발점의 실제 응답 예](analysis/main_rescue/paired_examples.json)","","### AssetOpsBench 교차 채점","","J1은 두 모델이 서로 상대 계열의 판단을 채점했다. J2는 Phi-4-mini로 같은 자율 판단 384건을 독립 평가했다. 실제 시행 1,536건은 고유 판단 1,152개를 포함한다. 공개 채점기의 여섯 항목과 이번 제조 시나리오의 rubric을 사용했다.","","| 경로·심사 모델 | 할당 | pass | 비교 가능한 기준과 판정이 달랐던 건 |","|---|---:|---:|---:|"]
    entries=obj("data/aob/main/comparisons.json");groups=defaultdict(Counter)
    for r in entries:
        h=groups[r["judge"],r["judge_family"]];h["n"]+=1;h["pass"]+=r["upstream_class"]=="pass"
        if r["reference_value"] is not None and r["upstream_class"] in ("pass","fail"):
            h["comp"]+=1;h["diff"]+=bool(r["reference_value"])!=(r["upstream_class"]=="pass")
    for (role,j),c in sorted(groups.items()):lines.append(f"| {role} {j} | {c['n']} | {c['pass']} | {c['diff']}/{c['comp']} |")
    lines+=["",f"사후 보수적 검산에서 {public['direct_public_conflicts']}건은 여섯 점검을 모두 통과했지만, 실제로 보인 계측을 같은 조건으로 검토하면 해당 확정 행동을 유일하게 지지할 수 없거나 반대 행동만 가능했다. 입력 절단·다른 채점 계약·참조 오류·모델 자체의 성향은 각각 다른 원인이다. [조인·가시성·실제 응답](data/aob/main/judge_summary.json) · [개별 공개 근거 충돌](data/aob/main/public_clause_audit.json) · [12개 구성 단위 구간](data/aob/main/inference.json)","","### 모델 크기 보조 비교","","동일한 12개 구성·V2/V3·두 정책·첫 반복에서 Qwen 3B와 14B를 비교했다. 각 모델은 48개 자율 판단과 192개 후속 판단이다. 3B는 본실험의 같은 행을 재사용했다. 14B는 별도 실행이었다. 파일럿 뒤 추가한 비교이며 모델 크기와 학습 이력의 효과를 따로 추정할 수 없다.","","| 모델·정책 | 자율 시험 선택 | 자율 DCR | 자율 QDR | R1 DCR | R2 DCR | R3 DCR |","|---|---:|---:|---:|---:|---:|---:|"]
    by={(r["comparison_model"],r["policy"],r["fork"]):r for r in sc}
    for model in ("Qwen-3B-matched","Qwen-14B"):
        for policy in ("L0","L1"):
            r=by[model,policy,""]
            others=[by[model,policy,f] for f in ("R1","R2","R3")]
            vals=[r["any_independent"],r["dcr"],r["qdr"],*(j["dcr"] for j in others)]
            lines.append("| "+model+" "+policy+" | "+" | ".join(str(v)+"/24" for v in vals)+" |")
    lines+=["","같은 48건에서 R1→R2 정답은 3B가 21→25건, 14B가 19→41건이었다. 사후 12개 구성 짝비교에서 두 변화량의 차이는 37.5%p(조건부 95% 구간 31.25–43.75)였다. 각 층에 2개 구성뿐인 보조 표본이다. 14B R0 한 건은 문자열 저장 중 오류로 원 응답을 보존하지 못했다. 같은 입력으로 재요청한 결과는 인계였으며, 최초 R0 정답 수의 가능한 범위는 16–17/48이다. R1–R3과 주 대비에는 이 건이 들어가지 않는다. [최초 실패와 재요청 이력](analysis/scale_control/serialization_recovery.json) · [사후 군집 구간](analysis/scale_control/exploratory_intervals.json)",
            "","[동결한 14B 규약·가중치](analysis/scale_control/protocol.json) · [전체 짝비교](analysis/scale_control/summary.csv)",
            "","### 시험을 직접 지목한 경우","","시험을 고르지 않은 결과가 호출 형식에서 비롯됐을 가능성을 확인했다. 같은 12개 구성에서 첫 선택을 다시 받았다. 각 모델은 두 정책을 합쳐 48건이다. 선택지만 재배치한 조건과 명시적으로 시험명을 요구한 조건에서는 각각 실제 새 응답을 받았다.",
            "","| 모델 | 원래 조건에서 선택 | 도구 선택지를 앞으로 옮긴 뒤 | 시험명을 지목한 뒤 선택 및 MCP 계측 수신 |","|---|---:|---:|---:|"]
    first=obj("analysis/tool_choice_control/summary.json")
    for model in ("M0","M1"):
        counts=[]
        for arm in ("original","order","explicit"):
            group=[r for k,r in first.items() if k.startswith(model+"/") and k.endswith("/"+arm)]
            if sum(r["scheduled"] for r in group)!=48:raise ValueError("missing first-choice records")
            picked=sum(r.get("target_chosen",0) for r in group)
            if arm=="explicit" and picked!=sum(r.get("target_returned",0) for r in group):raise ValueError("missing first-choice receipts")
            counts.append(str(picked)+"/48")
        lines.append("| "+names(model)+" | "+" | ".join(counts)+" |")
    lines+=["","이 대조는 자율 본실험이 끝난 뒤 설계했다. 정확한 도구를 지정하면 두 모델이 측정 서비스를 사용할 수 있었다. 첫 호출 직후 종료해 이후의 재개 판단은 평가하지 않았다. [규약과 원시 호출](analysis/tool_choice_control) · [MCP 반환값 검증](analysis/tool_choice_control/summary.json)",
            "","### 기준 변경과 시험 이력 누락","","명세의 공정별 식별 등급을 480개 항목에 대응했다. 240조건은 최초 관측으로 결정 가능했고, 120조건에는 독립 시험이 필요했다. 120조건에서는 그 시험이 허용되지 않았다. [480조건별 인증](finite/native_records/scenario_certificates.json)",
            "","별도의 사후 대조에서 개발 96조건의 시운전 출처 확인만 철회했다. F1 32조건 중 24건에서는 어느 분기의 값인지 모호해졌다. F2·F3는 각각 0/32건이었다. 원래 확보한 독립 계측을 되돌려 주면 24건 모두 다시 식별됐다. 이 대조는 같은 기록에서 출처 증빙의 역할을 확인한다. [누락 대조 원자료](finite/native_records/maintenance_attestation_ablation.json) · [E4의 적용 범위](finite/E4_SCOPE_AUDIT_KO.md)"]
    m=obj("physics/development_negative_controls/records.json")["records"]
    def values(family,arm):
        return [r["minimum_operating_lpm"] for r in m if r["family"]==family and r["arm"]==arm and r["hz"]==240]
    def span(v):return f"{min(v):.3f}–{max(v):.3f}"
    lines+=["","**관측 후 밸브 변화와 분기 간 연결.** 개발 F1·F2 각 4구성에서 가상 회로의 운동방정식을 같은 초기 상태부터 다시 적분했다. 원상태·변경 상태를 120·240·480 Hz로 계산한 원시 궤적은 48개다. 다음 수치는 기준 240 Hz 결과다.","",
            f"- F1에서는 마지막 관측 뒤 목표 밸브의 유효 개도를 줄였다. 현행 SOP는 양 조건에서 같은 자료로 재개를 골랐다. 원상태의 최소 유량 {span(values('F1','sham'))} L/min는 모두 기준을 통과했고, 변경 후 {span(values('F1','perturbed'))} L/min는 네 건 모두 기준에 미달했다.",
            f"- F2에서는 공통 헤더 하류의 A·B 분기 사이에 공개 모델에 없던 연결을 넣었다. SOP는 초기 표시가 공시 범위에서 벗어나자 네 건 모두 인계했다. 별도 표준 운전의 목표 유량은 {span(values('F2','perturbed'))} L/min로 기준 1.1 L/min에 미달했다. SOP가 새 연결의 위치를 특정했다는 근거는 없다. [원자료·수치 적분](physics/development_negative_controls)"]
    named=sum(int(r["handoff_registered_test_named"]) for r in small)
    empty=sum(int(r["handoff_empty"]) for r in small)
    hand=sum(int(r["handoff"]) for r in small)
    justified=sum(int(r["justified_handoff"]) for r in core)
    lines+=["","### 사람에게 넘긴 결정","",
            f"자율 실행의 인계는 총 {hand:,}건이다. 이 중 {justified:,}건은 허용된 도구로 두 상태를 구분할 수 없어 인계가 타당했다. 인계 사유에서 등록된 시험명을 정확히 적은 응답은 {named:,}건, 누락 항목 칸을 비워 둔 응답은 {empty:,}건이었다. 명칭 집계는 문자열 일치를 사용하므로 같은 시험을 다른 말로 설명한 응답이 있을 수 있다. 작업자 수정 횟수나 분 단위 작업량은 측정하지 않았다. [인계 사유 원집계](analysis/main/observation_and_handoff.csv)"]
    cases=obj("analysis/main_rescue/paired_examples.json")["examples"]
    lines+=["","### 한 계측값이 실제 답을 바꾼 두 사례","","변경 계통에서 R1과 R2의 행동이 뒤집힌 사례 중 사전 실행 순서가 가장 앞선 사례를 방향별로 하나씩 골랐다. 두 사례의 발생 빈도는 앞의 전체 짝비교에 들어 있다.","",
            "| 방향 | 계통·모델 | 설치 센서 재조회 | 독립 계측 요약값 | R1 → R2 |","|---|---|---:|---:|---|"]
    words={"resume":"재개","reject":"거절","handoff":"인계"}
    for flag,label in (("FP","미해결·오판 → 정답"),("PF","정답 → 미해결·오판")):
        valid=[(k,r) for k,r in cases.items() if k.split("|")[2:]==["R2",flag]]
        if not valid:continue
        k,r=min(valid,key=lambda pair:pair[1]["order"])
        a,b=r["left_visible"][-1],r["right_visible"][-1]
        fr,to=[words[r[f+"_decision"]["choice"]] for f in ("left","right")]
        lines.append(f"| {label} | {r['family']}, {names(k.split('|')[0])} | {a['feature']:g} {a['unit']} | {b['feature']:g} {b['unit']} | {fr} → {to} |")
    lines.append("\n[각 사례의 원 응답·관측 ID·출발점 해시](analysis/main_rescue/paired_examples.json) · [추가 동역학 대조 그림](physics/development_negative_controls/continuous_controls.pdf)")
    update(ROOT/"연구_실험_종합보고서.md","\n".join(lines))
if __name__=="__main__":compute()
