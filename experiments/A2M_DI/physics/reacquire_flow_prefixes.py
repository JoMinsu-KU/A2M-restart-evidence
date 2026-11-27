"""Advance frozen circuit surveys through additional real simulated input sequences on CPU."""
import argparse
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
from itertools import product
from pathlib import Path
import sys

from config import FORKS,ROOT,SPLITS,load,parameters,save,task_id
from hydraulic_capture import acquire
from verify_physics import evaluate,sample_path


def capture_one(args):
    split,family,index,prefix=args
    p=parameters(split,family,index)
    for v in range(8):
        base_path=sample_path(p,v,240,"R0")
        base=load(base_path)
        stage=base_path.parents[2]/f"v{v}.usda"
        if not stage.is_file():raise FileNotFoundError(stage)
        graph=base["sampling_operator_from_usd"]
        for fork in FORKS if v<4 else ("counterfactual","R0"):
            path=sample_path(p,v,240,fork,prefix)
            if path.is_file():continue
            data=acquire(p,v,graph,240,fork,prefix)
            data["frozen_native_usd_sha256"]=sha256(stage.read_bytes()).hexdigest()
            data["native_survey_source_sha256"]=sha256(base_path.read_bytes()).hexdigest()
            save(path,data)
        uid=task_id(p["base"],v)
        public,label,traces=evaluate(p,v,240,prefix)
        save(ROOT/"observations"/f"prefix{prefix}"/split/(uid+".json"),public)
        save(ROOT/"private/labels"/f"prefix{prefix}"/split/(uid+".json"),label)
        save(ROOT/"audits/sparse"/f"{uid}_prefix{prefix}.json",traces)
    return split,family,index,prefix


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--splits",nargs="+",choices=SPLITS,required=True)
    cli.add_argument("--prefix",nargs="+",type=int,choices=range(1,9),required=True)
    cli.add_argument("--workers",type=int,default=4)
    args=cli.parse_args()
    jobs=[(s,f,i,n) for s in args.splits for n in args.prefix for i in range(SPLITS[s]) for f in ("F1","F2")]
    with ProcessPoolExecutor(args.workers) as pool:
        for item in pool.map(capture_one,jobs):print("CPU_PREFIX_RELEASE",*item,flush=True)
