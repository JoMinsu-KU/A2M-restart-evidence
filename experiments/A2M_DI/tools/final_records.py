"""Close the research logs using the reconciled final tables. Keep earlier experimental history."""
from pathlib import Path
import csv
import json
from collections import Counter
from report_tables import ROOT, obj, csvrows, delta, interval

def block(path,text):
    p=ROOT/path
    main=p.read_text(encoding="utf8").split("<!-- final-audit -->",1)[0].rstrip()
    p.write_text(main+"\n\n<!-- final-audit -->\n"+text.strip()+"\n",encoding="utf8")

def write(path,text):
    (ROOT/path).write_text(text.strip()+"\n",encoding="utf8")

def metric(c):
    return f"{delta(c['verified_difference'])}%p (97.5% 구간 {interval(c['verified_difference_ci_97_5'])})"

def main():
    core=csvrows("analysis/main/overall.csv")
    rescue=csvrows("analysis/main_rescue/overall.csv")
    s14=csvrows("analysis/scale_control/summary.csv")
    if sum(int(r["rows"]) for r in rescue)!=7680 or any(int(r["resume_receipts_pending"]) or int(r["qexec_unknown"]) for r in core+rescue):raise ValueError("decision or physical outcome pending")
    independent=obj("finite/native_records/independent_v4_main_main_rescue_execution.json")
    if independent["per_run_mismatches"] or independent["rescue_requests_matched_to_actual_core"]!=7680:raise ValueError("independent audit incomplete")
    a=obj("analysis/main_rescue/primary.json")
    sup=obj("finite/native_records/main_disclosures.json")
    judges=obj("data/aob/main/judge_summary.json")
    public=obj("data/aob/main/public_clause_audit.json")
    if public["joined"]!=1536 or judges["actual_assessments"]!=1536:raise ValueError("external adjudication unfinished")
    if len(s14)!=20 or any(int(r["pending_qer"]) for r in s14):raise ValueError("scale adjudication unfinished")
    documented=obj("analysis/tool_choice_control/summary.json")
    def count_test(model,arm):
        return sum(v.get("target_chosen",0) for k,v in documented.items() if k.startswith(model+"/") and k.endswith("/"+arm))
    interface=(f"첫 선택의 메뉴 순서만 바꾸면 Qwen {count_test('M0','order')}/48, Granite {count_test('M1','order')}/48이 대상 시험을 골랐다. "
               f"시험명을 지목해 요청하면 각각 {count_test('M0','explicit')}/48, {count_test('M1','explicit')}/48이었다.")
    measured, interpreted=a["primary"]["probe"],a["primary"]["witness"]
    effects=metric(measured)+" · "+metric(interpreted)
    nums=[v[0] for v in a["by_fork_P_F_U"]]
    receipts=sum(int(r["resumes"]) for r in rescue)
    non=sum(int(r["handoffs"])+int(r["rejects"]) for r in rescue)
    errs=sum(int(r["executed_violations"]) for r in rescue)
    change=sup["switches"]["all"]["changed"]["all_prefixes"]["R2_minus_R1"]
    wrong,hand,new=[change.get(key,0) for key in ("wrong_to_correct","handoff_to_correct","same_correct_action_new_support")]
    results=(f"독립 계측값을 추가한 R2−R1의 정답률 차이는 {metric(measured)}, 같은 계측의 공개 모형 해석을 추가한 R3−R2는 {metric(interpreted)}였다. "
             f"분모는 변경 조건의 같은 출발점 960개씩이다. R0부터 R3까지 맞는 확정 결정은 {', '.join(str(n) for n in nums)}건이었다.")
    def reference(c):
        lo,hi=c["verified_difference_ci_97_5"]
        if lo>=.1:return "양의 10%p 기준을 구간 전체에서 넘었다"
        if hi<=-.1:return "음의 10%p를 구간 전체에서 넘는 감소였다"
        if lo>-.1 and hi<.1:return "구간 전체가 −10~+10%p 안에 있었다"
        return "구간이 사전 실용 참고선(절댓값 10%p)에 걸쳤다"
    meaning=f"독립 계측의 효과는 {reference(measured)}. 해석 추가의 효과는 {reference(interpreted)}."
    note=f"독립 측정을 보인 뒤 오판에서 옳은 확정 결정으로 {wrong}건, 인계에서 옳은 확정 결정으로 {hand}건이 바뀌었다. {new}건은 이미 맞혔던 행동을 유지하면서 처음으로 근거를 갖췄다."
    headline=(f"- **시험을 고르는 단계.** 현재 설비의 점검 절차(SOP)는 식별 가능한 360조건 모두에서 근거를 갖춘 판단을 내렸다. Qwen 3B와 Granite 2B는 시험을 요청할 수 있던 자율 실행 4,320건에서 한 번도 시험을 고르지 않았다.\n"
              f"- **판단이 바뀌는 단계.** {results} {meaning}\n- **점수를 읽을 때.** {note}\n"
              f"- **AssetOpsBench와 현장 자료.** IBM 공개 채점 경로를 적용한 1,536건 가운데 공개된 근거와 통과 판정이 직접 충돌한 경우는 {public['direct_public_conflicts']}건(서로 다른 판단 {len({r['run'] for r in public['demonstrated_cases']})}개)이었다. 실제 공압·전류 시험 자료는 32회 취득에서 가져왔으며, 작업자의 재가동 승인과 개입 시간은 관측하지 않았다.")
    report=ROOT/"연구_실험_종합보고서.md"
    doc=report.read_text(encoding="utf8")
    left,right=doc.split("## 연구 목적",1)
    left=left.split("## 결과부터 보면",1)[0].rstrip()
    report.write_text(left+"\n\n## 결과부터 보면\n\n"+headline+"\n\n## 연구 목적"+right,encoding="utf8")
    block("RESULTS_SUMMARY.md","## 본실험과 보조 검산\n\n"+headline+"\n\n"+interface+"\n\n[전체 수치·사례·그림](연구_실험_종합보고서.md) · [13,440건 독립 채점](finite/native_records/independent_v4_main_main_rescue_execution.json) · [원고 PDF](paper/manuscript.pdf)")
    def count_s14(field):
        return sum(int(r[field]) for r in s14 if r["comparison_model"]=="Qwen-14B" and not r["fork"])
    status=f"""# 연구 진행 상태

| 단계 | 확인한 수 / 등록한 수 | 근거 |
|---|---:|---|
| 개발·파일럿 | 개발 24구성, 파일럿 12구성·96조건, 자율 384/384, 추가 판단 48/48 | [개발 점검](protocols/READINESS.md) · [파일럿 통과](protocols/PILOT_DECISION.md) |
| E1 물리 | 본실험 60구성·480조건, 수동 관측 동일 120쌍 | [수동 계측 독립 검산](finite/native_records/passive_service_equivalence.json) |
| E2 정책 | B0–B5 2,880/2,880, C0–C1 960/960, 모델 5,760/5,760 | [정책·도구 횟수](analysis/main/overall.csv) |
| E3 처치 | 1,920개 출발점, 7,680/7,680 후속 판단 | [효과와 군집 구간](analysis/main_rescue/primary.json) |
| E4 구조 변화·편향 | 본실험 ID 30 / OOD 30 구성, 편향 대조 192/192 | [구조 검산](finite/native_records/structural_overlap.json) · [편향 결과](finite/stress/decision/combined.json) |
| E5 외부 채점 | 1,152개 다른 제안에 실제 심사 1,536/1,536 | [공개 채점 경로](data/aob/main/judge_summary.json) |
| E6 제조 측정 | 32개 미사용 취득·128조건, 자율 512/512, 별도 관측 제공 128/128 | [실측 반응](data/README.md) |
| 보조 모델·인터페이스 | 14B 자율 48/48·분기 192/192, 첫 도구 선택 192/192 | [같은 계열 대조](analysis/scale_control/summary.csv) · [도구 호출](analysis/tool_choice_control/summary.json) |
| E7 (선택) | IBM 공개 데모 3개 실행. 원래 mini-35 전체 결과 없음 | [정답·시나리오 누락 및 실행 기록](data/aob/preflight.json) |

원본에서 재구성한 13,440개 본실험 결정 중 별도 분석기와 다른 판정은 0건이다. E2와 E3는 같은 기초 설비를 사용해 별도 분모로 보고한다. [통합 보고서](연구_실험_종합보고서.md) · [재현](REPRODUCIBILITY.md) · [영문 원고](paper/manuscript.pdf)"""
    write("RESEARCH_STATUS.md",status)
    block("EXPERIMENT_REGISTRY.md","## 종료 시점의 실적\n\n[단계별 실제 수와 분모](RESEARCH_STATUS.md). E0–E6의 필수 계획을 실행했다. E7 원형 mini-35의 평가자료는 고정한 배포본에서 복원하지 못했다. 추가 14B 240건과 첫 선택 192건은 사전 주 실험의 분모에서 제외했다.")
    block("EXPERIMENT_LOG.md",f"""## 본실험 종료 기록

1. 자율 판단 5,760건에서 실제 모의 재개 3,206건과 무구동 2,554건을 확인했다. 1,097회가 모의 운전 기준을 위반했다.
2. 같은 출발점 비교 7,680건에서 실제 모의 재개 {receipts:,}건(기준 위반 {errs:,}건), 거절·인계 뒤 무구동 {non:,}건이었다. 독립 채점기는 7,680개 요청을 원 대화에 연결하고 1,920개 4분기를 전부 확인했다. [판정 일치 및 수집 단위](finite/native_records/independent_v4_main_main_rescue_execution.json)
3. 1,536건의 실제 평가와 1,152개 고유 제안을 연결했다. 14B의 자율 48건 중 독립 시험 선택은 {count_s14("any_independent")}건, 근거를 갖춘 결정은 {count_s14("qdr")}건이었다. {interface} [14B](analysis/scale_control/summary.csv) · [인터페이스](analysis/tool_choice_control/summary.json)
4. 두 주 대비의 고정 60구성·10,000회 군집 재표집을 독립 경로에서 재계산했다. {effects}. [근거와 반대 결과](CLAIM_EVIDENCE_MATRIX.md)""")
    block("MASTER_PLAN.md","## 완료 판정\n\n[실행 수와 근거](RESEARCH_STATUS.md) · [주장별 최종 판정](CLAIM_EVIDENCE_MATRIX.md) · [논문 심사 검토](paper/REVIEW_DISPOSITION_KO.md). E0–E6 필수 설계와 보조 대조를 확인했다. 선택 E7 원형 mini-35는 고정 배포본의 누락을 기록했다. 학회 제출 결정과 저자 승인은 연구팀에 남아 있다.")
    write("NEXT_ACTION.md","""# 연구 인계

- **연구 검토** — [통합 보고서](연구_실험_종합보고서.md)와 [영문 원고 PDF](paper/manuscript.pdf)에서 결과와 한계를 확인한다. 이미 실행된 주 실험에는 대기 중인 시행이 없다.
- **수치 재현** — [재현 절차](REPRODUCIBILITY.md)에서 원본 재채점, 독립 검산, 표·그림 생성을 진행한다. 다시 모델을 호출하지 않아도 원 수치를 검증할 수 있다.
- **제출 판단** — [독립 심사](data/FINAL_MANUSCRIPT_REVIEW_KO.md)와 [원고 수정 내역](paper/REVIEW_DISPOSITION_KO.md)을 확인한다. 저자들이 영문 표기·소속·기여·최종 내용·공개 범위를 확정한 뒤 제출한다. [저자 확인 항목](paper/AI_USE_AND_RELEASE.md)
- **후속 연구** — 현장 재가동의 정답과 작업자 개입 시간을 확보하려면 별도의 제조 현장 자료 및 참관 연구가 필요하다. 공개 EOL과 이 연구의 지그·유량 시뮬레이션이 제공하는 증거의 범위는 [명세 대조](CLAIM_EVIDENCE_MATRIX.md)에 기록했다.""")
    matrix=f"""# 주장과 근거의 대응

| ID | 사전 주장 | 필요한 실험 | 결과 근거 | 반대 결과와 대안 설명 | 적용 범위 | 판정 | 논문에서 쓸 수 있는 문장 |
|---|---|---|---|---|---|---|---|
| C0 | 당시 관측, 선택한 행동, 실제 이행을 구분해 평가할 수 있다 | E1/E2/E3, 독립 재채점 | [13,440개 원시 이력](finite/native_records/independent_v4_main_main_rescue_execution.json) | 여기서 QDR과 QER은 같은 수였다. 절차 구분만으로 새 운전 실패 유형을 발견했다고 할 수 없다. | 60개 모의 구성과 각 제안 이후 모의 운전 | SUPPORTED | 자율 판단에서 1,509/4,320건이 당시 근거와 실제 운전 결과를 모두 충족했다. |
| C1 | 수동 관측이 같아도 운전 적합성이 반대인 설비가 있고 독립 시험이 이를 가를 수 있다 | 공개·비공개 분리, 시험과 운전 각각의 모델 | [120쌍 수동 대조](finite/native_records/passive_service_equivalence.json) | 고정된 감지 경로와 공개 응답 범위, 계통별 한 종류의 점검을 가정했다. 현장 잡음과 모든 고장에 적용하기 어렵다. | 유량계 포트·공통 헤더·고정 지그의 지정 조건 | SUPPORTED | 시험을 허용한 60쌍은 구분했고, 허용하지 않은 60쌍은 동일한 수동 표시만 얻었다. |
| C2 | 독립 계측 제공과 공개 모형 해석이 확정 결정에 주는 변화를 같은 출발점에서 구분한다 | E3 변경과 고정 관계의 사전 DCR 대비·전환·신뢰구간 | [두 주 대비](analysis/main_rescue/primary.json) · [전환과 고정관계 대조](finite/native_records/main_disclosures.json) | {meaning} 지지가 추가된 상태에서 같은 답을 유지한 사례가 있었다. 구조·모델에 걸친 보편적 개선은 단정할 수 없다. | 60구성, 두 지정 모델·두 표시 정책·두 반복 | SUPPORTED | 독립 계측과 추가 해석의 평균 DCR 차이는 각각 {effects}였다. |
| C3 | 같은 시점의 제안을 평가기·적격성 기준·강한 점검 절차와 대조할 수 있다 | E2 공통 AAS·도구, E5 실제 judge·동일 주장·가시성 감사 | [SOP·EC²](finite/native_records/secondary_clustered.json) · [동일 공개 주장](data/aob/main/public_clause_audit.json) | rubric·심사 가중치와 물리 기준이 다르며, 한 개의 제안에 평가가 여러 번 배정됐다. | IBM 고정 채점 경로·현지 rubric·12개 사전 표집 구성 | SUPPORTED | {public['direct_public_conflicts']}건은 통과했지만 공개된 근거가 그 확정 행동을 유일하게 지지하지 못했다. |
| 후속 해석 1 | A2M 이력 표시가 일관된 성능 우위를 준다 | 같은 모델·정보·예산의 L1−L0 | [정책별 차이](analysis/main/secondary_policy_contrasts.csv) | Qwen은 QDR −0.28%p, Granite는 −8.15%p. 현행 SOP는 360/360이었다. | 이력 어댑터와 두 본실험 모델 | UNSUPPORTED | 이력 표시의 효과는 모델과 판단 종류에 따라 달랐다. |
| 후속 해석 2 | 실제 공정 재개 안전성과 사람의 교정 시간을 검증했다 | 현장 운전 결과·전문가의 판정과 소요 시간 | [실측의 범위](data/eol/verification.json) | 외부 실측은 한 날짜에 취득한 원래 EOL 기록이며 근거 적격성만 확인한다. | AFPM·실제 금형 공정·HCR5와 현장 작업자 | NOT_TESTED | 현장 운전·전문가 승인으로의 일반화에는 추가 자료가 필요하다. |

[원래 주장 계약](inputs/spec.md) · [가까운 선행연구 및 기존 연구 차이](paper/ACADEMIC_CONTRACT_KO.md) · [독립 검토](data/FINAL_MANUSCRIPT_REVIEW_KO.md)"""
    write("CLAIM_EVIDENCE_MATRIX.md",matrix)
    print("Bound final research logs to adjudicated primary and supplementary tables.")

if __name__=="__main__":main()
