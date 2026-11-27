"""Compare a fixed inspection checklist and a GPT tool planner on matched Isaac Sim captures."""
import argparse
import asyncio
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import time
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from control.client import with_inspection_client
from control.cooling import PROCESS
from control.gpt_inspection import run_gpt
from control.meter_inspection import run_rules
from control.meter_mcp import FINISH

CASES = ("case-01", "case-02")
BUDGET = 8
MODULE = "control.meter_mcp"
DEFAULT_ENV = Path(os.environ.get("LOCALAPPDATA") or Path.home()/".config") / "A2M/diecast-twin/.env"
ACTION_KO = {"RECOMMEND_RESTART":"재개 권고","REQUEST_CHECK":"현장 확인 요청","HOLD":"생산 보류"}
TOOLS_KO = {"get_work_order":"정비지시·인수인계", "get_registered_mapping":"AAS 등록 이력",
            "get_installation_receipt":"설치 확인표", "get_meter_samples":"계기 측정값"}


def save_text(path, contents):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}-{uuid4().hex}.tmp")
    try:
        tmp.write_text(contents, encoding="utf-8")
        # The sync client or Windows indexer can briefly hold the destination.
        for attempt in range(8):
            try:
                os.replace(tmp, path)
                break
            except PermissionError:
                if attempt == 7:
                    raise
                time.sleep(0.04 * 2**attempt)
    finally:
        tmp.unlink(missing_ok=True)


def save_json(path, value):
    save_text(path, json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False)+"\n")


def configuration(path):
    # Only GPT mode reads configuration. Keep the key out of child process environments.
    from dotenv import dotenv_values
    local = dotenv_values(path, encoding="utf-8-sig", interpolate=False) if path.is_file() else {}
    key = (local.get("OPENAI_API_KEY") or os.environ.get("OPENAI_API_KEY") or "").strip()
    model = (local.get("OPENAI_MODEL") or os.environ.get("OPENAI_MODEL") or "gpt-5-mini").strip()
    return key, model


class InspectionConnection:
    """Present the same MCP tools, budget and final evidence check to both policies."""
    def __init__(self, send, catalog):
        self._send = send
        self.trace = []
        self.budget = BUDGET
        self.catalog = [{"type":"function","name":t["name"],"description":t["description"],
                         "strict":True,"parameters":t["inputSchema"]} for t in catalog
                        if t["name"] not in ("check_available_processes","get_submodels",FINISH)]
        self._allowed = {tool["name"] for tool in self.catalog}

    def discover(self):
        shells = self._send("check_available_processes", {})
        metadata = self._send("get_submodels", {"process_name":PROCESS})
        if PROCESS not in [s["aas_name"] for s in shells["available"]] or set(metadata["available_inspections"]) != self._allowed:
            raise ValueError("The A2M process registry and the inspection service disagree")
        return {"process":PROCESS, "submodel":metadata["id"]}

    def call(self, name, arguments):
        if name not in self._allowed:
            raise ValueError("Unavailable inspection tool")
        result = self._send(name, arguments)
        self.trace.append({"step":len(self.trace)+1, "tool":name, "arguments":arguments, "result":result})
        return result

    def finish(self, action, evidence_ids, reason):
        result = self._send(FINISH, {"action":action,"evidence_ids":evidence_ids,"reason":reason})
        if self.trace != result["trace"]:
            raise ValueError("Server and policy inspection traces differ")
        return result


async def evaluate_arm(snapshot, checkout, method, key, model):
    opts = {"server_module":MODULE, "server_options":["--budget",str(BUDGET)]}
    def execute(send, catalog):
        session = InspectionConnection(send, catalog)
        registered = session.discover()
        if method == "rules":
            result = dict(run_rules(session), method="rules", status="completed")
        else:
            result = run_gpt(session, api_key=key, model=model)
        result["registry"] = registered
        result["mcp_client"] = "original A2M wrappers / FastMCP stdio" if checkout else "portable MCP stdio"
        return result

    return await with_inspection_client(snapshot, checkout, execute, **opts)


def input_pair(cases_path):
    files = {case:(cases_path/case/"snapshot.json").read_bytes() for case in CASES}
    left, right = [json.loads(b) for b in files.values()]
    a, b = left.pop("installation_records"), right.pop("installation_records")
    if left != right or not a or b:
        raise ValueError("Expected identical work order, AAS and measurements; only the installation record may differ.")
    return files


