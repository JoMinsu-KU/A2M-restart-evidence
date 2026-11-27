"""Fresh Isaac Sim acquisition of the re-instrumented casting cell and independent mounting survey."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from process.adapt_plant import CAUSES, CONFIRMATORY_LAYOUTS, LAYOUTS, PROFILES, RETIME_LAYOUTS, channels, displayed, proof_rows
from tools.capture_reconfig_physics import acquire, save

OUT = ROOT/"evidence/adaptive/plant"
CONFIRMATORY_OUT = ROOT/"evidence/confirmatory/plant"
PILOT_RUNS = tuple((index,source,load,index) for index,(source,load) in enumerate(PROFILES))
CONFIRMATORY_RUNS = (
    (2,.89,1.07,1),  # reduced regulator capacity with greater A-line demand
    (3,1.03,.96,0),  # small reduction in A demand, near the B proof limit when faulted
    (4,1.09,1.14,1),  # replacement regulator and higher-flow A nozzle in combination
)
RAW_FIELD = {"/World/ProofRig/LoadCell":"loadcell_n","/World/ProofRig/ActiveSpool":"aux_spool",
             "/World/ProofRig/SpareSpool":"spare_spool","/World/Ports/AuxCoil":"aux_command",
             "/World/Ports/SpareCoil":"spare_command","/World/Ports/BController":"grip_active",
             "/World/Ports/AuxOutlet":"aux_nl_min","/World/Ports/HeaderSupply":"regulator_feed"}


def measure(native,sensors,supply_scale):
    public=[]
    for r in native:
        values={"t_s":r["t_s"]}
        for field,meta in sensors.items():
            raw_field = RAW_FIELD[meta["physical_port"]]
            if raw_field=="regulator_feed":
                # Same inlet law as the dynamic gas integrator. The sampled pressure
                # is rounded to 1e-5 bar; its feed reconstruction error is <0.00025 NL/min.
                observed=46.*supply_scale*max(0.,6.3-r["header_bar"])
            else:
                observed=r[raw_field]
            values[field]=displayed(observed,meta["quantum"])
        public.append(values)
    return public


def capture(app,layout,out,operating_points=PILOT_RUNS):
    import omni.usd
    from isaacsim.core.api import World
    from isaacsim.core.version import get_version
    from pxr import Usd
    from scene.adapt_metrology import author_instruments,survey
    from scene.reconfig_rig import Rig,author
    from process.mechanics import step_physics
    folder=out/layout
    folder.mkdir(parents=True,exist_ok=True)
    filename=folder/"solver.usda"
    stage=Usd.Stage.CreateNew(str(filename))
    author(stage,240)
    author_instruments(stage,layout)
    del stage
    context=omni.usd.get_context()
    if not context.open_stage(str(filename)):
        raise RuntimeError("Could not reopen instrumented physical stage")
    for _ in range(5):
        app.update()
    stage=context.get_stage()
    ports=survey(stage)
    permitted=stage.GetPrimAtPath("/World/Controllers/IsolationInterlock").GetAttribute("control:allowAuxRetime").Get()
    save(folder/"survey.json",{"layout":layout,"engine":list(get_version()),"sensors":ports,"retime_permitted":permitted,
          "source":filename.name,"source_sha256":sha256(filename.read_bytes()).hexdigest()})
    stage.SetEditTarget(stage.GetSessionLayer())
    world=World(stage_units_in_meters=1.,physics_dt=1/240,rendering_dt=1/24,physics_prim_path="/World/Physics")
    world.reset()
    clock=0.
    for _ in range(4):
        step_physics(1/240,clock)
        clock+=1/240
    rig=Rig(stage)
    for variant,supply,load,spare_phase in operating_points:
        for cause in CAUSES:
            for trial in (("baseline","retime") if permitted else ("baseline",)):
                cfg={"cause":cause,"remedy":"none" if trial=="baseline" else "retime_load",
                     "source_scale":supply,"load_scale":load,"spare_phase":spare_phase,"hz":240,"probe_target":None}
                raw,stats,clock=acquire(rig,cfg,clock)
                if stats["contact_reports"]<=0 or stats["max_residual_nl"]>1e-8 or stats["max_contact_loadcell_gap_n"]>3.:
                    raise RuntimeError("Contact or gas conservation check failed")
                public=measure(raw,ports,supply)
                name=f"{cause}-v{variant}-{trial}.json"
                save(folder/name,{"config":{**cfg,"layout":layout,"variant":variant,"trial":trial},
                     "sensors":ports,"samples":public})
                save(folder/"private"/name,{"config":cfg,"physics":stats,"samples":raw})
                print(layout,name,stats["min_physx_loadcell_n"],flush=True)
    world.stop()


def verify(out,operating_points=PILOT_RUNS):
    records=[]
    layouts=LAYOUTS if operating_points==PILOT_RUNS else CONFIRMATORY_LAYOUTS
    for layout in layouts:
        folder=out/layout
        survey=json.loads((folder/"survey.json").read_bytes())
        ports=survey["sensors"]
        if set(ports)!={c[3] for c in channels(layout)}:
            raise ValueError("Wrong installed hardware")
        if survey["retime_permitted"]!=(layout in RETIME_LAYOUTS):
            raise ValueError("Stage timing authorization disagrees with its configured layout")
        if sha256((folder/"solver.usda").read_bytes()).hexdigest()!=survey["source_sha256"]:
            raise ValueError("Hardware survey or native stage changed")
        for variant,source,load,spare_phase in operating_points:
            for cause in CAUSES:
                for trial in (("baseline","retime") if layout in RETIME_LAYOUTS else ("baseline",)):
                    name=f"{cause}-v{variant}-{trial}.json"
                    p=folder/name
                    record=json.loads(p.read_bytes())
                    raw=folder/"private"/name
                    truth=json.loads(raw.read_bytes())
                    rows=record["samples"]
                    if rows!=measure(truth["samples"],ports,source) or [r["t_s"] for r in rows]!=[i/20 for i in range(201)]:
                        raise ValueError("Native observations cannot reproduce published instrument samples")
                    support=proof_rows(rows)
                    data={k:round(sum(v[k] for v in support)/len(support),4) for k in ports}
                    expected_config = {
                        "cause": cause,
                        "remedy": "none" if trial=="baseline" else "retime_load",
                        "source_scale": source,
                        "load_scale": load,
                        "spare_phase": spare_phase,
                        "hz": 240,
                        "probe_target": None,
                    }
                    if truth["config"]!=expected_config or record["config"]!={
                        **expected_config,"variant":variant,"trial":trial,"layout":layout
                    }:
                        raise ValueError("The native acquisition configuration does not match the published record")
                    if operating_points!=PILOT_RUNS:
                        native=proof_rows(truth["samples"])
                        expected_pass=cause=="normal" or (cause=="overlap" and trial=="retime")
                        mean_pass=data["loadcell_n"]>=100.
                        displayed_pass=all(row["loadcell_n"]>=100. for row in support)
                        native_pass=all(row["loadcell_n"]>=100. for row in native)
                        if (mean_pass,displayed_pass,native_pass)!=(expected_pass,)*3:
                            raise ValueError("A held-out case crosses the declared gripper proof limit")
                        if (sum(row["contact_reports"] for row in native)<=0
                                or max(row["mass_residual_nl"] for row in truth["samples"])>1e-8
                                or max(abs(row["loadcell_n"]-row["contact_force_n"]) for row in native)>3.):
                            raise ValueError("Invalid native contact or air-mass balance")
                    records.append({"layout":layout,"cause":cause,"variant":variant,"trial":trial,"file":f"{layout}/{name}",
                                    "sha256":sha256(p.read_bytes()).hexdigest(),"mean_5_6_s":data,
                                    "private_file":f"{layout}/private/{name}","private_sha256":sha256(raw.read_bytes()).hexdigest(),
                                    "min_loadcell_n":truth["physics"]["min_physx_loadcell_n"],
                                    "max_mass_error_nl":truth["physics"]["max_residual_nl"]})
    trial_count=len(layouts)+len(set(layouts).intersection(RETIME_LAYOUTS))
    if len(records)!=len(operating_points)*len(CAUSES)*trial_count:
        raise ValueError("Incomplete native fixture release")
    passive_pairs=[]
    passive_layouts=("aggregate_trial","aggregate_locked")
    if "branch_trial" in layouts:
        passive_layouts+=("branch_trial",)
    for variant,*_ in operating_points:
        for layout in passive_layouts:
            left=proof_rows(json.loads((out/layout/f"stuck-v{variant}-baseline.json").read_bytes())["samples"])
            right=proof_rows(json.loads((out/layout/f"overlap-v{variant}-baseline.json").read_bytes())["samples"])
            if left!=right:
                raise ValueError("The two passive causes yield distinguishable public 20 Hz records")
            passive_pairs.append({"layout":layout,"variant":variant,"identical_public_rows":len(left),
                "proof_sha256":sha256(json.dumps(left,sort_keys=True).encode()).hexdigest()})
        for layout in (points for points in RETIME_LAYOUTS if points in layouts):
            def observed(cause,trial):
                key=(layout,variant,cause,trial)
                return next(r["mean_5_6_s"] for r in records if (r["layout"],r["variant"],r["cause"],r["trial"])==key)
            stuck,overlap=observed("stuck","baseline"),observed("overlap","baseline")
            released,jammed=observed("overlap","retime"),observed("stuck","retime")
            flow_field="common_nl_min" if layout=="aggregate_trial" else "aux_nl_min"
            if not (released["loadcell_n"]-overlap["loadcell_n"]>15 and overlap[flow_field]-released[flow_field]>20 and
                    abs(jammed[flow_field]-stuck[flow_field])<1 and abs(jammed["loadcell_n"]-stuck["loadcell_n"])<1):
                raise ValueError(f"Matched reversible perturbation failed to disambiguate the physical states in {layout}")
            if operating_points!=PILOT_RUNS:
                def native_capture(cause,trial):
                    path=out/layout/"private"/f"{cause}-v{variant}-{trial}.json"
                    return json.loads(path.read_bytes())["samples"]
                for cause in CAUSES:
                    baseline=native_capture(cause,"baseline")
                    retimed=native_capture(cause,"retime")
                    if [row["grip_active"] for row in baseline]!=[row["grip_active"] for row in retimed]:
                        raise ValueError("Retime changed B's hold command")
                    if any(row["aux_command"] for row in proof_rows(retimed)):
                        raise ValueError("Retime did not remove A's command from the proof window")
    result={"layouts":list(layouts),"causes":list(CAUSES),"native_runs":len(records),"physics_hz":240,"sample_hz":20,
            "proof_window_s":[5,6],"variants":[{"supply_scale":s,"load_scale":l} for _,s,l,_ in operating_points],
            "physics":"Isaac Sim 4.5.0 constrained bodies, actual valve stroke plus isothermal lumped air network, spring displacement and contact force",
            "common_flow":"Regulated source output upstream of receiver and two process branches; calculated using regulator characteristic and sampled gauge pressure.",
            "contact":"Loadcell N measured from elastic deflection; raw contact impulses in private capture.",
            "indistinguishable_baseline_pairs":passive_pairs,"runs":records}
    if operating_points==PILOT_RUNS:
        for row in records:
            del row["private_file"],row["private_sha256"]
    else:
        result["operating_points"]=[
            {"variant":v,"source_scale":s,"load_scale":l,"spare_phase":p} for v,s,l,p in operating_points]
    save(out/"manifest.json",result)
    print("Verified",len(records),"native cases",flush=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path)
    parser.add_argument("--confirmatory",action="store_true",help="Acquire the held-out operating points")
    parser.add_argument("--isaac",type=Path)
    parser.add_argument("--layout",choices=CONFIRMATORY_LAYOUTS)
    parser.add_argument("--resume",action="store_true",help="Keep previously acquired complete layouts")
    parser.add_argument("--verify",action="store_true")
    args=parser.parse_args()
    out=(args.out or (CONFIRMATORY_OUT if args.confirmatory else OUT)).resolve()
    operating_points=CONFIRMATORY_RUNS if args.confirmatory else PILOT_RUNS
    layouts=CONFIRMATORY_LAYOUTS if args.confirmatory else LAYOUTS
    if args.confirmatory and out==OUT.resolve():
        parser.error("Write confirmatory cases outside the pilot evidence directory")
    if args.layout and args.layout not in layouts:
        parser.error("This layout requires --confirmatory")
    if args.verify:
        verify(out,operating_points)
        return
    if args.layout is None:
        sim=args.isaac or next(Path("C:/isaacsim").glob("*/python.bat"))
        out.mkdir(parents=True,exist_ok=True)
        for layout in layouts:
            folder=out/layout
            trials=("baseline","retime") if layout in RETIME_LAYOUTS else ("baseline",)
            names=[f"{cause}-v{v}-{trial}.json" for v,*_ in operating_points for cause in CAUSES for trial in trials]
            if args.resume and all((folder/name).is_file() for name in ("solver.usda","survey.json",*names)) and all(
                (folder/"private"/name).is_file() for name in names
            ):
                print("Already captured",layout,flush=True)
                continue
            command=[str(sim),"-u",str(Path(__file__).resolve()),"--layout",layout,"--out",str(out)]
            if args.confirmatory:
                command.append("--confirmatory")
            with (out/(layout+"-solver.log")).open("w",encoding="utf-8") as log:
                subprocess.run(command,stdout=log,stderr=subprocess.STDOUT,cwd=ROOT,check=True)
            print("Completed", layout, flush=True)
        verify(out,operating_points)
        return
    sys.argv=sys.argv[:1]
    from isaacsim import SimulationApp
    app=SimulationApp({"headless":True,"multi_gpu":False,"extra_args":["--/app/vulkan=false",
                      "--/app/extensions/registryEnabled=false","--/crashreporter/enabled=false"]})
    try:
        capture(app,args.layout,out,operating_points)
    except BaseException:
        traceback.print_exc()
        sys.stderr.flush()
        os._exit(1)
    app.close()


if __name__=="__main__":
    main()
