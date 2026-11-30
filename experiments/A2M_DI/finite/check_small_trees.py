"""Brute-force all legal observation-dependent decision trees on toy reference sets."""
from itertools import product
import json
from pathlib import Path
from native_study import jsonfile

ROOT=Path(__file__).resolve().parent


def enumerate_trees(candidates,tests,costs,budget):
    labels={row["expected_action"] for row in candidates}
    weight=sum(r["prior_weight"] for r in candidates)
    if len(labels)==1:
        return {(0,0,weight)}
    # Tuple: total over prior mass of cost, worst cost, resolved prior mass.
    alternatives={(0,0,0)}
    for name in tests:
        c=costs[name]
        if c>budget:continue
        groups={}
        for row in candidates:
            groups.setdefault(row["predicted"][name],[]).append(row)
        if len(groups)<2:continue
        rest=tuple(t for t in tests if t!=name)
        choices=[enumerate_trees(g,rest,costs,budget-c) for g in groups.values()]
        for continuation in product(*choices):
            alternatives.add((c*weight + sum(x[0] for x in continuation),
                              c+max(x[1] for x in continuation),
                              sum(x[2] for x in continuation)))
    return alternatives


def run():
    all_totals={}
    for split in ("dev","pilot"):
        folder=ROOT/"records"/split
        packs=json.loads((folder/"public_packs.json").read_bytes())
        tasks={r["task"]:r for r in map(json.loads,(folder/"tasks.jsonl").read_bytes().splitlines())}
        rows=list(map(json.loads,(folder/"reference.jsonl").read_bytes().splitlines()))
        tree_count=0
        for row in rows:
            task=tasks[row["task"]]
            pack=packs[task["pack_id"]]
            read=task["passive"]["read_record"]["value_bin"]
            group=[h for h in pack["candidates"] if h["predicted"]["read"]==read]
            n=sum(h["prior_weight"] for h in group)
            costs=dict(zip(pack["queries"],pack["costs"]))
            all_trees=enumerate_trees(group,pack["permitted"],costs,8)
            tree_count+=len(all_trees)
            full=[t for t in all_trees if t[2]==n]
            expected=min(t[0] for t in full)/n if full else None
            worst=min(t[1] for t in full) if full else None
            max_probability=max(t[2] for t in all_trees)/n
            optimum=row["optimum"]
            assert optimum["expected"]==expected and optimum["worst"]==worst
            assert abs(optimum["resolution_probability"]-max_probability)<1e-12
        all_totals[split]={"tasks":len(rows),"total_distinct_metric_tuples_conditional_on_actual_initial_views":tree_count}
    jsonfile(ROOT/"records"/"independent_tree_reference.json",{"objective":"enumerate complete and partial diagnostic policy trees; objective triples coalesced","results":all_totals})
    print(all_totals)


if __name__=="__main__":run()