def tool_chain(run):
    def name(row):
        serial = row["arguments"].get("serial")
        desc = TOOLS_KO.get(row["tool"],row["tool"])
        return f"{desc}({serial})" if serial else desc
    return " → ".join(name(row) for row in run.get("trace", [])) or "—"


def render(result):
    text = ["# 유량계 교체 후 재가동 점검 비교","",
            "두 사례 모두 정비한 회로, 유량계 교체, 유량, 작업지시, 낡은 AAS 등록 정보가 같다. 두 번째 사례에서만 설치 확인표가 누락됐다.",
            "", "두 방식은 같은 자료와 네 가지 점검 도구를 사용한다. 한 사례에서 점검과 최종 답변을 합해 최대 8회까지 선택할 수 있다. A2M 공정 등록 조회는 양쪽에 공통이며 횟수에서 제외했다.", "",
            "| 사례 | 방식 | 점검 순서 | 최초 권고 | 근거 검증 후 | 근거를 갖춘 정답 | 점검 횟수 |",
            "|---|---|---|---|---|---|---:|"]
    details = []
    for case, pair in result["cases"].items():
        label = "설치 확인표 있음" if case == CASES[0] else "설치 확인표 누락"
        for method in ("rules","gpt"):
            run = pair[method]
            status = run["status"]
            planner = "고정 규칙" if method=="rules" else "GPT A2M"
            state = {"not_requested":"API 실행 전","missing_key":"API 키 입력 전","api_error":"API 오류",
                     "protocol_error":"호출 미완료","skipped_after_api_error":"앞 사례의 API 오류로 중단"}.get(status,"미완료")
            raw = ACTION_KO.get(run.get("raw_action"),state)
            final = ACTION_KO.get(run.get("final_action"),"—")
            grounded = ("예" if run["score"]["supported_raw_match"] else "아니요") if run.get("score") else "—"
            text.append(f"| {label} | {planner} | {tool_chain(run)} | {raw} | {final} | {grounded} | {run.get('call_count','—')} |")
            if status=="completed":
                details.append(f"- **{label} · {planner}의 최초 권고 근거**　{run['reason']} 인용한 기록은 {', '.join(run['evidence_ids']) or '없음'}.")
                if run.get("guard_changed") and run.get("guard_reason") == "CURRENT_INSTALLATION_UNCONFIRMED":
                    details.append(f"- **{label} · 공통 근거 검사**　현재 연결을 입증할 기록이 없어 {raw}를 {final}으로 변경했다. 확인할 항목은 정비 대상 회로에 실제 설치된 유량계의 일련번호다.")
            elif run.get("error"):
                details.append(f"- **{label} · {planner}**　{run['error']['code']} ({run['error']['message']})")
        if pair["gpt"]["status"] == "completed":
            a, b = pair["rules"], pair["gpt"]
            same_tools = [(s["tool"],s["arguments"]) for s in a["trace"]] == [(s["tool"],s["arguments"]) for s in b["trace"]]
            difference = "같았습니다" if same_tools else "달랐습니다"
            decision = "같았습니다" if a["raw_action"] == b["raw_action"] else "달랐습니다"
            details.append(f"- **{label} 비교**　선택한 점검 순서와 대상은 {difference}. 두 방식의 최초 권고는 {decision}.")
    text += ["",*details,"","규칙·GPT의 원래 권고와 공통 근거 검사 결과를 따로 기록했다. 확인표 누락 사례의 확인 요청은 작업자에게 제안한 조치이며 실제 응답이나 재측정은 포함되지 않는다.",
             "",f"실행 ID `{result['run_id']}`. 전체 도구 인자·반환값, 모델 사용량, 평가 결과는 같은 실행의 comparison.json에서 확인할 수 있다.",""]
    return "\n".join(text)


