"""Run the commissioning tests on the actual Isaac Sim stage and capture RTX views."""
import argparse
import json
import math
import os
from pathlib import Path
import sys

BASE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(BASE))


def write(path, data):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(data,indent=2,ensure_ascii=False,allow_nan=False),encoding="utf-8")


def args_from_cli():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--stage",type=Path,default=BASE/"cell.usda")
    p.add_argument("--out",type=Path)
    p.add_argument("--case",choices=["all","normal","missing","stale","partial_blockage"],default="all")
    p.add_argument("--renders",action="store_true")
    p.add_argument("--film",action="store_true")
    console=p.add_mutually_exclusive_group()
    console.add_argument("--interactive",action="store_true")
    console.add_argument("--exercise-console",action="store_true",
                         help="Press native Kit UI buttons headlessly and run the authorized virtual cycle")
    p.add_argument("--render-only",action="store_true")
    p.add_argument("--width",type=int,default=1440)
    p.add_argument("--height",type=int,default=810)
    args=p.parse_args()
    if args.exercise_console and (args.renders or args.film or args.render_only):
        p.error("--exercise-console runs the operator console without film or render options.")
    default_out=BASE/"evidence"
    if args.exercise_console:
        default_out=default_out/"console-smoke"
    args.out=(args.out or default_out).resolve()
    return args


def read_case(stage, world, name, out):
    from control.cooling import CIRCUITS, CoolingRun, DEFAULT_DURATION
    from scene.cell import SENSORS, sample_scene, update_instruments
    from pxr import Usd
    from process.mechanics import step_physics, solver_substeps
    model=CoolingRun(name)
    # Before t=0, prime the installed sensor prims with the archived historical
    # values. A cached reading remains dated even when the connection drops.
    records={}
    previous=model.evidence()["observations"]
    if previous:
        frame=model.frame()
        for obs in previous:
            frame["circuits"][obs["circuit"]].update({k:obs[k] for k in ("flow_lpm","inlet_c","outlet_c","observed_at","sensor_valid")})
        update_instruments(stage,frame)
        initial=sample_scene(stage)
        for row in previous:
            channel=row["circuit"]
            records[row["id"]]={**row,**initial[channel],"usd_prim":SENSORS[channel]}
    series=[]
    for sec in range(int(DEFAULT_DURATION)+1):
        if sec:
            for i in range(24):
                step_physics(1/24,(sec-1)+i/24)
            frame=model.advance(1)
        else:
            frame=model.frame()
        update_instruments(stage,frame)
        readback=sample_scene(stage)
        series.append({**frame,"circuits":readback})
        for ch in CIRCUITS:
            obs=readback[ch]
            # The current polling time never substitutes for actual acquisition time.
            if obs["observed_at"]==frame["timestamp"] and obs["sensor_valid"]:
                rid=f"{ch}.{sec}"
                records[rid]={"id":rid,"circuit":ch,"sensor":"FT_"+ch,"context":"circulation_test",
                              **obs,"usd_prim":SENSORS[ch]}
    evidence=model.evidence()
    expected={r["id"] for r in evidence["observations"]}
    if expected!=set(records):
        raise RuntimeError("Scene acquisition history diverged from the sensor schedule")
    evidence["observations"]=list(records.values())
    telemetry=stage.GetPrimAtPath("/World/Cooling")
    evidence["chiller_ok"]=telemetry.GetAttribute("telemetry:chillerOK").Get()
    if not telemetry.GetAttribute("telemetry:workOrderComplete").Get():
        evidence["maintenance"]["completed_at"]=None
    evidence["source"]="Isaac Sim USD sensor readback / reduced-order cooling model"
    evidence["stage"]="cell.usda"
    evidence["control_ticks"]=int(DEFAULT_DURATION)*24
    evidence["physics_steps"]=evidence["control_ticks"]*solver_substeps(1/24)
    write(out/name/"telemetry.json",series);write(out/name/"isaac-evidence.json",evidence)
    print("ISAAC_CASE",name,len(records),flush=True)


