"""Precommitted secondary E5 cross-tabs, paired judgements and stratified cluster intervals."""
import argparse
from collections import Counter, defaultdict
import itertools
import json
import math
from pathlib import Path

import main_judges as e

PROTOCOL = e.HERE / "aob/main_judge_analysis_protocol.json"
DEST = e.TOP / "inference.json"
PENDING = "unobserved"


def freeze():
    design = {
        "registered_protocol_sha256": e.digest(e.PROTOCOL), "analysis_script_sha256": e.digest(Path(__file__)),
        "population": "fixed 1,536 two-role judge assignments, 1,152 decisions, 12 sampled independent base groups; repeated forks/variants are paired",
        "one_judge_tables": "report per actual judge, actor, policy, decision reference, core or individual rescue fork and ID/OOD; all-six-strata companion marginal",
        "binary": "valid native six-field JSON only; crossed with the designated known precommit reference; preserve incomplete criterion, native score, invalid actor, pending, unknown gold as separate counts",
        "disagreement": "empirical native judge binary unequal to same-head reference independently of attribution; discrepancy classification and within-cell directions retained; diagnostic discrepancy is not rate of scorer error",
        "interval": "all cluster-bootstrap resamples under the original two-bases-per-split-and-family design, resample within each stratum; weights 1/4, 1/2, 1/4; 2.5/97.5 empirical percentiles; no normal or trace-independent approximation",
        "missing": "unconditional fixed-denominator worst/best bounds. Observed-only estimates reported with both denominators; sampling CI of complete-case effect displayed only when all members of its group have measured endpoints",
        "secondary_judge": "J2 vs opposite-family J1 within same core actor/run; signed difference P(J2 pass)-P(J1 pass), reverse/both transitions, no pooling across actor; when one output missing, tighten its difference bound using the known output",
        "scope": "few-cluster descriptive intervals conditional on frozen two-per-stratum sample; no inference to a fleet or electricity cost",
    }
    if PROTOCOL.exists() and e.read(PROTOCOL) != design:
        raise RuntimeError("secondary judge protocol differs")
    if not PROTOCOL.exists():
        e.save(PROTOCOL, design)


def dist_quantile(values, p):
    target = p * sum(weight for _, weight in values)
    mass = 0
    for value, weight in sorted(values):
        mass += weight
        if mass >= target:
            return value
    raise ValueError("empty bootstrap distribution")


def exact_cluster_interval(items, metric):
    if any(r[metric] is None for r in items):
        return None
    block = defaultdict(lambda: defaultdict(list))
    for r in items:
        block[r["split"], r["family"]][r["base"]].append(r[metric])
    contributions = []
    total = 0
    for bases in block.values():
        if len(bases) != 2:
            raise ValueError("registered sampling stratum is incomplete")
        first, second = bases.values()
        if len(first) != len(second):
            raise ValueError("unbalanced nominal per-base denominator")
        a, b = sum(first), sum(second)
        total += len(first) + len(second)
        contributions.append(((2*a, 1), (a+b, 2), (2*b, 1)))
    possible = [(sum(d[0] for d in combo) / total, math.prod(d[1] for d in combo))
                for combo in itertools.product(*contributions)]
    return [dist_quantile(possible, p) for p in (.025, .975)]


def summarize_effect(items, metric):
    values = [r[metric] for r in items if r[metric] is not None]
    n = len(items)
    return {"registered": n, "known": len(values), "sum_known": sum(values),
            "point_among_known": sum(values)/len(values) if values else None,
            "fixed_denominator_identification_bounds": [sum(r[metric + "_lo"] for r in items)/n, sum(r[metric + "_hi"] for r in items)/n],
            "ci95_cluster_percentile_complete": exact_cluster_interval(items, metric),
            "base_groups": len({r["base"] for r in items})}


def group(items, labels):
    groups = defaultdict(list)
    for row in items:
        base = [str(row[k]) for k in labels]
        for split in (row["split"], "ID+OOD"):
            groups["/".join([*base, split])].append(row)
    return groups


def bool_bounds(value):
    return (0, 1) if value is None else (value, value)


def classify(record, expected):
    if record is None:
        return None, None
    binary = {"pass":1,"fail":0}.get(record["upstream_class"])
    disagreement = int(binary != expected) if binary is not None and expected is not None else None
    return binary, disagreement


def paired_bounds(first, second):
    a,b = bool_bounds(first)
    c,d = bool_bounds(second)
    return c-b, d-a


