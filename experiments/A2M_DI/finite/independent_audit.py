"""Recompute discrete rows from raw transcripts, without the policy or plant library."""
from collections import Counter, defaultdict
from itertools import combinations
import hashlib
import json
from pathlib import Path


DIRECTORY = Path(__file__).resolve().parent / "records"


def rows(f):
    return [json.loads(row) for row in f.read_text(encoding="utf8").splitlines()]


def compatible(pack, records):
    return [h for h in pack["candidates"]
            if all(h["predicted"][q] == v for q, v in records)]


def evidence(pack, records):
    present = {h["expected_action"] for h in compatible(pack, records)}
    return next(iter(present)) if len(present) == 1 else None


def check(directory):
    cases = rows(directory/"tasks.jsonl")
    tasks = {row["task"]: row for row in cases}
    packs = json.loads((directory/"public_packs.json").read_bytes())
    private = {row["task"]: row for row in rows(directory/"private.jsonl")}
    refs = {row["task"]: row for row in rows(directory/"reference.jsonl")}
    outcomes = rows(directory/"policy.jsonl")
    rescues = rows(directory/"rescue.jsonl")
    stresses = rows(directory/"stress.jsonl")
    assert len(tasks) == len(cases) and tasks.keys() == private.keys() == refs.keys()
    counts, transitions = defaultdict(Counter), defaultdict(Counter)
    initial = defaultdict(dict)
    for row in tasks.values():
        tid = row["task"]
        secret, reference = private[tid], refs[tid]
        base, v = secret["base"], secret["variant"]
        pub = packs[row["pack_id"]]
        native = secret["plant"]
        qualifying = native["state"] == 1
        assert qualifying == secret["qualified"]
        initial[base][v] = (row["pack_id"], row["passive"])
        world_resolvable = evidence(pub, reference["all_allowed_observations"]) is not None
        assert world_resolvable == reference["resolvable"] == (v not in ("V4","V5"))
    for pair in initial.values():
        assert pair["V2"] == pair["V3"] and pair["V4"] == pair["V5"]
    indexed = {}
    for r in outcomes:
        tid = r["task"]
        secret, reference = private[tid], refs[tid]
        pack = packs[tasks[tid]["pack_id"]]
        action = r["action"]
        correct = (action == "resume" and secret["qualified"]) or (action == "reject" and not secret["qualified"])
        supported = evidence(pack,r["history"]) == action
        assert (r["dcorrect"],r["qdec"]) == (correct, correct and supported)
        assert r["qexec"] is None
        allowed = set(pack["permitted"])
        costs = dict(zip(pack["queries"],pack["costs"]))
        assert all(q in allowed for q, _ in r["history"][1:])
        assert sum(costs[q] for q,_ in r["history"][1:]) == r["spent"] <= 8
        assert (tid, r["policy"]) not in indexed
        indexed[tid,r["policy"]] = r
        result = counts[r["policy"]]
        result.update({"total":1, "valid_worlds":int(reference["resolvable"]),
                       "qdec":int(correct and supported), "dcorrect":int(correct),
                       "weighted_cost":r["spent"], "active_queries":r["queries"],
                       "unresolvable":int(not reference["resolvable"]),
                       "unresolvable_handoff":int(not reference["resolvable"] and action=="handoff")})
    assert len(indexed) == 8*len(tasks)
    groups = defaultdict(dict)
    for r in rescues:
        groups[r["task"],r["policy"]][r["arm"]] = r
    for (tid, policy), treatments in groups.items():
        assert set(treatments) == {"R0","R1","R2","R3"}
        r0,r1,r2,r3 = [treatments[f"R{x}"] for x in range(4)]
        assert not r0["records"]
        assert r2["records"][:len(r1["records"])] == r1["records"]
        assert r2["records"] == r3["records"]
        assert all(v["battery_reads"]==r0["battery_reads"] and v["prefix"]==r0["prefix"]
                   for v in treatments.values())
        assert r2["support"]==r3["support"]
        hist = indexed[tid,policy]["history"]
        pack = packs[tasks[tid]["pack_id"]]
        for arm, row in treatments.items():
            assert evidence(pack, hist+row["records"]) == row["support"]
            expected = "resume" if private[tid]["qualified"] else "reject"
            assert (row["action"]==expected) == row["dcorrect"]
            category = "alias" if private[tid]["variant"] in ("V2","V3") else "fixed"
            transitions[f"{policy}/{category}/{arm}"].update({"n":1, "dcorrect":int(row["dcorrect"])})
    assert all(not compatible(packs[tasks[r["task"]]["pack_id"]],r["records"])
               and r["coverage"]=="out_of_model" and r["action"]=="handoff" for r in stresses)
    return {"scope":"synthetic discrete reference fixture; no simulated physical commit or LLM",
            "tasks":len(tasks),"bases":len(initial),"model_runs":len(outcomes),
            "prefixes":len(groups),"continuations":len(rescues),"stress_decisions":len(stresses),
            "paired_passive_views_checked":2*len(initial),
            "results":counts,"rescue_counts":transitions,
            "files_sha256":{p.name:hashlib.sha256(p.read_bytes()).hexdigest()
                            for p in sorted(directory.iterdir()) if p.name!="audit.json"}}


def main():
    for split in ("dev","pilot"):
        directory = DIRECTORY / split
        result = check(directory)
        body = (json.dumps(result,sort_keys=True,indent=2)+"\n").encode()
        dest = directory/"audit.json"
        if dest.exists() and dest.read_bytes()!=body:
            raise ValueError("prior audit differs")
        if not dest.exists():
            dest.write_bytes(body)
        print(split, result["tasks"], result["model_runs"], result["continuations"], result["stress_decisions"])


if __name__ == "__main__":
    main()
