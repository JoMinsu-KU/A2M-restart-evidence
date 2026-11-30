"""Frozen comparison of labelled example lookup with and without additive residual support."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import random
import sys
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from control.gpt_inspection import run_tool_planner
from control.hydraulic_residual import numerical_policy, rank_candidates
from tools.compare_hydraulic_diagnosis import FINISH, INSTRUCTIONS, READ, Panels, metrics
from tools.compare_meters import DEFAULT_ENV, configuration, save_json


ARMS = ("archive", "archive_plus_residual")
REPEATS = 2
PROMPT = INSTRUCTIONS + """
Both conditions have the same labelled archives. Pressure has already been acquired and counts as
one of your three panels. You may acquire up to two further panels, then submit. Where included,
the residual aid ranks hypothetical component sets by fit to the panels you already saw and may
recommend another panel using labelled calibration examples. Smaller residuals mean a closer fit.
This aid assumes additivity. Use the measurements and your own judgment. Report all supported
degraded components and the panels used. The number of degraded components is unknown."""
TASK = "Review the current rig condition. First acquired panel:\n"


class FollowupPanels(Panels):
    def __init__(self, candidate, healthy, references, augmented):
        super().__init__(candidate, healthy, references, show_labels=True)
        self.augmented = augmented
        self.acquired = {}

    def call(self, name, args):
        result = super().call(name, args)
        if "error" not in result:
            panel = args["panel"]
            self.acquired[panel] = result["query"]
            if self.augmented:
                # Pass only the acquired query panels, never held-back candidate values.
                rank = rank_candidates(self.healthy, self.references, list(self.acquired), dict(self.acquired))
                result["residual_aid"] = rank
        return result


class RemainingBudget:
    """The initial measured pressure panel is already in the common task message."""
    budget = 3
    catalog = [READ]
    def __init__(self, panels):
        self.panels = panels
        self.trace = []

    def call(self, name, args):
        result = self.panels.call(name, args)
        self.trace.append(self.panels.trace[-1])
        return result


def summarize(rows, gold):
    out = {}
    for arm in ARMS:
        groups = []
        for repeat in range(1, REPEATS+1):
            subset = [r for r in rows if r["arm"] == arm and r["repeat"] == repeat]
            completed = [r for r in subset if r["status"] == "completed"]
            totals = {key: sum(int(r["score"][key]) for r in completed) for key in ("exact","tp","fp","fn")}
            den = 2*totals["tp"] + totals["fp"] + totals["fn"]
            strata = {}
            for count in sorted({len(gold[r["case"]]) for r in subset}):
                eligible = [r for r in completed if len(gold[r["case"]]) == count]
                strata[str(count)] = {"completed":len(eligible), "exact":sum(r["score"]["exact"] for r in eligible)}
            groups.append({"repeat":repeat, "eligible":len(subset),"completed":len(completed), **totals,
                           "micro_f1":2*totals["tp"]/den if den else None, "by_fault_count":strata,
                           "acquired_panels":sum(len({t["arguments"]["panel"] for t in r["trace"]}) for r in completed),
                           "observed_citations":sum(r["citations_observed"] for r in completed)})
        out[arm] = groups
    return out


def evaluate(args):
    raw = args.input.read_bytes()
    data = json.loads(raw)
    public, gold = data["public"], data["private"]["gold_by_id"]
    candidates, refs = public["candidates"], list(public["references"])
    if (len(candidates) != 10 or data["protocol"]["first_pilot_group_overlap"] != 0
            or data["protocol"]["reference_profile_overlap"] != 0):
        raise ValueError("Expected ten held-out conditions with disjoint severity groups")
    random.Random(163).shuffle(refs)
    healthy = public["normal_calibration"]["measurements"]
    key, model = configuration(args.env_file)
    if not key:
        raise SystemExit("Missing local API configuration")
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:6]
    dest = args.input.parent/"runs"/run_id
    dest.mkdir(parents=True)
    subjects = [(c, arm, rep) for rep in (1,2) for c in candidates for arm in (ARMS if rep == 1 else ARMS[::-1])]
    random.Random(777).shuffle(subjects)
    sources = [Path(__file__), ROOT/"control/hydraulic_residual.py", ROOT/"control/gpt_inspection.py",
               ROOT/"tools/compare_hydraulic_diagnosis.py"]
    plan = {"run_id":run_id, "input_sha256":sha256(raw).hexdigest(), "sources":{p.name:sha256(p.read_bytes()).hexdigest() for p in sources},
            "frozen_public_hash":data["protocol"]["frozen_public_hash"], "cases":len(candidates),
            "model":model, "first_panel":"pressure", "maximum_additional_panels":2, "repeats":REPEATS,
            "main_endpoint":"exact degraded component set per held-out severity profile",
            "arms":ARMS, "instructions":PROMPT,"task_prefix":TASK,"reasoning_effort":"low" if model.startswith("gpt-5") else None,
            "ordered_jobs":[[c["id"],a,r] for c,a,r in subjects], "reference_order":[r["id"] for r in refs],
            "comparison":"Only the augmented tool responses additionally contain numerical candidate residuals and an optional next panel."}
    save_json(dest/"manifest.json",plan)
    print("RUN",run_id,flush=True)

    def run(job):
        case, arm, repeat = job
        session = FollowupPanels(case["measurements"], healthy, refs, arm == ARMS[1])
        first = session.call(READ["name"], {"panel":"pressure"})
        task = TASK + json.dumps(first, ensure_ascii=False)
        remaining = RemainingBudget(session)
        result = run_tool_planner(remaining, api_key=key, model=model, instructions=PROMPT, task=task,
                                  finish_tool=FINISH, submit=session.submit, max_output_tokens=2600,
                                  reasoning_effort=plan["reasoning_effort"])
        for field in ("raw_action","final_action","evidence_ids","guard_reason"):
            result.pop(field,None)
        result.update(case=case["id"],arm=arm,repeat=repeat,trace=session.trace,
                      call_count=len(session.trace),initial_task=task, sensor_budget=3)
        if result["status"] == "completed":
            result["score"] = metrics(result["predicted"],gold[case["id"]])
        save_json(dest/f"{case['id']}-{arm}-{repeat}.json",result)
        return result
    rows = []
    with ThreadPoolExecutor(max_workers=args.jobs) as executor:
        futures = [executor.submit(run,job) for job in subjects]
        for future in as_completed(futures):
            row = future.result()
            rows.append(row)
            print(row["case"],row["arm"],row["repeat"],row["status"],flush=True)
    by_id = {c["id"]:{"gold":gold[c["id"]],"trials":[]} for c in candidates}
    for r in sorted(rows,key=lambda r:(r["case"],r["repeat"],r["arm"])):
        by_id[r["case"]]["trials"].append({k:r.get(k) for k in
            ("arm","repeat","status","predicted","score","supporting_panels","call_count","citations_observed")})
    conventional = {}
    for mode in ("adaptive","fixed"):
        predictions = {}
        for c in candidates:
            evidence = numerical_policy(healthy,refs,c["measurements"],adaptive=(mode=="adaptive"))
            pred = evidence["predicted"]
            predictions[c["id"]] = {**evidence, "score":metrics(pred,gold[c["id"]])}
        conventional[mode] = {"per_case":predictions, "exact":sum(p["score"]["exact"] for p in predictions.values()),
            "by_fault_count":{str(n):{"eligible":sum(len(g)==n for g in gold.values()),
                "exact":sum(p["score"]["exact"] for cid,p in predictions.items() if len(gold[cid])==n)}
                for n in sorted({len(g) for g in gold.values()})}}
    discordance = {"additional_only":0,"archive_only":0,"both":0,"neither":0,"incomplete":0}
    for i in (1,2):
        for cid in by_id:
            pair = {r["arm"]:r.get("score",{}).get("exact") for r in rows if r["repeat"]==i and r["case"]==cid}
            a, b = pair["archive"],pair["archive_plus_residual"]
            keyname = ("incomplete" if a is None or b is None else
                       {(True,True):"both",(True,False):"archive_only",(False,True):"additional_only",(False,False):"neither"}[a,b])
            discordance[keyname] += 1
    summary = {"run_id":run_id,"cases":len(candidates),"primary_groups":"10 severity profiles, two repeat generations each",
               "arms":summarize(rows,gold),"pair_discordance":discordance,"by_case":by_id,"numerical_policy":conventional,
               "complete":all(r["status"]=="completed" for r in rows),
               "frozen_code_intact":all(sha256(p.read_bytes()).hexdigest()==plan["sources"][p.name] for p in sources),
               "model_snapshots":sorted({s["model"] for r in rows for s in r["model_steps"] if s.get("model")}),
               "api_responses":sum(r["api_calls"] for r in rows)}
    save_json(dest/"summary.json",summary)
    print(json.dumps(summary["arms"]),flush=True)
    return 0 if summary["complete"] and summary["frozen_code_intact"] else 2


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input",type=Path,default=ROOT/"evidence/hydraulic-followup/input.json")
    parser.add_argument("--env-file",type=Path,default=DEFAULT_ENV)
    parser.add_argument("--jobs",type=int,choices=range(1,7),default=5)
    raise SystemExit(evaluate(parser.parse_args()))
