"""On-demand physically acquired histories for named bases. Leaves complete-split audits intact."""
import argparse
from pathlib import Path
import sys
import traceback

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
from config import FORKS,ROOT,SPLITS,parameters,save,task_id
from hydraulic_capture import acquire,assemble
from isaac_capture import author,run_fork
from verify_physics import evaluate


def run(app,args):
    for n in args.prefix:
        for index in args.index:
            for family in args.families:
                p=parameters(args.split,family,index)
                dirname=f"hz240_prefix{n}"
                if family=="F3":
                    out=ROOT/"private"/family/args.split/dirname
                    out.mkdir(parents=True,exist_ok=True)
                    stage=out/f"sparse_base_{index}.usda"
                    layouts=author(stage,args.split,[index],240)
                    for fork in FORKS:
                        if all((out/p["base"]/profile/(fork+".json.gz")).is_file()
                               for profile in ("fit","miss","irrelevant","other_fit")):continue
                        run_fork(app,stage,layouts,240,fork,out,n)
                else:
                    out=ROOT/"private"/family/args.split/p["base"]
                    for v in args.variants:
                        stage=out/f"sparse_v{v}.usda"
                        ports=assemble(p,v,stage)
                        for fork in FORKS if v<4 else ("R0","counterfactual"):
                            path=out/dirname/f"v{v}"/(fork+".json.gz")
                            if path.is_file():continue
                            save(path,acquire(p,v,ports,240,fork,n))
                for v in args.variants:
                    public,label,traces=evaluate(p,v,240,n)
                    uid=task_id(p["base"],v)
                    save(ROOT/"observations"/("prefix"+str(n))/args.split/(uid+".json"),public)
                    save(ROOT/"private/labels"/("prefix"+str(n))/args.split/(uid+".json"),label)
                    save(ROOT/"audits/sparse"/f"{uid}_prefix{n}.json",traces)
                print("SPARSE_RELEASE",args.split,index,family,n,len(args.variants),flush=True)


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--split",choices=SPLITS,required=True)
    cli.add_argument("--index",type=int,nargs="+",required=True)
    cli.add_argument("--prefix",type=int,nargs="+",choices=range(1,9),required=True)
    cli.add_argument("--families",nargs="+",choices=("F1","F2","F3"),default=["F1","F2","F3"])
    cli.add_argument("--variants",type=int,nargs="+",choices=range(8),default=list(range(8)))
    args=cli.parse_args()
    if any(i<0 or i>=SPLITS[args.split] for i in args.index):cli.error("index outside split")
    sys.argv=sys.argv[:1]
    from isaacsim import SimulationApp
    app=SimulationApp({"headless":True,"multi_gpu":False,"width":320,"height":240,"extra_args":[
        "--/app/vulkan=false","--/app/extensions/registryEnabled=false","--/crashreporter/enabled=false"]})
    try:
        run(app,args)
    except BaseException:
        traceback.print_exc()
        raise
    finally:app.close()