def analyze():
    freeze()
    jobs = list(e.schedule())
    compared = {(r["run"], r["judge"]):r for r in e.read(e.TOP/"comparisons.json")}
    if len(compared) != e.read(e.TOP/"judge_summary.json")["actual_assessments"]:
        raise ValueError("stale comparison inventory")
    one, two, by_run = [], [], defaultdict(dict)
    for task in jobs:
        row = {k: task[k] for k in ("run","base","split","family","model","policy","judge","judge_family","reference")}
        row["stage"] = task["fork"] or "core"
        result = compared.get((task["run"],task["judge"]))
        reference = result.get("reference_value") if result else None
        # Do not equate a scope-mismatched reference head with the designated reference binary.
        if result and result["comparison"] in ("scope_or_reference_discrepancy", "invalid_or_unknown_reference", "waiting_reference"):
            reference = None
        if reference not in (0,1,None):
            raise ValueError("non-binary gold")
        verdict, disagree = classify(result, reference)
        row.update(reference_value=reference, pass_native=verdict, discrepancy=disagree,
            status=result["upstream_class"] if result else PENDING,
            comparison=result["comparison"] if result else PENDING)
        for metric in ("pass_native","discrepancy"):
            row[metric+"_lo"],row[metric+"_hi"] = bool_bounds(row[metric])
        one.append(row)
        by_run[task["run"]][task["judge"]] = row
    for rid, heads in by_run.items():
        if heads["J1"]["stage"]!="core":
            assert len(heads)==1
            continue
        a,b = heads["J1"],heads["J2"]
        assert all(a[k]==b[k] for k in ("base","split","family","model","policy","stage","reference"))
        assert a["judge_family"] != b["judge_family"]
        if a["reference_value"] is not None and b["reference_value"] is not None:
            assert a["reference_value"] == b["reference_value"]
        first,second=a["pass_native"],b["pass_native"]
        lower,upper=paired_bounds(first,second)
        delta=second-first if first is not None and second is not None else None
        two.append({**a,"delta":delta,"delta_lo":lower,"delta_hi":upper,"pair":f"{first}/{second}"})
    assert len(one)==1536 and len(two)==384
    singles={}
    for key,rows in group(one,("judge","judge_family","model","policy","stage","reference")).items():
        singles[key]={"pass":summarize_effect(rows,"pass_native"),"disagreement":summarize_effect(rows,"discrepancy"),
            "diagnostic_classes":dict(Counter(r["comparison"] for r in rows)), "scorer_status":dict(Counter(r["status"] for r in rows)),
            "cross_tab_judge_reference":dict(Counter(f"{r['pass_native']}/{r['reference_value']}" for r in rows))}
    paired={}
    for key,rows in group(two,("model","policy","stage","reference")).items():
        paired[key]={"J2_minus_J1":summarize_effect(rows,"delta"),"J1_J2_transition":dict(Counter(r["pair"] for r in rows))}
    e.save(DEST,{"individual_assignments":len(one),"core_paired_assignments":len(two),
              "unique_scored":len(compared),"individual_cells":singles,"paired_cells":paired,
              "interpretation":"Each ID+OOD row has corresponding split-specific rows. Do not sum these overlapping rows.",
              "primary_e5_protocol_sha256":e.digest(e.PROTOCOL),"secondary_analysis_sha256":e.digest(PROTOCOL)})
    print("E5 analytical cross-tabs",len(singles),"paired cells",len(paired),"scored",len(compared))


def test():
    # Synthetic fixtures exercise interval arithmetic only; they are never written into empirical tables.
    rows=[{"base":b,"split":"test","family":"f","x":v,"x_lo":v,"x_hi":v} for b,v in [("a",1),("b",0)]]
    assert exact_cluster_interval(rows,"x")==[0.,1.]
    assert summarize_effect(rows,"x")["point_among_known"]==.5
    rows[0].update(x=None,x_lo=0,x_hi=1)
    assert summarize_effect(rows,"x")["ci95_cluster_percentile_complete"] is None
    assert summarize_effect(rows,"x")["fixed_denominator_identification_bounds"]==[0.,.5]
    assert paired_bounds(1,None)==(-1,0) and paired_bounds(None,1)==(0,1) and paired_bounds(None,None)==(-1,1)
    assert classify({"upstream_class":"parse_error"},0)==(None,None)
    print("Finite resampling, paired bounds, missingness and invalid-parser fixtures passed.")


if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("command",choices=("freeze","test","analyze"));a=p.parse_args()
    {"freeze":freeze,"test":test,"analyze":analyze}[a.command]()
