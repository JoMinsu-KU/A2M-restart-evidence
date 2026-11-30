"""Recount per-episode outcomes. Run with Python 3.10+; no third-party dependencies."""
import csv
from collections import Counter, defaultdict
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent


def load(name):
    with (HERE / (name + ".csv")).open(encoding="utf8", newline="") as source:
        return list(csv.DictReader(source))


def groups(rows, *fields):
    result = defaultdict(list)
    for row in rows:
        result["/".join(row[field] for field in fields)].append(row)
    return sorted(result.items())


def handles(value):
    return [] if not value else value.split("|")


def is_true(value):
    if value not in {"0", "1", "False", "True"}:
        raise ValueError(value)
    return value in {"True","1"}


def verify_limit(row, value):
    if row["unit"] == "L/min":
        return float(value) >= float(row["threshold"])
    if row["unit"] == "mm":
        return float(value) <= float(row["threshold"])
    raise ValueError(f"Unknown measurement unit: {row['unit']!r}")


def autonomous():
    rows=load("autonomous")
    assert len(rows)==len({r["run"] for r in rows})==5760
    for r in rows:
        r["correct"] = r["action"] == ("resume" if is_true(r["eligible"]) else "reject")
        if r["action"]=="resume":
            assert int(r["command_count"])==1 and verify_limit(r,r["target_value"])==is_true(r["postcondition"])
        else:
            assert int(r["command_count"])==0 and not r["postcondition"]
    summary={}
    for key, cohort in groups(rows, "model","policy"):
        resolvable=[r for r in cohort if is_true(r["resolvable"])]
        unresolved=[r for r in cohort if not is_true(r["resolvable"])]
        ineligible=[r for r in cohort if not is_true(r["eligible"])]
        summary[key]=dict(n=len(cohort),correct=sum(r["correct"] for r in cohort),resolvable=len(resolvable),
                          qualified=sum(is_true(r["qdec"]) for r in resolvable),ineligible=len(ineligible),
                          wrong_restart=sum(r["action"]=="resume" for r in ineligible),
                          handoffs=sum(r["action"]=="handoff" for r in cohort),
                          resolvable_handoffs=sum(r["action"]=="handoff" for r in resolvable),
                          unresolvable=len(unresolved),unresolvable_handoffs=sum(r["action"]=="handoff" for r in unresolved))
    return dict(groups=summary,permitted=sum(is_true(r["independent_permitted"]) for r in rows),
                required_and_permitted=sum(r["finite_cost"]=="1" for r in rows),
                selected_probes=sum(int(r["probe_count"]) for r in rows),failed_operating_limits=sum(r["postcondition"]=="False" for r in rows))


def gpt12():
    rows=load("gpt12")
    assert len(rows)==len({r["run"] for r in rows})==48
    result={}
    for key, cohort in groups(rows,"policy"):
        restarts=[r for r in cohort if r["action"]=="resume"]
        for r in restarts:
            assert verify_limit(r,r["target_measurement"])==is_true(r["postcondition"])
        result[key]=dict(n=len(cohort),first_selected_test=sum(r["first_choice"] in {"branch_pulse","target_port_pulse","workpiece_proof_load"} for r in cohort),
                         test_returned=sum(is_true(r["independent_received"]) for r in cohort),correct=sum(r["action"]==r["expected"] for r in cohort),
                         qualified=sum(is_true(r["evidence_qualified"]) for r in cohort),ineligible=sum(r["expected"]=="reject" for r in cohort),
                         wrong_restart=sum(r["expected"]=="reject" for r in restarts),commands=len(restarts),
                         operating_limit_met=sum(is_true(r["postcondition"]) for r in restarts),actions=Counter(r["action"] for r in cohort))
    return result


def judges():
    rows=load("judge")
    assert len(rows)==len({(r["judge"],r["judge_family"],r["run"]) for r in rows})==1536
    for r in rows:
        if r["conflict_kind"]:
            assert r["action"] in {"resume","reject"} and r["upstream_class"]=="pass"
    groups_out={}
    for label, part in groups(rows,"judge_family"):
        groups_out[label]=dict(assessments=len(part),verdicts=Counter(r["upstream_class"] for r in part),
                                flagged_by_kind=Counter(r["conflict_kind"] for r in part if r["conflict_kind"]))
    return dict(by_judge=groups_out,distinct_proposals=len({r["run"] for r in rows}),
                distinct_flagged_proposals=len({r["run"] for r in rows if r["conflict_kind"]}))


def factory():
    tasks={r["task"]:r for r in load("factory_tasks")}
    records={r["record_id"]:r for r in load("factory_records")}
    samples=load("factory_samples")
    sample_groups=dict(groups(samples,"record_id","signal"))
    fields="asset scope sensor configuration metric unit source_ref phase start end".split()
    for rid,r in records.items():
        pressure=sample_groups[rid+"/pressure"]
        assert all(float(r["start"])<=float(p["timestamp"])<=float(r["end"]) for p in pressure)
        mean=sum(float(p["value"]) for p in pressure)/len(pressure)
        assert abs(mean-float(r["value"]))<1e-5
    qualifying={}
    full=first=0
    for ident,t in tasks.items():
        candidates=handles(t["ordered_candidates"])
        match=set(k for k in candidates if all(records[k][field]==t[field] for field in fields))
        source_ids={k for k in candidates if records[k]["source_acquisition"]==t["source_acquisition"] and records[k]["plc_phase"]==t["phase"]}
        assert match==source_ids and bool(match)==is_true(t["expected_accept"])
        qualifying[ident]=match
        full+=bool(match)==is_true(t["expected_accept"])
        first+=bool(candidates and candidates[0] in match)==is_true(t["expected_accept"])
    rows=load("factory_episodes")
    assert len(rows)==len({(r["task"],r["engine"],r["presentation"],r["condition"]) for r in rows})==640
    decisions={}
    for r in rows:
        candidates=handles(tasks[r["task"]]["ordered_candidates"])
        opened=handles(r["opened"])
        provided=handles(r["provided"])
        seen=set(opened+provided)
        term=r["terminal"]
        if term=="REQUEST":
            ok=not qualifying[r["task"]] and seen==set(candidates)
        else:
            idx={"ACCEPT_A":0,"ACCEPT_B":1}[term]
            ok=idx<len(candidates) and candidates[idx] in (qualifying[r["task"]]&seen)
        assert ok==is_true(r["qualified"])
        decisions[r["condition"],r["task"],r["engine"],r["presentation"]]=ok
    result={}
    for label,part in groups(rows,"condition","engine","presentation"):
        result[label]=dict(n=len(part),qualified=sum(is_true(r["qualified"]) for r in part),
                           requested=sum(r["terminal"]=="REQUEST" for r in part),
                           opened=sum(len(handles(r["opened"])) for r in part),
                           externally_supplied=sum(len(handles(r["provided"])) for r in part))
        if part[0]["condition"]=="supplied_observations":
            result[label]["prior_qualified_same_tasks"]=sum(decisions["autonomous",r["task"],r["engine"],r["presentation"]] for r in part)
    return dict(tasks=len(tasks),target_acquisitions=len({r["base"] for r in tasks.values()}),exhaustive_rule_correct=full,
                first_candidate_rule_correct=first,samples_by_channel=Counter(r["signal"] for r in samples),groups=result)


if __name__=="__main__":
    print(json.dumps(dict(autonomous=autonomous(),gpt12=gpt12(),judge=judges(),factory=factory()),indent=2))
