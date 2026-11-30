"""Update two live status files from receipts. Scheduled rows never count as completed."""
from datetime import datetime,timezone,timedelta
from pathlib import Path
import json
from collections import Counter
ROOT=Path(__file__).resolve().parents[1]

def count_files(paths,pattern):
    return sum(1 for path in paths for _ in path.rglob(pattern))
def filejson(path):
    return json.loads(path.read_bytes()) if path.exists() else {}
def write(name,lines):
    p=ROOT/name
    temp=p.with_suffix(".status.tmp")
    temp.write_text("\n".join(lines)+"\n",encoding="utf8")
    temp.replace(p)
def report():
    stamp=datetime.now(timezone(timedelta(hours=9))).isoformat(timespec="minutes")
    ranges={"파일럿 자율 판단":(("pilot",),"core",384),"파일럿 동일 상태 비교":(("pilot",),"rescue",48),"본실험 자율 판단 E2":(("id","ood"),"core",5760),"동일 상태 증거 공개 E3":(("id","ood"),"rescue",7680)}
    rows=[];stored={}
    for name,(splits,experiment,total) in ranges.items():
        n=count_files([ROOT/"live"/s/experiment/p/m for s in splits for p in ("L0","L1") for m in ("M0","M1")],"*.json.gz")
        rows.append(f"| {name} | {n:,} / {total:,} ({100*n/total:.1f}%) | 원시 응답을 포함한 시행 파일 |")
        stored[experiment,total]=n
    audits=[filejson(ROOT/"finite/native_records"/s/"audit.json") for s in ("id","ood")]
    classical=sum(a.get("B0_B5_runs",0) for a in audits)
    rows.append(f"| 본실험 고전 정책 B0–B5 | {classical:,} / 2,880 | 공개 관측·물리 정답을 독립 대조한 시행 |")
    eol=filejson(ROOT/"data/eol_agents/summary.json")
    rows.append(f"| E6 제조 실측 | {eol.get('rows',0)} / 512 | 32개 취득의 128조건, 두 모델 및 두 정책 |")
    judge=filejson(ROOT/"data/aob/main/judge_summary.json")
    work=ROOT/"data/aob/main"
    lines=["# 연구 진행 상태","",f"파일 기준 갱신 시각 {stamp} (한국 표준시). 각 단계의 분모와 집계 단위가 달라 전체를 하나의 백분율로 합산하지 않았다.","",
           "| 단계 | 확인된 수 / 계획 | 집계 기준 |","|---|---:|---|",*rows,"",
           "심사기는 [공개 코드 출력과 상태](data/aob/main/judge_summary.json), 선택적 편향 실험은 [192회 일정](finite/stress/schedule.jsonl)에서 추적한다. 모델이 확정 판단을 반환한 건과 그 결정에 대한 운전 영수증 검증 건은 따로 집계한다.","",
           "[파일럿 판정과 자원](protocols/PILOT_DECISION.md) · [실험 등록부](EXPERIMENT_REGISTRY.md) · [수치와 범위](RESULTS_SUMMARY.md) · [재개 순서](NEXT_ACTION.md)"]
    write("RESEARCH_STATUS.md",lines)
    todos=[]
    if stored["core",5760]<5760:todos.append("공개 계측 파일이 검증된 설비에서 등록된 E2를 이어간다. 이미 받은 모델 응답은 같은 입력 해시로 재사용한다.")
    if stored["rescue",7680]<7680:todos.append("각 E2 원시 이력이 준비된 뒤 E3의 R0–R3을 모두 실행하고 누락 ID를 다시 확인한다.")
    todos+=["미처리 재개 명령마다 별도 모의 운전을 수행해 원시 기록과 영수증 해시를 대조한다. score_live → arm_analysis → 독립 채점 순으로 주 대비를 확인한다.",
            "벤치마크 심사와 출처별 판정 불일치를 대조한 뒤 표와 그림을 갱신한다. 최종 원고·통합 보고서의 숫자와 분모를 원본 해시와 대조한다."]
    write("NEXT_ACTION.md",["# 현재 위치에서 재개","",f"기준 시각 {stamp} (KST).","",*[f"{i}. {s}" for i,s in enumerate(todos,1)],"",
         "[실행 절차](REPRODUCIBILITY.md) · [원래 실험 명세](inputs/spec.md) · [실행 원본](live)"])
    print(f"Status updated: core {stored['core',5760]} and rescue {stored['rescue',7680]} archived episodes.")
if __name__=="__main__":report()
