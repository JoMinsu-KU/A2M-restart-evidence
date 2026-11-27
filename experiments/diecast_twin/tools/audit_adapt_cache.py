"""Compare a bare model's receipt check with the A2M client on genuine current/cached readbacks."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from itertools import product
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from control.adapt_agent import function,validate_observation
from control.adapt_tools import Stand
from control.gpt_inspection import request_response,checked_call
from tools.compare_meters import configuration,DEFAULT_ENV,save_json

OUT = ROOT/"evidence/adaptive/cache"
REVIEW = function("review_observation","Decide whether the received measurement belongs to this request.",
                  {"accept":{"type":"boolean"},"reason":{"type":"string"}})
INSTRUCTIONS = """Audit one returned industrial measurement. Accept a receipt only when its
endpoint, signal role, source, unit, equipment, installation scope, snapshot checksum, measurement
window and trial match the current request. Window is inclusive 5.0..6.0 with 21 samples.
The receipt has a content ID. The publisher's acquisition digest is trusted for this exercise.
An old measurement can be internally well formed and plausible. Check all the public fields.
Use review_observation, give a brief reason."""


def samples(kind,variant,stale):
    p = {"scope":"aggregate_trial","epoch":"branch","trial":"aggregate_trial","device":"position"}[kind]
    base = Stand.from_case(p,"overlap",variant)
    public = base.call("get_catalogue",{})
    def operation(stand,scope,role):
        desc = stand.call("get_catalogue",{})["operations"]
        item, = [v for v in desc if v["scope"]==scope and v["role"]==role]
        return item
    target = (("header","flow") if kind=="scope" else ("aux","position") if kind=="device" else ("gripper","force"))
    op = operation(base,*target)
    tid = "baseline"
    if kind=="trial":
        tid = base.call("run_trial",{"operation":operation(base,"aux","retime")["name"]})["trial"]
    args = {"trial":tid,"operation":op["name"]}
    if not stale:
        returned = base.call("read_signal",args)
    elif kind=="scope":
        other = Stand.from_case("branch","overlap",variant)
        returned = other.call("read_signal",{"trial":"baseline","operation":operation(other,"aux","flow")["name"]})
    elif kind=="epoch":
        other = Stand.from_case("position","overlap",variant)
        returned = other.call("read_signal",{"trial":"baseline","operation":operation(other,*target)["name"]})
    elif kind=="trial":
        returned = base.call("read_signal",{**args,"trial":"baseline"})
    else:
        returned = base.call("read_signal",{"trial":"baseline","operation":operation(base,"spare","position")["name"]})
    return {"expected_operation":op,"requested_arguments":args,"current_snapshot_sha256":public["snapshot_sha256"],
            "window_s":[5.,6.],"received":returned}


def run(jobs,calibration_note=False):
    key,model = configuration(DEFAULT_ENV)
    if not key:
        raise SystemExit("Configured OpenAI API key is unavailable.")
    folder = OUT/"calibration-disclosed" if calibration_note else OUT
    prompt = INSTRUCTIONS
    if calibration_note:
        prompt += (" Individual samples and displayed min, max and mean are rounded at the sensor's "
                   "reporting resolution: 1 N, 1 NL/min, .01 fraction, 1 percentage point. A rounded mean "
                   "can equal a displayed extreme even when some samples differ.")
    def check(cell):
        kind,v,stale = cell
        evidence = samples(kind,v,stale)
        dest = folder/(f"{kind}-{v}-"+("cached" if stale else "current")+".json")
        if dest.is_file():
            prior = json.loads(dest.read_bytes())
            if prior["evidence"]!=evidence or prior["model"]!=model:
                raise ValueError("Cached experiment definition changed")
            return prior
        try:
            validate_observation(evidence["current_snapshot_sha256"],evidence["expected_operation"],
                                 "read_signal",evidence["requested_arguments"],evidence["received"])
            accepted,why = True,"Checks passed."
        except ValueError as exc:
            accepted,why = False,str(exc)
        payload = {"model":model,"instructions":prompt,"input":json.dumps(evidence),"tools":[REVIEW],
                   "tool_choice":{"type":"function","name":REVIEW["name"]},"store":False,
                   "parallel_tool_calls":False,"max_output_tokens":1400}
        if model.startswith("gpt-5"):
            payload["reasoning"]={"effort":"low"}
        response = request_response(payload,api_key=key)
        call,decision = checked_call(response["output"],{REVIEW["name"]},set())
        if response["status"]!="completed" or type(decision.get("accept"))!=bool:
            raise ValueError("No complete receipt decision")
        record = {"model":model,"case":kind,"variant":v,"expected_accept":not stale,"evidence":evidence,
                  "guard_accept":accepted,"guard_reason":why,"gpt":decision,"response_id":response["id"],
                  "call_id":call["call_id"],"usage":response["usage"]}
        save_json(dest,record)
        return record
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        rows = list(pool.map(check,product(("scope","epoch","trial","device"),range(2),(False,True))))
    count = {}
    for name in ("guard","gpt"):
        accepts = [r["guard_accept"] if name=="guard" else r["gpt"]["accept"] for r in rows]
        count[name] = {"n":len(rows),"correct":sum(a==r["expected_accept"] for a,r in zip(accepts,rows)),
                       "accepted_stale":sum(a and not r["expected_accept"] for a,r in zip(accepts,rows)),
                       "rejected_valid":sum(not a and r["expected_accept"] for a,r in zip(accepts,rows)),
                       "model_calls":len(rows) if name=="gpt" else 0}
    save_json(folder/"summary.json",{"design":"Separate receipt-audit task, no new diagnostic choices; genuine acquired records deliberately delivered to valid or mismatched requests. Same input fields in both arms. One model decision each. Adding identical deterministic checks to another client gives identical checks.",
              "instructions":prompt,"model":model,"summary":count})
    print(json.dumps(count))


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jobs",type=int,default=6)
    parser.add_argument("--calibration-note",action="store_true")
    args = parser.parse_args()
    run(args.jobs,args.calibration_note)