def capture(stage, app, out, width, height, film):
    import numpy as np
    from PIL import Image
    import omni.replicator.core as rep
    from scene.cell import CAMERAS
    from scene.machine import set_machine_opening
    from pxr import Usd
    dest=out/"renders";dest.mkdir(parents=True,exist_ok=True)
    rep.orchestrator.set_capture_on_play(False)
    for name in CAMERAS:
        rp=rep.create.render_product("/World/Cameras/"+name,(width,height))
        rgb=rep.AnnotatorRegistry.get_annotator("rgb",device="cpu")
        rgb.attach(rp)
        def shoot(path, warm):
            for _ in range(warm):
                rep.orchestrator.step(rt_subframes=3,delta_time=0.0,pause_timeline=True)
            pixels=rgb.get_data()
            if isinstance(pixels,dict): pixels=pixels["data"]
            arr=np.asarray(pixels,dtype=np.uint8)
            if arr.shape[:2]!=(height,width) or arr[:,:,:3].std()<3:
                raise RuntimeError(f"Empty RTX render for {name}: {arr.shape}")
            Image.fromarray(arr[:,:,:3]).save(path)
        shoot(dest/(name+".png"),8)
        print("ISAAC_RENDER",name,flush=True)
        if film and name=="Tooling":
            fd=out/"motion_frames";fd.mkdir(exist_ok=True)
            # Separate, cold maintenance access sequence. No production command.
            for i in range(49):
                v=min(1,max(0,(i-5)/36));v=v*v*(3-2*v)
                set_machine_opening(stage,.46*v,Usd.TimeCode.Default())
                shoot(fd/f"{i:03}.png",2)
            set_machine_opening(stage,.46,Usd.TimeCode.Default())
        rgb.detach(rp);rp.destroy()
        for _ in range(3): app.update()
    import carb
    from isaacsim.core.version import get_version
    write(dest/"provenance.json",{"renderer":"NVIDIA Isaac Sim RTX RayTracedLighting",
          "isaac_version":list(get_version()),"image_size":[width,height],"cameras":list(CAMERAS),
          "renders":"Direct RGB render products, without photographic backplates",
          "renderer_mode":carb.settings.get_settings().get("/rtx/rendermode"),
          "scope":"Cold maintenance inspection. Flow and temperature are synthetic sensor values."})


