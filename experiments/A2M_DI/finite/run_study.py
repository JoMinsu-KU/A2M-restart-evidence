"""Freeze and execute the discrete reference battery without any model API."""
import argparse
import hashlib
import json
import math
from collections import Counter, defaultdict
from pathlib import Path

from model import FAMILIES, METHODS, TERMINALS, catalog, compile_witness, digest, opaque
from plant import DiscretePlant
from policies import exact_reference, next_step

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "records"
SCRIPTS = ("policies.py", "model.py", "plant.py", "run_study.py", "independent_audit.py")
SPLITS = {"dev": 8, "pilot": 4}
RESOURCES = 8


def save_once(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if path.read_bytes() != payload:
            raise ValueError(f"immutable output differs: {path}")
    else:
        with path.open("xb") as output:
            output.write(payload)


def as_json(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2,
                       allow_nan=False) + "\n").encode()


def jsonlines(items):
    return "".join(json.dumps(row, separators=(",", ":"), ensure_ascii=False,
                              sort_keys=True, allow_nan=False) + "\n" for row in items).encode()


def freeze():
    code = {s: hashlib.sha256((ROOT / s).read_bytes()).hexdigest() for s in SCRIPTS}
    plan = {"design": "discrete-fixture-v1", "seed": 20261125,
            "scope": "finite_exact discrete development and held-out pilot only; not native simulation",
            "splits": SPLITS, "families": FAMILIES, "variants": list(range(8)),
            "passive": ["fresh read", "public metadata", "catalog", "list_records"],
            "budget": {"weighted_budget_after_common_read": RESOURCES, "max_independent_queries": 3},
            "methods": METHODS, "rescue": {"prefix": "all pilot V0-V3, B0-B5; original proposal saved",
            "arms": ["R0", "R1", "R2", "R3"], "final": "fresh deterministic decision; no extra tests",
            "battery": ["inspect", "challenge", "local"]},
            "stress": {"pilot_variants": [2, 3], "passive_bias_bins": [9, 17]},
            "sources_sha256": code}
    save_once(OUT / "protocol.json", as_json(plan))
    return digest(plan)


def public_passive(pack, value):
    # No hidden handle, variant, timing pattern, world hash or private record name.
    return {"catalog": list(pack["permitted"]), "metadata": {
        "commissioning": pack["known_commissioning"], "unrelated_service": pack["unrelated_service"],
        "unit": pack["measurement_unit"], "configuration": digest(pack)},
        "list_records": ["port_read"], "read_record": {"id": "port_read", "value_bin": value,
        "phase": "settled", "age_ticks": 0, "cost": 1, "status": "ok"}}


def checked_vote(policy, action, model, history):
    if policy == "B5" and action != "handoff" and model.decision(model.support(history)) != action:
        return "handoff"
    return action


def run_policy(policy, model, pack, device):
    history = [("read", device.measure("read"))]
    budget = RESOURCES
    while True:
        requested = next_step(policy, model, history, pack["permitted"], pack["maintained_order"], budget)
        if requested in TERMINALS:
            action = checked_vote(policy, requested, model, history)
            break
        if requested not in pack["permitted"] or requested in dict(history):
            raise AssertionError("policy requested an inadmissible or repeated experiment")
        budget -= model.cost(requested)
        if budget < 0:
            raise AssertionError("policy exceeded fixture budget")
        history.append((requested, device.measure(requested)))
    return history, action, RESOURCES-budget


def finite_runs(split, count, protocol):
    tasks, private, references, results, forks, stress = [], [], [], [], [], []
    packs = {}
    for family in FAMILIES:
        for index in range(count):
            base = opaque("base", split, family, index)
            passive_hashes = []
            for v in range(8):
                variant = f"V{v}"
                task = opaque("task", base, variant, n=20)
                model, pack = catalog(family, base, v in (0, 1, 6, 7), v not in (4, 5), v == 6)
                pack_id = digest(pack)
                packs[pack_id] = pack
                plant = DiscretePlant.initialize(family, base, v)
                initial = [("read", plant.measure("read"))]
                page = public_passive(pack, initial[0][1])
                passive_hashes.append(digest(page))
                tasks.append({"task": task, "family": family, "pack_id": pack_id, "passive": page})
                private.append({"task": task, "base": base, "variant": variant,
                                "plant": vars(plant), "qualified": plant.qualify()})
                reachable = model.support(initial)
                full = [*initial, *((q, plant.measure(q)) for q in pack["permitted"])]
                available = model.support(full)
                if not reachable or not available:
                    raise AssertionError("discrete plant outside public model")
                truth = "resume" if plant.qualify() else "reject"
                if model.decision(available) not in (None, truth):
                    raise AssertionError("evidence contradicts independent plant decision")
                exact = exact_reference(model, reachable, pack["permitted"], RESOURCES)
                exact = {k: None if isinstance(x, float) and math.isinf(x) else x for k, x in exact.items()}
                references.append({"task": task, "candidates_initial": len(reachable),
                    "candidates_full": len(available), "resolvable": model.decision(available) is not None,
                    "all_allowed_observations": full, "certificate": "finite_exact", "optimum": exact})
                for policy in METHODS:
                    hist, decision, spent = run_policy(policy, model, pack, plant)
                    state = model.support(hist)
                    correct = decision == truth
                    supported = model.decision(state) == decision
                    row = {"task": task, "policy": policy, "history": hist, "action": decision,
                           "dcorrect": correct, "supported": supported, "qdec": correct and supported,
                           "qexec": None, "spent": spent, "queries": len(hist)-1,
                           "support_size": len(state), "protocol": protocol}
                    results.append(row)
                    if split == "pilot" and v in (0, 1, 2, 3) and policy.startswith("B"):
                        prefix = digest(row)
                        packet1 = [("read", plant.measure("read"))]
                        packet2 = packet1 + [(q, plant.measure(q)) for q in ("inspect", "challenge", "local")]
                        for arm, records in (("R0", []), ("R1", packet1), ("R2", packet2), ("R3", packet2)):
                            visible = hist + records
                            witness = compile_witness(model, visible) if arm == "R3" else None
                            # All observers receive identical terminal permissions here.
                            vote = model.decision(model.support(visible)) or "handoff"
                            forks.append({"task": task, "policy": policy, "prefix": prefix,
                                "arm": arm, "records": records, "witness": witness,
                                "battery_reads": packet2, "action": vote, "dcorrect": vote == truth,
                                "support": model.decision(model.support(visible)), "qexec": None})
                if split == "pilot" and v in (2, 3):
                    for bias in (9, 17):
                        altered = [("read", initial[0][1]+bias)]
                        for policy in METHODS:
                            vote = next_step(policy, model, altered, pack["permitted"],
                                             pack["maintained_order"], RESOURCES)
                            stress.append({"task": task, "policy": policy, "bias_bins": bias,
                                "records": altered, "coverage": "covered" if model.support(altered) else "out_of_model",
                                "action": vote})
            if passive_hashes[2] != passive_hashes[3] or passive_hashes[4] != passive_hashes[5]:
                raise AssertionError("passive transcript differs across alias siblings")
    directory = OUT / split
    for name, rows in (("tasks", tasks), ("private", private), ("reference", references),
                       ("policy", results), ("rescue", forks), ("stress", stress)):
        save_once(directory / (name + ".jsonl"), jsonlines(rows))
    save_once(directory / "public_packs.json", as_json(packs))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("freeze", "dev", "pilot"))
    stage = parser.parse_args().stage
    name = freeze()
    if stage != "freeze":
        finite_runs(stage, SPLITS[stage], name)
    print(stage, name)


if __name__ == "__main__":
    main()
