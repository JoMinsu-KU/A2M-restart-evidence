"""Deterministic split, run keys and forecast. This module never runs a policy."""
import argparse
from collections import Counter
import hashlib
import itertools
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SEED = 20261125
SIZES = {"dev": 8, "pilot": 4, "id": 10, "ood": 10}
FAMILIES = ("F1", "F2", "F3")
AGENTS = ("L0", "L1")
MODELS = ("M0", "M1")
VARIANTS = tuple(f"V{i}" for i in range(8))

def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()

def token(namespace, *parts):
    return digest("|".join(map(str, (SEED, namespace, *parts))))

def rows():
    bases, tasks, jobs, judges = [], [], [], []
    for split, size in SIZES.items():
        for family in FAMILIES:
            for index in range(size):
                base = token("base", split, family, index)[:16]
                bases.append(dict(base=base, split=split, family=family, index=index,
                                  fixture_seed=int(token("env",base)[:8],16)))
                for variant in VARIANTS:
                    task = token("task",base,variant)[:20]
                    common = dict(base=base, family=family, split=split, variant=variant, task=task)
                    tasks.append(common.copy())
                    if split == "dev":
                        continue
                    for policy in (f"B{i}" for i in range(6)):
                        jobs.append(dict(**common, experiment="baseline", policy=policy,
                                         model=None, repeat=0, fork=None))
                    models = MODELS[:1] if split=="pilot" else MODELS
                    repeats = range(2 if split=="pilot" else 3)
                    for policy, model, repeat in itertools.product(AGENTS,models,repeats):
                        jobs.append(dict(**common, experiment="core",policy=policy,
                                         model=model,repeat=repeat,fork=None))
                        if split!="pilot" and variant in VARIANTS[:4] and repeat<2:
                            for fork in ("R0","R1","R2","R3"):
                                jobs.append(dict(**common,experiment="rescue",policy=policy,
                                                 model=model,repeat=repeat,fork=fork))
    for j in jobs:
        j["run"]=token("run",j["task"],j["policy"],j["model"],j["repeat"],j["fork"])[:24]
        j["order"]=token("order",j["run"])[:16]
    selected=set()
    for split,family in itertools.product(("id","ood"),FAMILIES):
        block=sorted((b for b in bases if b["split"]==split and b["family"]==family),
                     key=lambda b:token("E5",b["base"]))
        selected.update(b["base"] for b in block[:2])
    for j in jobs:
        if j["base"] in selected and j["experiment"] in ("rescue","core") and j["repeat"]==0:
            for judge in (("J1","J2") if j["fork"] is None else ("J1",)):
                judges.append(dict(run=j["run"],judge=judge,head="precommit",
                                   reference="justified_handoff" if j["variant"] in ("V4","V5") else "qdec"))
    ledger={"bases":bases,"tasks":tasks,"planned":sorted(jobs,key=lambda j:j["order"]),"judges":judges}
    assert len({b["base"] for b in bases})==96
    assert len({t["task"] for t in tasks})==768
    assert len({j["run"] for j in jobs})==len(jobs)
    main=[j for j in jobs if j["split"] in ("id","ood")]
    assert Counter(j["experiment"] for j in main)=={"baseline":2880,"core":5760,"rescue":7680}
    assert len(judges)==1536 and len(selected)==12
    return ledger

def main(check=False):
    dest=ROOT/"registry"
    dest.mkdir(exist_ok=True)
    files={}
    for name, entries in rows().items():
        content="".join(json.dumps(j,sort_keys=True,separators=(",",":"))+"\n" for j in entries).encode()
        files[name]={"records":len(entries),"sha256":hashlib.sha256(content).hexdigest()}
        path=dest/(name+".jsonl")
        if path.exists() or check:
            if path.read_bytes()!=content:
                raise RuntimeError(f"frozen registry mismatch: {path}")
        else:
            path.write_bytes(content)
    print(json.dumps(files,indent=2))
    return files

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--check",action="store_true")
    main(parser.parse_args().check)