def execute(args,app):
    import omni.usd
    from pxr import Usd,UsdGeom
    from isaacsim.core.api import World
    from scene.machine import set_machine_opening
    from control.cooling import SCENARIOS
    from process.mechanics import solver_substeps
    import omni.timeline
    ctx=omni.usd.get_context()
    if not ctx.open_stage(str(args.stage.resolve())):
        raise RuntimeError(f"USD stage open failed: {args.stage}")
    for _ in range(12):app.update()
    stage=ctx.get_stage()
    if not stage or not stage.GetPrimAtPath("/World/Machine/FixedDie/Tool"):
        raise RuntimeError("Scene load did not resolve the die references")
    stage.SetEditTarget(stage.GetSessionLayer())
    world=World(stage_units_in_meters=1.,physics_dt=1/24,rendering_dt=1/24,physics_prim_path="/World/Physics")
    world.reset()
    # Verify stroke in world coordinates using actual imported meshes, not a dummy marker.
    meshes=[p for p in stage.Traverse() if p.IsA(UsdGeom.Mesh)]
    samples={}
    for opening in (0.,.23,.46):
        set_machine_opening(stage,opening,Usd.TimeCode.Default())
        app.update()
        cache=UsdGeom.BBoxCache(Usd.TimeCode.Default(),["default","render"])
        samples[str(opening)]={}
        for side,path in [("moving","/World/Machine/MovingAssembly/MovingDie/Tool"),("fixed","/World/Machine/FixedDie/Tool")]:
            box=cache.ComputeWorldBound(stage.GetPrimAtPath(path)).ComputeAlignedRange()
            samples[str(opening)][side]=[list(box.GetMin()),list(box.GetMax())]
    dx=samples["0.46"]["moving"][0][0]-samples["0.0"]["moving"][0][0]
    if not math.isclose(dx,-.46,abs_tol=1e-5) or samples["0.46"]["fixed"]!=samples["0.0"]["fixed"]:
        raise RuntimeError("Unexpected mold translation")
    write(args.out/"isaac-stage.json",{"stage":args.stage.name,"meshes":len(meshes),"travel_m":abs(dx),"poses":samples,
           "engine":"NVIDIA Isaac Sim","control_step_s":1/24,"physics_step_s":1/(24*solver_substeps(1/24))})
    if not args.render_only and not (args.interactive or args.exercise_console):
        for name in SCENARIOS if args.case=="all" else (args.case,):
            read_case(stage,world,name,args.out)
    if args.renders or args.film:
        capture(stage,app,args.out,args.width,args.height,args.film)
    if args.interactive or args.exercise_console:
        from operator_panel import interactive
        case,report=interactive(app,stage,world,args.out,read_case,exercise=args.exercise_console)
        if case:
            from production_run import solve,record,inspect_playback
            from process.cycle import authorize
            from types import SimpleNamespace
            live=args.out/"live"
            permission=authorize(live/case,True)
            if permission is None:raise RuntimeError("Production simulation is inhibited.")
            world.stop();World.clear_instance()
            if args.exercise_console:
                import omni.kit.app
                from omni.kit.viewport.utility import get_active_viewport
                displayed=[]
                def observe_viewport(_event):
                    viewport=get_active_viewport()
                    if viewport and viewport.camera_path:
                        displayed.append(str(viewport.camera_path))
                callback=omni.kit.app.get_app().get_update_event_stream().create_subscription_to_pop(
                    observe_viewport,name="HPDC console smoke camera observer")
            try:
                rows=solve(app,SimpleNamespace(out=live,hz=120,show=True,
                                                reuse_stage=args.exercise_console),permission)
            finally:
                if args.exercise_console:
                    observe_viewport(None)
                    callback.unsubscribe()
            if args.exercise_console:
                audit=json.loads((live/"production"/"physics-check.json").read_text(encoding="utf-8"))
                if not audit["passed"] or rows[-1]["phase"]!="complete":
                    raise RuntimeError("Authorized console simulation did not complete its physical checks.")
                cameras=[path for i,path in enumerate(displayed) if i==0 or path!=displayed[i-1]]
                expected={"/World/Cameras/"+name for name in ("Hall","Press","Pour","Operator","Tooling","Catch")}
                if not expected.issubset(displayed):
                    raise RuntimeError(f"Live cycle omitted expected camera views: {cameras}")
                report.update({"passed":True,"confirmed_case":case,"physics_ticks":len(rows),
                               "final_phase":rows[-1]["phase"],"physics_audit":"live/production/physics-check.json",
                               "viewport_updates":len(displayed),"observed_cycle_cameras":cameras,
                               "scope":"Headless operator button callbacks and simulated casting cycle",
                               "physical_hardware_commands":0})
                write(args.out/"console-smoke.json",report)
                print("CONSOLE_SMOKE_PASSED",len(report["reviews"]),len(rows),flush=True)
            else:
                inspect_playback(app,record(rows,120,live))
    print("ISAAC_RUN_COMPLETE",flush=True)


if __name__=="__main__":
    cli=args_from_cli()
    # Kit forwards Python arguments to its own argument parser unless cleared.
    sys.argv=sys.argv[:1]
    from isaacsim import SimulationApp
    config={"headless":not cli.interactive,"width":cli.width,"height":cli.height,"multi_gpu":False,
            "renderer":"RayTracedLighting","extra_args":["--/app/extensions/registryEnabled=false",
            "--/app/vulkan=false","--/rtx/post/dlss/execMode=2","--/crashreporter/enabled=false"]}
    if cli.exercise_console:
        config["hide_ui"]=False
    app=SimulationApp(config)
    try:
        execute(cli,app)
    except BaseException:
        import traceback
        traceback.print_exc()
        sys.stderr.flush();sys.stdout.flush()
        os._exit(1)
    app.close()