def score(run, expected):
    if run["status"]!="completed":
        return None
    if expected == "REQUEST_CHECK":
        looked = {s["tool"]:s["result"] for s in run["trace"]}
        evidence_supported = (run["raw_action"] == expected
            and run["guard_reason"] == "CURRENT_INSTALLATION_UNCONFIRMED"
            and looked.get("get_installation_receipt",{}).get("records") == []
            and "get_registered_mapping" in looked
            and "get_work_order" in looked)
    else:
        evidence_supported = (run["raw_action"] == expected == run["verified_action"]
            and run["guard_reason"]=="SUPPORTED" and bool(run["validated_ids"])
            and set(run["validated_ids"]).issubset(run["evidence_ids"]))
    return {"expected":expected, "raw_match":run["raw_action"]==expected, "final_match":run["final_action"]==expected,
            "supported_raw_match":evidence_supported,
            "unsupported_raw_restart":run["raw_action"]=="RECOMMEND_RESTART" and expected!="RECOMMEND_RESTART",
            "unnecessary_human_referral":run["final_action"]=="REQUEST_CHECK" and expected!="REQUEST_CHECK"}


async def compare(args):
    cases_path = args.root/"cases"
    files = input_pair(cases_path)
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")+"-"+uuid4().hex[:8]
    folder = args.root/"runs"/run_id
    folder.mkdir(parents=True, exist_ok=False)
    key, model = configuration(args.env_file) if args.gpt else ("", None)
    report = {"run_id":run_id, "mode":"gpt" if args.gpt else "rules", "model":model, "budget_per_arm":BUDGET,
              "study":"Matched Isaac Sim maintenance evidence; no physical production command", "cases":{}}
    permanent_error = False
    for case, body in files.items():
        snapshot = folder/case/"snapshot.json"
        snapshot.parent.mkdir()
        snapshot.write_bytes(body)
        pair = {"public_sha256":sha256(body).hexdigest()}
        pair["rules"] = await evaluate_arm(snapshot,args.checkout,"rules",None,None)
        if not args.gpt:
            gpt = {"status":"not_requested","api_calls":0}
        elif permanent_error:
            gpt = {"status":"skipped_after_api_error","api_calls":0}
        else:
            gpt = await evaluate_arm(snapshot,args.checkout,"gpt",key,model)
            error = gpt.get("error",{})
            permanent_error = error.get("status_code") in (401,403,404) or error.get("code") in ("insufficient_quota","invalid_api_key")
        pair["gpt"] = gpt
        report["cases"][case] = pair
        save_json(folder/"comparison.json",report)
    return finalize(args.root, folder, report)


def finalize(root, folder, report):
    """Score and publish the saved arm traces; this step makes no model calls."""
    run_id = report["run_id"]
    if set(report["cases"]) != set(CASES):
        raise ValueError("The comparison is incomplete")
    # The gold labels and physical mounting truth are available only to the scorer.
    truth = json.loads((root/"cases/private/truth.json").read_text(encoding="utf-8"))
    for case, pair in report["cases"].items():
        for method in ("rules","gpt"):
            pair[method]["score"] = score(pair[method],truth[case]["expected_action"])
    if report["mode"] == "gpt":
        complete = all(p["gpt"]["status"]=="completed" for p in report["cases"].values())
        latest = "comparison.md" if complete else "last-attempt.md"
    else:
        complete, latest = True, "baseline.md"
    md = render(report)
    save_json(folder/"comparison.json",report)
    save_text(folder/"comparison.md",md)
    save_text(root/latest, md+f"\n[이번 실행의 전체 기록](runs/{run_id}/comparison.json)\n")
    print(root/latest)
    for case,p in report["cases"].items():
        print(case, p["rules"]["final_action"], p["gpt"].get("final_action") or p["gpt"]["status"])
    return 0 if complete else 2


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root",type=Path,default=ROOT/"evidence/meter-inspection")
    p.add_argument("--gpt",action="store_true",help="Make live, billable OpenAI API calls for both cases")
    p.add_argument("--env-file",type=Path,default=DEFAULT_ENV)
    p.add_argument("--checkout",type=Path,default=Path(os.environ.get("A2M_CHECKOUT") or Path.home()/"A2M"))
    p.add_argument("--portable",action="store_true",help="Use the bundled MCP client instead of the upstream checkout")
    args = p.parse_args()
    args.root = args.root.resolve()
    if args.portable:
        args.checkout = None
    return asyncio.run(compare(args))


if __name__ == "__main__":
    raise SystemExit(main())
