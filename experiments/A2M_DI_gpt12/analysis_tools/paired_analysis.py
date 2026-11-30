"""Audit the 12-configuration GPT experiment from saved decisions and public measurements."""
import argparse
import csv
import gzip
import json
import sys
from collections import Counter
from pathlib import Path
from statistics import fmean

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parent
POLICIES = ("L0", "L1")
TERMINAL = ("resume", "reject", "handoff")


def read(path):
    raw = path.read_bytes()
    return json.loads(gzip.decompress(raw) if path.suffix == ".gz" else raw)


def lines(path):
    return [json.loads(line) for line in path.read_bytes().splitlines()]


def write_csv(path, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def proportions(events):
    measured = [v for v in events if v is not None]
    n = len(measured)
    successes = sum(measured)
    return {"count": successes, "measured": n, "planned": len(events),
            "unknown": len(events) - n, "pct_measured": round(100 * successes / n, 2) if n else None}


def original_schedule(study):
    rows = [r for r in lines(study / "analysis/scale_control/jobs.jsonl") if r["fork"] is None]
    bases = {r["base"] for r in rows}
    keys = {(r["task"],r["policy"]) for r in rows}
    if len(bases) != 12 or len(rows) != 48 or len(keys) != 48:
        raise ValueError("The scale-control schedule is not a paired twelve-configuration sample.")
    if Counter((r["family"],r["policy"]) for r in rows) != Counter(
            {(f,p):8 for f in ("F1","F2","F3") for p in POLICIES}):
        raise ValueError("Unexpected mechanism balance.")
    if any(r["repeat"] != 0 or r["variant"] not in ("V2","V3") for r in rows):
        raise ValueError("Unexpected variant or replicate.")
    return rows


def records_by_key(paths, schedule):
    expected = {(r["task"],r["policy"]):r for r in schedule}
    traces = {}
    ids = set()
    for path in paths:
        obj = read(path)
        job = obj["job"]
        key = (job["task"], job["policy"])
        ref = expected.get(key)
        if not ref or any(ref[k] != job[k] for k in ("base","family","variant","split")):
            raise ValueError(f"Unexpected task metadata in {path.name}")
        if key in traces or job["run"] in ids:
            raise ValueError(f"Duplicate saved run or task/policy pair in {path.name}")
        traces[key] = obj
        ids.add(job["run"])
    return traces


def token_counts(record):
    usages = []
    for turn in record.get("attempts", []):
        if isinstance(turn.get("usage"), dict) and turn["usage"]:
            usages.append(turn["usage"])
        else:
            for attempt in turn.get("attempts", []):
                u = (attempt.get("provider") or {}).get("usage")
                if u:
                    usages.append(u)
    if not usages:
        return None, None, None
    prompts = sum(u["prompt_tokens"] for u in usages)
    outputs = sum(u["completion_tokens"] for u in usages)
    return prompts, outputs, len(usages)


def score(study, schedule, traces):
    sys.path.insert(0, str(study))
    from finite.native_contract import tool_packet
    from finite.native_score import check_raw, physical_truth, independently_supported

    specs = read(study / "finite/native_records/protocol.json")["family_envelopes"]
    scored = []
    for j in sorted(schedule, key=lambda x:(x["family"],x["split"],x["base"],x["variant"],x["policy"])):
        family, task = j["family"], j["task"]
        observation = read(study / "physics" / "observations" / j["split"] / (task+".json"))
        label = read(study / "physics" / "private" / "labels" / j["split"] / (task+".json"))
        truth = physical_truth(label, family)
        spec = specs[family]
        terminal_target = "resume" if truth else "reject"
        probe = spec["probe"]
        initial = tool_packet(observation, "read")
        probe_record = tool_packet(observation, probe)
        def view(q, r):
            return {"query":q, "unit":r["unit"], "feature":r["feature"]}
        initial_support = independently_supported(observation, [view("read", initial)], spec)
        full_support = independently_supported(observation, [view("read",initial),view(probe,probe_record)], spec)
        if initial_support != {"resume","reject"} or full_support != {terminal_target}:
            raise ValueError(f"Changed task lacks the expected initial ambiguity or test resolution: {task}")
        trace = traces.get((task,j["policy"]), {})
        status = trace.get("status", "missing_trace")
        completed = status == "completed"
        accounted = completed or status in ("no_decision","invalid_model_output")
        history = trace.get("history", [])
        dec = trace.get("decision") or {}
        action = dec.get("choice") if completed else None
        if completed and (action not in TERMINAL or not history):
            raise ValueError(f"Malformed terminal trace: {task}")
        visible = []
        citations = set(dec.get("evidence", []))
        cited_records = []
        tools = []
        ids = []
        probe_readings = []
        for i, (q, r) in enumerate(history):
            if i == 0 and q != "read":
                raise ValueError(f"First supplied measurement must be the adapter read: {task}")
            n_before = len(probe_readings)
            current = observation
            if n_before and q != "read":
                path = study/"physics"/"observations"/f"prefix{n_before}"/j["split"]/(task+".json")
                current = read(path)
            if r != tool_packet(current,q):
                raise ValueError(f"Measurement bytes differ from the corresponding public instrument: {task} {q}")
            if n_before == 0 or q == "read":
                check_raw(current, q, {"record_id":r["id"], **r})
            else:
                samples = r["observations"]
                relevant = [x for t,x in samples if q != probe or t > 1.75 + 2*n_before]
                derived = fmean(relevant) - r.get("reference_position_mm",0)
                if abs(derived-r["feature"]) > .00016:
                    raise ValueError("Prefix feature is unsupported by native samples.")
            if q == probe:
                probe_readings.append(r["feature"])
            obs = view(q,r)
            visible.append(obs)
            ids.append(r["id"])
            if r["id"] in citations:
                cited_records.append(obs)
            if i:
                tools.append(q)
        selected = probe in tools
        if trace.get("physical_probes") is not None and trace["physical_probes"] != tools.count(probe):
            raise ValueError(f"Probe-counter mismatch: {task}")
        # An incomplete transcript can prove a probe occurred; absence only proves a negative on completion.
        test_taken = selected if selected or accounted else None
        first = tools[0] if tools else action
        support = independently_supported(observation, visible, spec)
        correct = action == terminal_target if accounted else None
        supported = (action in TERMINAL[:2] and support == {action}) if accounted else None
        cited_support = independently_supported(observation,cited_records,spec)
        citations_ok = None
        if completed:
            citations_ok = bool(citations) and citations.issubset(ids) and (
                cited_support == {action} if action != "handoff" else len(cited_support) != 1)
        prompt, output, calls = token_counts(trace)
        seconds = None
        if isinstance(trace.get("finished"),(float,int)) and isinstance(trace.get("started"),(float,int)):
            seconds = round(trace["finished"] - trace["started"], 3)
        row = {k:j[k] for k in ("base","family","split","task","variant","policy")}
        row.update(run=trace.get("job",{}).get("run"), status=status, expected=terminal_target,
                   decisive_correct=correct, evidence_qualified=(correct and supported) if accounted else None,
                   action=action if completed else "no_decision" if accounted else None,
                   probe=probe, first_choice=first, independent_first=(first == probe) if first or accounted else None,
                   independent_received=test_taken, probe_count=tools.count(probe) if history else None,
                   agent_tools=" > ".join(tools), decisive_support=supported, compatible_actions="|".join(sorted(support)) if history else None,
                   citation_support=citations_ok, cited="|".join(sorted(citations)), visible_ids="|".join(ids),
                   initial_feature=initial["feature"], initial_unit=initial["unit"],
                   disclosed_test_feature=probe_readings[-1] if selected else None, test_unit=probe_record["unit"] if selected else None,
                   handoff=(action=="handoff") if accounted else None, no_decision=(not completed) if accounted else None,
                   wrong_resume=(action=="resume") if accounted and not truth else None,
                   false_reject=(action=="reject") if accounted and truth else None,
                   prompt_tokens=prompt, completion_tokens=output, provider_responses=calls, elapsed_seconds=seconds)
        scored.append(row)
    return scored


METRICS=("independent_first","independent_received","decisive_correct","evidence_qualified","handoff","no_decision","wrong_resume","false_reject")


def aggregate(rows):
    out = {}
    for metric in METRICS:
        subset = rows
        if metric in ("wrong_resume","false_reject"):
            expected = "reject" if metric=="wrong_resume" else "resume"
            subset=[r for r in rows if r["expected"]==expected]
        out[metric]=proportions([r[metric] for r in subset])
    for key in ("prompt_tokens","completion_tokens","provider_responses","elapsed_seconds"):
        known = [r[key] for r in rows if r[key] is not None]
        out[key]={"sum_observed":round(sum(known),3) if known else None,"known_runs":len(known),"planned":len(rows)}
    return out


def summarize(rows, dest):
    overall={p:aggregate([r for r in rows if r["policy"]==p]) for p in POLICIES}
    completed={p:aggregate([r for r in rows if r["policy"]==p and r["status"]=="completed"]) for p in POLICIES}
    families={f:{p:aggregate([r for r in rows if r["family"]==f and r["policy"]==p]) for p in POLICIES}
              for f in ("F1","F2","F3")}
    bytask={(r["task"],r["policy"]):r for r in rows}
    pairs=[]
    for a in rows:
        if a["policy"]!="L0":
            continue
        b=bytask[a["task"],"L1"]
        item={k:a[k] for k in ("base","family","split","task","variant","expected")}
        for key in ("run","action","agent_tools","independent_received","independent_first","decisive_correct","evidence_qualified",
                    "citation_support","prompt_tokens","completion_tokens","elapsed_seconds"):
            item["L0_"+key]=a[key]
            item["L1_"+key]=b[key]
        pairs.append(item)
    discordance={}
    for metric in ("independent_first","independent_received","decisive_correct","evidence_qualified","citation_support"):
        pairs_known=[(r["L0_"+metric],r["L1_"+metric]) for r in pairs
                     if r["L0_"+metric] is not None and r["L1_"+metric] is not None]
        counts=Counter(pairs_known)
        n=len(pairs_known)
        discordance[metric]={"L0_only":counts[True,False],"L1_only":counts[False,True],
                             "both":counts[True,True],"neither":counts[False,False],
                             "known_pairs":n,"unknown_pairs":len(pairs)-n,
                             "L1_minus_L0_pp":round(100*(counts[False,True]-counts[True,False])/n,4) if n else None}
    known_actions=[(r["L0_action"],r["L1_action"]) for r in pairs if r["L0_action"] and r["L1_action"]]
    outcomes=(*TERMINAL,"no_decision")
    transitions={a:{b:known_actions.count((a,b)) for b in outcomes} for a in outcomes}
    report={"design":{"configurations":len({r["base"] for r in rows}), "paired_tasks":len(pairs), "planned_sessions":len(rows)},
            "status":dict(Counter(r["status"] for r in rows)),"by_policy":overall,
            "by_policy_completed_only":completed,"by_mechanism":families,
            "paired_discordance":discordance,"paired_action_transitions":transitions,
            "action_changed_examples":[r for r in pairs if r["L0_action"] and r["L1_action"] and r["L0_action"]!=r["L1_action"]]}
    dest.mkdir(parents=True,exist_ok=True)
    write_csv(dest/"episodes.csv",rows)
    write_csv(dest/"paired_tasks.csv",pairs)
    (dest/"comparison.json").write_text(json.dumps(report,indent=2,ensure_ascii=False)+"\n",encoding="utf8")
    return report


def main():
    args=argparse.ArgumentParser(description=__doc__)
    args.add_argument("--study",type=Path,default=PROJECT.parent/"A2M_DI")
    args.add_argument("--traces",type=Path,default=PROJECT/"traces")
    args.add_argument("--out",type=Path,default=PROJECT/"analysis")
    args.add_argument("--require-complete",action="store_true")
    opts=args.parse_args()
    study=opts.study.resolve()
    schedule=original_schedule(study)
    if not opts.traces.is_dir():
        args.error("The trace directory does not exist.")
    files=sorted([f for f in opts.traces.iterdir() if f.is_file() and (f.name.endswith(".json") or f.name.endswith(".json.gz"))])
    traces=records_by_key(files,schedule)
    rows=score(study,schedule,traces)
    if opts.require_complete and any(r["no_decision"] is None for r in rows):
        raise SystemExit("Some planned sessions have no observed outcome or recorded model failure.")
    report=summarize(rows,opts.out)
    print(json.dumps({k:report[k] for k in ("design","status","paired_discordance")},indent=2))


if __name__=="__main__":
    main()
