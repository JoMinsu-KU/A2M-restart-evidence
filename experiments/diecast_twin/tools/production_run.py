"""Commission the physical shot, validate it, and save a scrub-able measured USD replay."""
import argparse
import json
import math
import os
from pathlib import Path
import statistics
import sys
import traceback
from hashlib import sha256
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))


def save(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_suffix(path.suffix+".tmp")
    temp.write_text(json.dumps(data,indent=2,allow_nan=False,ensure_ascii=False),encoding="utf-8")
    os.replace(temp,path)


def compose(path,parent):
    from pxr import Usd,UsdGeom
    s=Usd.Stage.CreateNew(str(path))
    relative=Path(os.path.relpath(ROOT/parent,path.parent)).as_posix()
    s.GetRootLayer().subLayerPaths=["./"+relative]
    s.SetDefaultPrim(s.GetPrimAtPath("/World"))
    UsdGeom.SetStageMetersPerUnit(s,1.);UsdGeom.SetStageUpAxis(s,"Z")
    return s


def replay_path(evidence_dir):
    out=Path(evidence_dir).resolve()
    return ROOT/"validated_cycle.usda" if out==ROOT/"evidence" else out/"production/validated_cycle.usda"


def pending_layer(path):
    return path.with_name(f".{path.stem}-{uuid4().hex}.usda")


def make_physics_stage():
    from process.mechanics import author_mechanics
    from process.dosing import add_geometry
    from scene.cell import look
    from pxr import UsdGeom
    target=ROOT/"production_cell.usda"
    pending=pending_layer(target)
    stage=compose(pending,"cell.usda")
    author_mechanics(stage,ROOT/"assets/casting/shot.usdc")
    add_geometry(stage)
    cameras={
        "Pour":((1.94,-1.60,2.28),(.78,.16,1.58),48),
        "Press":((-1.41,-2.66,2.0),(-.12,0,1.34),41),
        "EjectFace":((-.038,-.47,1.49),(-.42,-.015,1.32),28),
        "Ram":((1.92,-1.73,1.68),(1.07,-.01,1.25),54),
        "Catch":((.004,-.55,1.27),(-.40,-.025,1.02),26),
        "Tray":((-.16,-.305,1.10),(-.50,-.005,.830),28),
        "Hall":((4.2,-8.4,3.36),(.0,.55,1.4),31)}
    for name,(eye,focus,lens) in cameras.items():
        c=UsdGeom.Camera.Define(stage,"/World/Cameras/"+name)
        c.CreateHorizontalApertureAttr(36);c.CreateVerticalApertureAttr(20.25)
        c.CreateFocalLengthAttr(lens);c.CreateClippingRangeAttr((.018,130.));look(c.GetPrim(),eye,focus)
    stage.GetRootLayer().Save()
    os.replace(pending,target)


def audit(rows,model,cycle):
    phase={r["phase"] for r in rows}
    needed={"close_guard","clamp","meter_charge","slow_shot","fast_shot","hold_pressure",
            "open_die","eject","catch","retract_ejector","complete"}
    released=[r for r in rows if r["mechanical"]["part_released"]]
    impact=next((r for r in released if r["mechanical"]["catcher_hit"]),None)
    free=[r for r in released if impact and r["t"]<impact["t"] and r["mechanical"]["part_linear_velocity_m_s"][2]<-.1]
    gz=[(b["mechanical"]["part_linear_velocity_m_s"][2]-a["mechanical"]["part_linear_velocity_m_s"][2])/(b["t"]-a["t"]) for a,b in zip(free,free[1:])]
    med=statistics.median(gz) if gz else None
    th=[r["thermal"] for r in rows]
    packed=max(th,key=lambda x:x["cavity_pressure_pa"])
    info={
        "virtual_time_s":rows[-1]["t"],"physics_hz":round(1/cycle.dt),"logged_steps":len(rows),
        "observed_phases":[i["to"] for i in cycle.transitions],"cast_volume_cm3":model.cavity_m3*1e6,
        "runner_volume_cm3":model.runner_m3*1e6,"charge_kg":model.charge_kg,
        "peak_cavity_pressure_mpa":packed["cavity_pressure_pa"]/1e6,
        "peak_separating_force_kn":max(v["separating_force_n"] for v in th)/1000,
        "max_mass_residual_kg":max(abs(v["mass_balance_residual_kg"]) for v in th),
        "max_heat_balance_residual_j":max(abs(v["thermal_balance_residual_j"]) for v in th),
        "free_fall_med_accel_m_s2":med,"first_catcher_contact_s":impact["t"] if impact else None,
        "released_s":released[0]["t"] if released else None,
        "fall_to_contact_m":released[0]["mechanical"]["part_position_m"][2]-impact["mechanical"]["part_position_m"][2] if impact else None,
        "max_ejector_stroke_m":max(r["mechanical"]["ejector_m"] for r in rows),
        "peak_solver_die_separating_force_n":max(r["mechanical"]["applied_separating_n"] for r in rows),
        "peak_solver_ram_reaction_n":max(r["mechanical"]["applied_ram_resistance_n"] for r in rows),
        "toggle_locked_under_load":any(r["mechanical"]["toggle_locked"] and r["mechanical"]["applied_separating_n"]>1000. for r in rows),
        "coldest_metal_before_open_c":next((r["thermal"]["metal_temp_c"] for r in rows if r["phase"]=="open_die"),None),
        "settled_on_catcher":any(r["mechanical"]["part_settled"] for r in released),
        "complete":needed.issubset(phase) and cycle.phase=="complete",
        "full_cavity":max(v["fill_fraction"] for v in th)>.999,
        "solid_before_open":all(r["thermal"]["solid_fraction"]>=model.th["eject_solid_fraction"] for r in rows if r["phase"]=="open_die"),
    }
    checks=[info["complete"],info["full_cavity"],info["solid_before_open"],info["settled_on_catcher"],
            med is not None and -10.6<med< -9.0,info["fall_to_contact_m"] is not None and info["fall_to_contact_m"]>.12,
            info["max_mass_residual_kg"]<1e-7,info["max_heat_balance_residual_j"]<.01,info["peak_cavity_pressure_mpa"]>1.,
            info["toggle_locked_under_load"],info["peak_solver_ram_reaction_n"]>1000.]
    info["passed"]=all(checks)
    return info


def solve(app,args,permission):
    import omni.usd
    from pxr import Usd
    from isaacsim.core.api import World
    from pxr import PhysxSchema
    from process.mechanics import PressMechanics,step_physics
    from process.shot_model import ShotCycle
    from process.cycle import Cycle
    from process.dosing import Dose
    data=args.out/"production"
    if not getattr(args,"reuse_stage",False):
        make_physics_stage()
    context=omni.usd.get_context()
    if not context.open_stage(str(ROOT/"production_cell.usda")): raise RuntimeError("Unable to load press")
    for _ in range(8):app.update()
    stage=context.get_stage();stage.SetEditTarget(stage.GetSessionLayer())
    dt=1./args.hz
    PhysxSchema.PhysxSceneAPI.Apply(stage.GetPrimAtPath("/World/Physics")).CreateTimeStepsPerSecondAttr(args.hz)
    world=World(stage_units_in_meters=1.,physics_dt=dt,rendering_dt=1/24,physics_prim_path="/World/Physics")
    world.reset()
    world.set_simulation_dt(physics_dt=dt,rendering_dt=1/24)
    # The legacy World service can retain a 60-Hz clock for an existing scene.
    # Submit each step to PhysX explicitly and validate it by measured free fall.
    for i in range(8):step_physics(dt,i*dt)
    if args.show:
        from omni.kit.viewport.utility import get_active_viewport
        get_active_viewport().set_active_camera("/World/Cameras/Hall")
    mech=PressMechanics(stage,dt);model=ShotCycle()
    cycle=Cycle(mech,model,Dose(model.charge_m3),permission,model.pack_command_m,dt)
    rows=[];steps=0
    try:
        while True:
            old=cycle.phase;cycle.control()
            prev=cycle.previous or {}
            pressure=prev.get("cavity_pressure_pa",0.)
            mech.set_process_loads(prev.get("separating_force_n",0.),pressure*model.bore_area_m2)
            step_physics(dt,(steps+8)*dt)
            state=cycle.observe()
            rows.append(state);steps+=1
            if args.show and steps%max(1,args.hz//30)==0:
                from process.dosing import display
                mech.sync_visuals(state["mechanical"])
                display(stage,cycle.dose.door,cycle.dose.rate)
                world.render()
            if old!=cycle.phase:
                print("PHYSX_PHASE",round(cycle.t,3),cycle.phase,"gap",round(state["mechanical"]["clamp_m"],4),flush=True)
                if args.show:
                    scene_cam={"clamp":"Press","meter_charge":"Pour","slow_shot":"Operator","hold_pressure":"Press",
                               "open_die":"Tooling","eject":"Catch","complete":"Hall"}.get(cycle.phase)
                    if scene_cam:get_active_viewport().set_active_camera("/World/Cameras/"+scene_cam)
            if cycle.phase=="complete":break
    except Exception as error:
        save(data/"fault.json",{"error":str(error),"phase":cycle.phase,"transitions":cycle.transitions,"last":rows[-4:]})
        raise
    summary=audit(rows,model,cycle)
    summary["authorization"]=permission
    save(data/"physics-check.json",summary)
    if not summary["passed"]:raise RuntimeError(f"Physical checks failed: {summary}")
    # Discard the diagnostic from a prior failed attempt only after this run passes.
    (data/"fault.json").unlink(missing_ok=True)
    save(data/"physics-trace.json",{"source":"NVIDIA Isaac Sim rigid-body solver and coupled lumped shot model",
         "dt":dt,"transitions":cycle.transitions,"rows":rows})
    print("PHYSX_CYCLE_VERIFIED",summary,flush=True)
    world.stop()
    return rows


def inspect_playback(app,replay=ROOT/"validated_cycle.usda"):
    import omni.usd,omni.ui as ui,omni.timeline
    from omni.kit.viewport.utility import get_active_viewport
    ctx=omni.usd.get_context()
    if not ctx.open_stage(str(replay)):raise RuntimeError("Cannot open replay")
    for _ in range(8):app.update()
    viewport=get_active_viewport();viewport.set_active_camera("/World/Cameras/Hall")
    clock=omni.timeline.get_timeline_interface();clock.set_looping(True);clock.play()
    panel=ui.Window("HPDC  |  Measured cycle playback",width=520,height=185)
    with panel.frame:
        with ui.VStack(spacing=5):
            ui.Label("Measured clamp, plunger, ejector and casting poses")
            for camera_row in (("Hall","Press","Pour","Ram","Section"),("Tooling","EjectFace","Catch","Tray")):
                with ui.HStack():
                    for n in camera_row:
                        ui.Button(n,clicked_fn=lambda name=n:viewport.set_active_camera("/World/Cameras/"+name))
            with ui.HStack():
                ui.Button("Play",clicked_fn=clock.play);ui.Button("Pause",clicked_fn=clock.pause)
                ui.Button("First frame",clicked_fn=lambda:clock.set_current_time(0.))
    while app.is_running():app.update()


def record(rows,hz,out=ROOT/"evidence"):
    from pxr import Sdf,Usd
    from process.ejector_geometry import VisualPose
    from process.mechanics import DYN
    from process.dosing import display
    from process.section_view import author,Section
    from scene.cell import attr
    import subprocess
    normal=Path.home()/"anaconda3/python.exe"
    interpreter=os.environ.get("DIECAST_ANALYSIS_PYTHON",str(normal) if normal.exists() else sys.executable)
    folder=Path(out)/"production"
    subprocess.run([interpreter,"-E","-m","process.cavity_flow","--trace",str(folder/"physics-trace.json"),
                    "--out",str(folder/"cavity-flow.npz"),"--compare"],cwd=ROOT,check=True)
    hydraulic=json.loads((folder/"cavity-flow.json").read_text(encoding="utf-8"))
    if hydraulic["max_volume_balance_error_m3"]>1.e-11 or not hydraulic["all_markers_wet"]:
        raise RuntimeError("Hydraulic front failed the CAD-volume audit")
    target=replay_path(out)
    pending=pending_layer(target)
    s=compose(pending,"production_cell.usda")
    digest=sha256((folder/"physics-trace.json").read_bytes()).hexdigest()
    if hydraulic["input_sha256"]["physics-trace.json"]!=digest:
        raise RuntimeError("Hydraulic samples and the measured shot refer to different traces")
    s.GetRootLayer().customLayerData={"physicsTraceSHA256":digest}
    # Recorded visual playback. The separate live stage retains the active joints.
    s.OverridePrim(DYN).SetActive(False)
    author(s,ROOT/"assets/casting/fill_samples.npz",folder/"cavity-flow.npz",hz)
    section=Section(s);view=VisualPose(s)
    root=s.GetPrimAtPath("/World/CastingProcess")
    for i,row in enumerate(rows):
        th=row["thermal"]
        # Keep all rapid injection/ejection samples. Continuous slow cooling
        # requires only 24 poses/s for inspection and export.
        if i%max(1,hz//24) and row["phase"] not in {"fast_shot","catch","eject"} and i<len(rows)-1:continue
        frame=row["t"]*hz
        view.apply(row["mechanical"],frame)
        display(s,row["dosing"]["guard_position_m"],row["dosing"]["flow_m3_s"],Usd.TimeCode(frame))
        section.apply(th,Usd.TimeCode(frame))
        for key,name in [("cavity_pressure_pa","cavityPressurePa"),("solid_fraction","solidFraction"),("metal_temp_c","metalTemperatureC"),("fill_fraction","cavityFraction")]:
            attr(root,"process:"+name,Sdf.ValueTypeNames.Double,th[key],Usd.TimeCode(frame))
        attr(root,"process:phase",Sdf.ValueTypeNames.String,row["phase"],Usd.TimeCode(frame))
    s.SetStartTimeCode(rows[0]["t"]*hz);s.SetEndTimeCode(rows[-1]["t"]*hz)
    s.SetTimeCodesPerSecond(hz);s.SetFramesPerSecond(24)
    s.GetRootLayer().Save()
    os.replace(pending,target)
    return target


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path,default=ROOT/"evidence")
    parser.add_argument("--case",default="normal")
    parser.add_argument("--confirm-virtual-shot",action="store_true")
    parser.add_argument("--hz",type=int,choices=[120,240],default=120)
    parser.add_argument("--replay-only",action="store_true")
    parser.add_argument("--show",action="store_true",help="Display the live solver and the physical equipment during the shot")
    args=parser.parse_args();args.out=args.out.resolve();sys.argv=sys.argv[:1]
    from process.cycle import authorize
    permission=authorize(args.out/args.case,args.confirm_virtual_shot)
    if permission is None:
        print("INHIBITED: this local simulated cycle requires confirmed supported evidence.");sys.exit(2)
    from isaacsim import SimulationApp
    app=SimulationApp({"headless":not args.show,"width":1280 if args.show else 640,"height":720 if args.show else 360,"multi_gpu":False,"extra_args":[
        "--/app/vulkan=false","--/app/extensions/registryEnabled=false","--/crashreporter/enabled=false"]})
    try:
        if args.replay_only:
            data=json.loads((args.out/"production/physics-trace.json").read_text(encoding="utf-8"))
            rows=data["rows"];args.hz=round(1/data["dt"])
        else:rows=solve(app,args,permission)
        replay=record(rows,args.hz,args.out)
        print("PHYSICS_PLAYBACK_READY",flush=True)
        if args.show:inspect_playback(app,replay)
    except BaseException:
        traceback.print_exc();sys.stderr.flush();sys.stdout.flush();os._exit(1)
    app.close()
