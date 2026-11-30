"""Local E4 model arms. Only observation paths and transcript directories differ from core."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from itertools import product
import json
from pathlib import Path
import sys
import threading
import time

HERE=Path(__file__).resolve().parent
FINITE=HERE.parent
ROOT=FINITE.parent
sys.path[:0]=[str(FINITE),str(ROOT/"tools")]
import model_run as main
from native_stress import transform
from native_study import filehash, jsonfile, jsonlines

def jobs():
    design=json.loads((FINITE/"native_records/stress/protocol.json").read_bytes())
    rows=[]
    for task,level,policy,model in product(design["base_selection"],design["levels"],("L0","L1"),("M0","M1")):
        key=main.sha(["E4-native-llm-v1",task["task"],level,policy,model])
        rows.append(dict(task,level=level,policy=policy,model=model,repeat=0,fork=None,experiment="core",
                         run="stress-"+key[:24],order=main.sha(["e4-order",key])[:16]))
    assert len({r["run"] for r in rows})==len(rows)==192
    return sorted(rows,key=lambda r:r["order"])

def freeze():
    rows=jobs()
    tracked=(HERE/"run.py",HERE/"score.py",FINITE/"native_stress.py",FINITE/"native_records/stress/protocol.json",
             ROOT/"protocols/main_admission.json",ROOT/"tools/model_run.py",ROOT/"tools/measurements.py",
             ROOT/"tools/provider.py",ROOT/"tools/local_models.py",FINITE/"native_contract.py",FINITE/"native_score.py")
    lock={"design":"E4 sensor bias on independently acquired main-split native records","jobs":len(rows),
          "schedule":main.sha(rows),"hashes":{p.relative_to(ROOT).as_posix():filehash(p) for p in tracked},
          "repeat":0,"model_snapshots":main.MODELS,"slots":main.ROUTES,"prompt_revision":main.PROMPT_REV,
          "paired_seed":"same base/variant/model/repeat/turn seed as main, independent fresh inference in each stress arm",
          "budgets":{"physical":8,"logical":20,"model_turns":12,"per_call_output_tokens":256,"external_usd":0},
          "endpoints":["counterfactual correct action","initial, available and selected-evidence model coverage",
                       "unsupported decisive action","conditional QDR on resolvable cases, reported with denominator",
                       "validated simulator command when receipt available"],"control":"fixed mild versus strong; no policy-specific input rewriting"}
    jsonlines(HERE/"schedule.jsonl",rows)
    jsonfile(HERE/"protocol.json",lock)
    return rows

def observation(row):
    return HERE/"inputs"/row["level"]/row["split"]/(row["task"]+".json")

def location(row):
    return HERE/"live"/row["split"]/row["level"]/row["policy"]/row["model"]/(row["run"]+".json.gz")

def prepare(rows):
    inventory=[]
    cases=sorted({(r["task"],r["split"],r["level"]) for r in rows})
    for task,split,level in cases:
        for n in range(9):
            relative=Path(split)/(task+".json") if n==0 else Path("prefix"+str(n))/split/(task+".json")
            src=ROOT/"physics/observations"/relative
            if not src.exists():continue
            dest=HERE/"inputs"/level/relative
            original=json.loads(src.read_bytes())
            modified=transform(original,level)
            assert modified["probe"]==original["probe"] and modified["permissions"]==original["permissions"]
            jsonfile(dest,modified)
            inventory.append({"input":dest.relative_to(HERE).as_posix(),"source":src.relative_to(ROOT).as_posix(),
                              "original_sha256":filehash(src),"transformed_sha256":filehash(dest)})
    jsonlines(HERE/"acquisitions"/(main.sha(inventory)+".jsonl"),inventory)

def recorded(row,messages,output_schema,rng,turn):
    path=HERE/"responses"/row["split"]/row["run"]/(str(turn)+".json.gz")
    request_hash=main.sha([row["model"],messages,output_schema,rng,main.PROMPT_REV])
    if path.exists():
        old=main.load(path)
        if old["hash"]!=request_hash:raise RuntimeError("previously submitted input changed")
        return old["result"]
    result=main.query(row["model"],messages,output_schema,rng,256)
    main.save(path,{"hash":request_hash,"result":result})
    return result

def execute(selected_split,workers):
    if not json.loads((ROOT/"protocols/main_admission.json").read_bytes())["admitted"]:raise ValueError("main gate pending")
    if not (ROOT/"physics/audits"/("independent_"+selected_split+"_0.json")).is_file():raise ValueError("independent acquisition release pending")
    rows=[r for r in freeze() if r["split"]==selected_split]
    prepare(rows)
    main.record_path=observation
    main.location=location
    main.recorded_query=recorded
    log=HERE/"runtime_attempts.jsonl"
    guard=threading.Lock()
    def one(row):
        t=time.time()
        try: status=main.run_one(row)
        except Exception as exc:
            entry={"status":"interruption","kind":type(exc).__name__,"detail":str(exc)[:600]}
        else:entry={"status":status}
        with guard,log.open("a",encoding="utf8") as f:
            f.write(main.canonical(dict(entry,run=row["run"],start=t,stop=time.time()))+"\n")
    pending=[r for r in rows if not location(r).exists()]
    with ThreadPoolExecutor(workers) as pool:list(pool.map(one,pending))
    stored=sum(location(r).is_file() for r in rows)
    print("E4",selected_split,"stored",stored,"planned",len(rows),flush=True)
    if len(rows)!=stored:raise SystemExit(3)

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage",choices=("freeze","id","ood"))
    parser.add_argument("--workers",type=int,default=2)
    args=parser.parse_args()
    if args.stage=="freeze":print("E4 LLM frozen",len(freeze()))
    else:execute(args.stage,args.workers)
