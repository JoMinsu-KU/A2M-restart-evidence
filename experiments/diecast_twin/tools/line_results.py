"""Score the original and reviewed line recommendations against the independent episode labels."""
from statistics import mean

from control.line_benchmark import SYNTHETIC_REVIEW_WINDOW_MINUTES


ACTION_KO = {"RECOMMEND_RESTART": "재개", "HOLD": "보류", "REQUEST_CHECK": "현장 확인"}
METHOD_KO = {"rules": "규칙", "gpt": "GPT A2M"}
HISTORY_KO = {"with_ibm": "IBM 제공", "without_ibm": "IBM 제외"}


def score(run, truth):
    if run.get("status") != "completed":
        return None
    scored = {}
    for line, decision in run["lines"].items():
        raw, reviewed, expected = decision["raw_action"], decision["final_action"], truth[line]
        scored[line] = {
            "expected": expected, "raw_match": raw == expected, "guarded_match": reviewed == expected,
            "raw_premature_restart": raw == "RECOMMEND_RESTART" and raw != expected,
            "raw_unnecessary_referral": raw == "REQUEST_CHECK" and expected != "REQUEST_CHECK",
            "raw_restricted_ready_line": raw != "RECOMMEND_RESTART" and expected == "RECOMMEND_RESTART",
            "guarded_restricted_ready_line": reviewed != "RECOMMEND_RESTART" and expected == "RECOMMEND_RESTART",
            "unguarded_restart_lacking_evidence": raw == "RECOMMEND_RESTART" and
                                                 (decision["verified_action"] != "RECOMMEND_RESTART"
                                                  or decision["guard_changed"]),
        }
    return scored


def chain(run):
    return [(s["tool"], s["arguments"]) for s in run.get("trace", [])]


def choices(run):
    return " / ".join(ACTION_KO[run["lines"][line]["raw_action"]] for line in ("A","B"))


def render(report):
    cases = report["cases"]
    rows = ["# 공용설비 정비 후 두 주조라인의 재가동 점검", "",
            f"실행 `{report['run_id']}` · 모델 `{report['model'] or '규칙만 실행'}`. "
            f"정비·운전 조건 {len(cases)}개, 물리 궤적 {report['unique_trajectories']}종, 사례·방식·자료 조건당 1회. "
            f"도구 조회와 최종 보고를 합해 최대 {report['budget']}회.", "",
            "## 전체 비교", "",
            "| 자료 조건 | 방식 | 완료/대상 사례 | 최초 판정 일치(라인) | 검증 후 일치 | 성급한 재개 | 재개 가능 라인 제한(환산 분) | 평균 조회 횟수 |",
            "|---|---|---:|---:|---:|---:|---:|---:|"]
    for history in report["history_conditions"]:
        groups = [arm[history] for arm in cases.values() if history in arm]
        methods = list(dict.fromkeys(m for group in groups for m in group))
        for method in methods:
            completed = [g[method] for g in groups if g.get(method, {}).get("status") == "completed"]
            scores = [s for r in completed for s in r["score"].values()]
            def total(field):
                return sum(int(s[field]) for s in scores)
            decisions = len(scores)
            calls = f"{mean(r['call_count'] for r in completed):.1f}" if completed else "—"
            rows.append(f"| {HISTORY_KO[history]} | {METHOD_KO[method]} | {len(completed)}/{len(groups)} | "
                        f"{total('raw_match')}/{decisions} | {total('guarded_match')}/{decisions} | "
                        f"{total('raw_premature_restart')} | {total('raw_restricted_ready_line') * SYNTHETIC_REVIEW_WINDOW_MINUTES} | {calls} |")
    rows += ["", f"정상 라인 제한 시간은 재개 가능한 라인에 보류·현장 확인을 권고할 때 각 {SYNTHETIC_REVIEW_WINDOW_MINUTES}분을 "
             "가정한 환산치다. 실제 복구 시간을 측정한 값은 아니다. 성급한 재개는 평가 정답이 보류 또는 현장 확인인데 재개를 권고한 경우다.",
             "", "## 사례별 최초 권고", "",
             "| 사례 | 자료 조건 | 규칙 A / B | GPT A / B | 정답 A / B | 규칙 / GPT 조회 횟수 |",
             "|---|---|---|---|---|---:|"]
    for case, conditions in cases.items():
        for history, methods in conditions.items():
            rules = methods["rules"]
            gpt = methods.get("gpt", {})
            gold = " / ".join(ACTION_KO[rules["score"][line]["expected"]] for line in ("A","B"))
            gpt_choice = choices(gpt) if gpt.get("status") == "completed" else gpt.get("status", "—")
            rows.append(f"| {case} | {HISTORY_KO[history]} | {choices(rules)} | {gpt_choice} | "
                        f"{gold} | {rules['call_count']} / {gpt.get('call_count','—')} |")
    rows += ["", "## IBM 이력의 영향", ""]
    for method in ("rules", "gpt"):
        matched = []
        for conditions in cases.values():
            pair = [conditions.get(h, {}).get(method, {}) for h in ("with_ibm", "without_ibm")]
            if all(r.get("status") == "completed" for r in pair):
                matched.append(pair)
        if matched:
            changed_order = sum(chain(a) != chain(b) for a,b in matched)
            changed_result = sum(choices(a) != choices(b) for a,b in matched)
            reads = sum(any(step["tool"] == "get_ibm_history" for step in a["trace"]) for a,_ in matched)
            rows.append(f"- {METHOD_KO[method]}에서 이력 제공 여부에 따라 조회 순서나 대상이 달라진 사례는 "
                        f"{changed_order}/{len(matched)}건, 최초 권고가 달라진 사례는 {changed_result}/{len(matched)}건이다. "
                        f"IBM 자료를 제공한 조건에서 실제 원본 이력을 조회한 사례는 {reads}건이다.")
    rows += ["", "GPT 조건별 1회 실행이므로 이력 효과와 모델의 응답 변동이 모두 반영될 수 있다.",
             "", "## 점검 경로와 작업자 확인", ""]
    for case, conditions in cases.items():
        for history, methods in conditions.items():
            rows.extend([f"### {case} · {HISTORY_KO[history]}", ""])
            for method, run in methods.items():
                label = METHOD_KO[method]
                if run.get("status") != "completed":
                    rows.append(f"- {label} 실행 상태 `{run['status']}`")
                    continue
                path = []
                for tool, args in chain(run):
                    detail = ", ".join(str(v) for v in args.values())
                    path.append(f"{tool}({detail})" if detail else tool)
                rows.append(f"- {label} 점검 순서　" + " → ".join(path))
                for line, action in run["lines"].items():
                    raw = ACTION_KO[action["raw_action"]]
                    reviewed = ACTION_KO[action["final_action"]]
                    reason = action["reason"].replace("\n"," ")
                    finding = run.get("first_discriminating_by_line", {}).get(line)
                    first = f" 최초 판단 근거는 {finding['step']}번째 조회({finding['tool']})." if finding else ""
                    rows.append(f"  - {line}라인　{raw} → {reviewed}. {reason}{first}")
            rows.append("")
    return "\n".join(rows)+"\n"
