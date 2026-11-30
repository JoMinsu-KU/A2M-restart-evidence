"""Build, run, and review the die-casting cell using the project's normal entry point."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

BASE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(BASE))
from control.cooling import SCENARIOS
from control.review import EXPECTED


def resolve_program(explicit, candidates, description):
    choices=[Path(p) for p in ([explicit] if explicit else candidates) if p]
    for p in choices:
        if p.is_file():
            return p.resolve()
    raise FileNotFoundError(f"{description}: specify its path; searched {choices}")


def run(program, *args, env=None):
    command=[str(program),*map(str,args)]
    print("Running",subprocess.list2cmdline(command),flush=True)
    e=os.environ.copy() if env is None else dict(env)
    e.setdefault("PYTHONIOENCODING","utf-8")
    subprocess.run(command,cwd=BASE,check=True,env=e)


def review_files(out, cases, python, checkout):
    for name in cases:
        cmd=["-m","control.evaluate","--run",out/name/"isaac-evidence.json","--out",out/name]
        if checkout:
            cmd.extend(["--upstream",checkout])
        run(python,*cmd)
    results=[json.loads((out/name/"review.json").read_text(encoding="utf-8")) for name in cases]
    from control.evaluate import summarize
    summary={"source":"Isaac Sim captured instruments via MCP","cases":list(cases),
             "expected":{name:EXPECTED[name] for name in cases},"methods":summarize(results),
             "decisions":{r["scenario"]:r["decision"]["action"] for r in results}}
    (out/"summary.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf-8")
    return results


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("action",choices=["build","run","review","open","physics","film","viewer","capture-meters","compare-meters","capture-lines","compare-lines","all"],nargs="?",default="all")
    p.add_argument("--out",type=Path,default=BASE/"evidence")
    p.add_argument("--case",choices=["all",*SCENARIOS],default="all")
    p.add_argument("--isaac-python",default=os.environ.get("ISAAC_PYTHON"))
    p.add_argument("--usd-python",default=os.environ.get("USD_PYTHON"))
    p.add_argument("--a2m-python",default=os.environ.get("A2M_PYTHON"))
    p.add_argument("--a2m-checkout",type=Path,default=Path(os.environ.get("A2M_CHECKOUT",Path.home()/"A2M")))
    p.add_argument("--portable",action="store_true",help="Use the bundled MCP adapter instead of the original A2M client")
    p.add_argument("--show",action="store_true",help="Display the 3D solver during the simulated production cycle.")
    p.add_argument("--gpt",action="store_true",help="Run the live OpenAI comparison arm.")
    p.add_argument("--env-file",type=Path,help="Explicit local .env for the GPT inspection.")
    args=p.parse_args()
    if (args.gpt or args.env_file) and args.action not in ("compare-meters", "compare-lines"):
        p.error("--gpt and --env-file apply only to comparison tasks")
    cases=list(SCENARIOS) if args.case=="all" else [args.case]
    out=args.out.resolve();out.mkdir(parents=True,exist_ok=True)
    envs=Path.home()/"anaconda3"/"envs"
    exe="python.exe" if os.name=="nt" else "bin/python"
    if args.action in ("all","build"):
        usd=resolve_program(args.usd_python,[envs/"cellio-isaac62"/exe,sys.executable],"Python with pxr and Pillow")
        run(usd,"-m","scene.cell")
    if args.action in ("all","run","open","physics","film","capture-meters","capture-lines"):
        sim=resolve_program(args.isaac_python,[*Path("C:/isaacsim").glob("*/python.bat"),envs/"pcag-isaac51"/exe],
                            "Isaac Sim python.bat / python.sh")
    if args.action=="capture-meters":
        run(sim,"-u","tools/capture_meter_inspection.py","--out",out/"meter-inspection/cases")
    if args.action=="capture-lines":
        run(sim,"-u","tools/capture_line_utilities.py","--out",out/"line-utilities")
    if args.action in ("compare-meters","compare-lines"):
        py=resolve_program(args.a2m_python,[envs/"manusTest"/exe,sys.executable],"Python for the A2M comparison")
        options=["--portable"] if args.portable else ["--checkout",args.a2m_checkout]
        if args.gpt:options.append("--gpt")
        if args.env_file:options.extend(["--env-file",args.env_file.resolve()])
        program, folder = (("compare_lines.py","line-restart") if args.action=="compare-lines"
                           else ("compare_meters.py","meter-inspection"))
        run(py,"tools/"+program,"--root",out/folder,*options)
    if args.action in ("all","run","open"):
        cmd=["-u","tools/isaac_run.py","--out",out,"--case",args.case]
        if args.action=="open":
            cmd+=["--interactive"]
        else:
            cmd+=["--renders"]
        e=os.environ.copy()
        if args.a2m_python:e["A2M_PYTHON"]=str(args.a2m_python)
        e["A2M_CHECKOUT"]=str(args.a2m_checkout)
        if args.portable:e["DIECAST_PORTABLE"]="1"
        run(sim,*cmd,env=e)
    if args.action in ("all","review"):
        py=resolve_program(args.a2m_python,[envs/"manusTest"/exe,sys.executable],"Python for A2M")
        review_files(out,cases,py,None if args.portable else args.a2m_checkout)
    if args.action in ("all","physics"):
        case="normal" if args.case=="all" else args.case
        cli=["-u","tools/production_run.py","--out",out,"--case",case,"--confirm-virtual-shot"]
        if args.show:cli.append("--show")
        run(sim,*cli)
    if args.action in ("all","film"):
        run(sim,"-u","tools/film.py","--out",out)
    if args.action=="viewer" or args.action=="all" and args.case=="all":
        run(sys.executable,BASE/"tools/make_viewer.py","--evidence",out)


if __name__=="__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        raise SystemExit(error.returncode) from None
