"""Paired, blinded test of access to condition labels on archived AssetOpsBench hydraulic cycles."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import random
import sys
from types import SimpleNamespace
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from control.gpt_inspection import run_tool_planner
from control.meter_inspection import _function
from tools.compare_meters import DEFAULT_ENV, configuration, save_json


PANELS = ("pressure", "flow", "temperature", "drive")
COMPONENTS = ("cooler", "valve", "pump", "accumulator")
ARMS = ("labels_hidden", "labels_visible", "labels_visible_fixed")
FIXED_PANELS = ("pressure", "flow", "temperature")
REPEATS = 2
INSTRUCTIONS = """Diagnose the condition of a hydraulic test rig from cycle-mean measurements.
The primary working circuit and the secondary cooling-filtration circuit share an oil tank.
PS1-PS6 measure pressure (bar), FS1-FS2 measure volume flow (L/min), TS1-TS4 measure
temperature (degrees C), P1 measures motor input power (W), and VS1 vibration (mm/s).
There may be zero, one or multiple degraded components. A component-level decision is required
for each of cooler, switching valve, pump internal leakage and accumulator. You can inspect up
to three distinct sensor panels under a fixed acquisition budget, then submit one component
set. Choose subsequent panels from the evidence so far. Each panel returns this cycle,
a known healthy calibration and the same set of archived experimental conditions. Archive
labels are included only where available. Match patterns across sensors, accounting for
other component states affecting readings. Cycle means summarize transients. Name the
panels supporting your answer and briefly identify an ambiguity, if there is one.
Do not recommend plant operations. Select the best-supported set even if uncertain."""


READ = _function("inspect_panel", "Inspect one selected group of cycle-mean sensor values and its calibration data.",
                 {"panel": {"type": "string", "enum": list(PANELS)}})
FINISH = _function("submit_diagnosis", "Identify all degraded components. Empty array means no detected degradation.",
                   {"components": {"type": "array", "items": {"type": "string", "enum": list(COMPONENTS)}},
                    "supporting_panels": {"type": "array", "items": {"type": "string", "enum": list(PANELS)}},
                    "reason": {"type": "string"}})


class Panels:
    def __init__(self, candidate, healthy, references, show_labels):
        self.candidate = candidate
        self.healthy = healthy
        self.references = references
        self.show_labels = show_labels
        self.catalog = [READ]
        self.budget = 4
        self.trace = []
        self.seen = set()

    def call(self, name, args):
        if name != READ["name"] or args.get("panel") not in PANELS:
            raise ValueError("Unknown panel")
        panel = args["panel"]
        if panel in self.seen:
            result = {"error": "panel_already_observed"}
        else:
            self.seen.add(panel)
            result = {"panel": panel, "query": self.candidate[panel], "healthy": self.healthy[panel],
                      "archives": [{"example": f"R{i+1:02d}", "measurements": r["measurements"][panel],
                                    "degraded": r["components"] if self.show_labels else None}
                                   for i, r in enumerate(self.references)]}
        self.trace.append({"tool": name, "arguments": args, "result": result})
        return result

    def submit(self, args):
        components = args["components"]
        panels = args["supporting_panels"]
        if (set(components) - set(COMPONENTS) or len(components) != len(set(components))
                or not isinstance(args["reason"], str)):
            raise ValueError("Invalid report")
        return {"predicted": sorted(components), "supporting_panels": panels, "rationale": args["reason"],
                "citations_observed": bool(panels) and not (set(panels) - self.seen)}


def metrics(predicted, gold):
    p, g = set(predicted), set(gold)
    return {"exact": p == g, "tp": len(p & g), "fp": len(p - g), "fn": len(g - p)}


def evaluate(args):
    data = json.loads(args.input.read_bytes())
    public = data["public"]
    healthy = public["normal_calibration"]["measurements"]
    references = list(public["references"])
    random.Random(163).shuffle(references)
    key, model = configuration(args.env_file)
    if not key:
        raise SystemExit("Set OPENAI_API_KEY in the existing local configuration")
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")+"-"+uuid4().hex[:6]
    dest = args.input.parent/"runs"/run_id
    dest.mkdir(parents=True)
    plan = {"input_sha256": sha256(args.input.read_bytes()).hexdigest(),
            "runner_sha256": sha256(Path(__file__).read_bytes()).hexdigest(), "run_id": run_id,
            "model": model, "repetitions": REPEATS, "budget_including_answer": 4,
            "primary_endpoint": "exact degraded component set per unseen condition profile",
            "paired_conditions": list(ARMS), "instructions": INSTRUCTIONS, "fixed_panels": list(FIXED_PANELS),
            "isolation": "Only inspect_panel outputs go to the model. No cycle metadata or test labels.",
            "panels": list(PANELS)}
    save_json(dest/"manifest.json", plan)
    print("RUN", dest, flush=True)
    # Arm order is counterbalanced across repeats; execution order cannot reveal a sibling's outcome.
    jobs = [(candidate, arm, repeat) for repeat in range(1, REPEATS+1)
            for candidate in public["candidates"] for arm in (ARMS if repeat == 1 else ARMS[::-1])]
    random.Random(881).shuffle(jobs)
    def run(job):
        candidate, arm, repeat = job
        session = Panels(candidate["measurements"], healthy, references, arm != "labels_hidden")
        task = "Inspect the current rig episode and diagnose all degraded components."
        planning = session
        if arm == "labels_visible_fixed":
            readings = [session.call(READ["name"], {"panel": p}) for p in FIXED_PANELS]
            task += (" A fixed acquisition policy has already acquired all three panels below. "
                     "Use these observations to submit your report.\n"+json.dumps(readings))
            planning = SimpleNamespace(trace=[], budget=1, catalog=[])
        evidence = run_tool_planner(planning, api_key=key, model=model, instructions=INSTRUCTIONS,
              task=task,
              finish_tool=FINISH, submit=session.submit, max_output_tokens=2400,
              reasoning_effort="low" if model.startswith("gpt-5") else None)
        for field in ("raw_action","final_action","evidence_ids","guard_reason"):
            evidence.pop(field, None)
        if arm == "labels_visible_fixed":
            evidence.update(trace=session.trace, call_count=len(session.trace))
        evidence["sensor_panel_budget"] = 3
        evidence.update(case=candidate["id"], arm=arm, repeat=repeat)
        if evidence["status"] == "completed":
            gold = data["private"]["gold_by_id"][candidate["id"]]
            evidence["score"] = metrics(evidence["predicted"], gold)
        save_json(dest/f"{candidate['id']}-{arm}-{repeat}.json", evidence)
        return evidence
    results = []
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        for f in as_completed([pool.submit(run, j) for j in jobs]):
            r = f.result()
            print(r["case"], r["arm"], r["repeat"], r["status"], flush=True)
            results.append(r)
    summary = {"run_id":run_id, "source":plan, "cases":len(public["candidates"]), "arms":{}}
    for arm in ARMS:
        subset = [r for r in results if r["arm"] == arm]
        by_repeat = []
        for repeat in range(1, REPEATS+1):
            rows = [r for r in subset if r["repeat"] == repeat and "score" in r]
            totals = {key:sum(s["score"][key] for s in rows) for key in ("exact","tp","fp","fn")}
            denominator = 2*totals["tp"]+totals["fp"]+totals["fn"]
            multi = [r for r in rows if len(data["private"]["gold_by_id"][r["case"]]) > 1]
            by_repeat.append({"repeat":repeat, "n_completed":len(rows), **totals,
                "micro_f1":2*totals["tp"]/denominator if denominator else None,
                "compound_exact":sum(r["score"]["exact"] for r in multi), "compound_cases":len(multi),
                "tool_calls":sum(r["call_count"] for r in rows)})
        summary["arms"][arm] = by_repeat
    summary["conventional_baselines"] = data["baselines"]
    summary["paired"] = {}
    for other in ("labels_hidden", "labels_visible_fixed"):
        counts = {"visible_adaptive_only_correct":0, "other_only_correct":0, "both_correct":0,
                  "both_incorrect":0, "missing":0}
        for candidate in public["candidates"]:
            for repeat in range(1, REPEATS+1):
                pair = {r["arm"]: r.get("score",{}).get("exact") for r in results
                        if r["case"] == candidate["id"] and r["repeat"] == repeat}
                a, b = pair["labels_visible"], pair[other]
                if a is None or b is None:
                    counts["missing"] += 1
                else:
                    key_name = {(True,True):"both_correct",(False,False):"both_incorrect",
                                (True,False):"visible_adaptive_only_correct",(False,True):"other_only_correct"}
                    counts[key_name[a,b]] += 1
        summary["paired"][other] = counts
    summary["complete"] = all(r["status"] == "completed" for r in results)
    save_json(dest/"summary.json", summary)
    print(json.dumps(summary["arms"], ensure_ascii=True), flush=True)
    return 0 if summary["complete"] else 2


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=ROOT/"evidence/hydraulic-pilot/input.json")
    parser.add_argument("--env-file", type=Path, default=DEFAULT_ENV)
    parser.add_argument("--jobs", type=int, choices=range(1, 7), default=4)
    raise SystemExit(evaluate(parser.parse_args()))
