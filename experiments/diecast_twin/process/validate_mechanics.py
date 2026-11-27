"""Exercise the mechanically interlocked die, ejection and catcher on actual CPU PhysX."""
import argparse
import gc
import json
import math
import os
from pathlib import Path
import sys
import traceback

BASE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(BASE))


def validate_one(app,hz,source,shot,out):
    import omni.usd
    import omni.timeline
    from isaacsim.core.api import World
    from pxr import Usd
    from process.mechanics import author_mechanics,PressMechanics,InterlockError,DYN,step_physics,solver_substeps
    ctx=omni.usd.get_context()
    if not ctx.open_stage(str(source.resolve())):raise RuntimeError("Cannot open "+str(source))
    for _ in range(8):app.update()
    stage=ctx.get_stage();stage.SetEditTarget(stage.GetSessionLayer())
    cfg=author_mechanics(stage,shot)
    world=World(stage_units_in_meters=1.,physics_dt=1/hz,rendering_dt=1/24,physics_prim_path="/World/Physics")
    world.reset()
    world.set_simulation_dt(physics_dt=1/hz,rendering_dt=1/24)
    for k in range(2):step_physics(1/hz,k/hz)
    press=PressMechanics(stage,1/hz,cfg)
    log=[]; events=[]; tick=2
    def step(phase):
        nonlocal tick
        step_physics(1/hz,tick/hz);tick+=1
        s=press.observe();s.update({"sim_s":tick/hz,"phase":phase})
        log.append(s)
        if tick%max(1,hz//24)==0:press.sync_visuals(s)
        return s
    def until(phase,condition,seconds=3.):
        for _ in range(int(hz*seconds)):
            state=step(phase)
            if condition(state):return state
        raise RuntimeError(phase+" timed out: "+str(log[-1]))
    def expect_denied(name,call):
        try:call()
        except InterlockError as e:
            events.append({"event":name,"reason":str(e)});return
        raise AssertionError(name+" interlock was bypassed")
    expect_denied("inhibit_open_ram",lambda:press.command(plunger_m=.13))
    expect_denied("inhibit_open_cast",press.prepare_cast)
    # Directly corrupting a drive target still leaves the PhysX travel lock active.
    press.drives["Plunger"].GetTargetPositionAttr().Set(-.10)
    for _ in range(max(4,hz//8)):step("hardware_ram_lock")
    assert abs(log[-1]["plunger_m"])<.002,log[-1]
    press.command(plunger_m=0,clamp_m=0)
    until("clamp_close",lambda s:s["clamp_closed"])
    # Solver controls. Apply the same external load to the actual unlatched and
    # latched die. This deliberately bypasses the normal hydraulic controller
    # for the unlatched negative control; the production path cannot request it.
    start_gap=press.observe()["clamp_m"]
    for _ in range(max(4,round(hz*.10))):
        press._axial_force("Clamp",-60_000.,1.35)
        step("unlatched_force_control")
    open_under_load=press.observe()["clamp_m"]-start_gap
    if open_under_load<.003:raise AssertionError(("no unlatched load response",open_under_load))
    until("reclose_after_control",lambda s:abs(s["clamp_m"])<.00045)
    locked_at=press.observe()["clamp_m"]
    locked_deflection=[]
    for _ in range(max(5,round(hz*.12))):
        press.set_process_loads(60_000.,0.)
        locked_deflection.append(abs(step("locked_force_control")["clamp_m"]-locked_at))
    if max(locked_deflection)>.0013:raise AssertionError(("lock did not hold",locked_deflection))
    expect_denied("inhibit_open_under_pressure",lambda:press.command(clamp_m=.46))
    expect_denied("inhibit_overload",lambda:press.set_process_loads(cfg.clamp_capacity_n+1.,0.))
    press.set_process_loads(0.,0.)
    expect_denied("inhibit_closed_ejector",lambda:press.command(ejector_m=.050))
    press.drives["Ejector"].GetTargetPositionAttr().Set(.060)
    for _ in range(max(6,hz//6)):
        step_physics(1/hz,tick/hz);tick+=1
    assert abs(press.observe()["ejector_m"])<.002
    press.command(ejector_m=0,plunger_m=.124)
    until("shot_forward",lambda s:abs(s["plunger_m"]-.124)<.0008)
    # Under an uncompensated 20 kN simulated metal reaction the ram retreats.
    # Then deliver the identical reaction with the limited hydraulic feed-forward.
    # Run through the low-rate implicit servo transient before estimating the
    # steady displacement under F. Preserve the individual values for audit.
    ram_trace=[]
    for _ in range(max(12,round(hz*.36))):
        press._axial_force("Plunger",20_000.,1.2225)
        ram_trace.append(step("ram_unassisted_control")["plunger_m"])
    retreat=.124-press.observe()["plunger_m"]
    if retreat<.004:raise AssertionError(("no uncompensated ram response",retreat,ram_trace))
    for _ in range(max(7,round(hz*.18))):
        press.set_process_loads(900_000.,20_000.)
        step("ram_hydraulic_compensation")
    compensated=abs(.124-press.observe()["plunger_m"])
    if compensated>.001:raise AssertionError(("ram compensation",compensated))
    press.set_process_loads(0.,0.)
    expect_denied("inhibit_clamp_with_ram",lambda:press.command(clamp_m=.46))
    press.prepare_cast()
    press.command(plunger_m=0.)
    until("ram_retract",lambda s:abs(s["plunger_m"])<.0006)
    press.command(clamp_m=.46)
    until("open_cast",lambda s:abs(s["clamp_m"]-.46)<.0009)
    expect_denied("do_not_drop_before_ejection",press.release_on_ejection)
    press.command(ejector_m=.064)
    before=until("eject",lambda s:s["ejector_m"]>=cfg.eject_release_m)
    after=press.release_on_ejection()
    assert math.dist(before["part_position_m"],after["part_position_m"])<.00001
    landing=until("release_and_land",lambda s:s["catcher_hit"],3)
    impact=landing["part_position_m"]
    press.command(ejector_m=0)
    last=until("settle",lambda s:s["part_settled"],6)
    for _ in range(hz//3):last=step("tray_rest")
    assert last["part_settled"],last
    assert before["part_position_m"][2]-impact[2]>.30,(before,landing)
    # Ballistic vertical acceleration in the actual unbound actor before first contact.
    # The real sprue reaches 161 mm below the shot reference frame. At impact
    # a CCD response can change velocity one tick before the event is delivered.
    # Fit only airborne samples with >60 mm verified clearance under that hull.
    flights=[f for f in log if f["phase"]=="release_and_land" and not f["catcher_hit"] and
             f["part_position_m"][2] > .777+.161+.060]
    if len(flights)<3:raise AssertionError("No measured flight interval")
    drops=[(b["part_linear_velocity_m_s"][2]-a["part_linear_velocity_m_s"][2])*hz
           for a,b in zip(flights[1:],flights[2:])]
    mean_g=sum(drops)/len(drops)
    doc={"control_hz":hz,"physics_hz":hz*solver_substeps(1/hz),"substeps_per_control_tick":solver_substeps(1/hz),
         "sdk_simulate_dt_s":1/hz/solver_substeps(1/hz),"world_accessor_dt_s":world.get_physics_dt(),"actual_physx":True,"sdk_pose_readback":"omni.isaac.dynamic_control",
         "rigid_bodies":["Frame","Clamp","Plunger","Ejector","Shot","Catcher"],
         "enabled_interlocks":events,"first_contact_s":landing["sim_s"],"mean_free_fall_az":mean_g,
         "mass_from_solid_mesh_kg":stage.GetPrimAtPath(DYN).GetAttribute("model:shotMassKg").Get(),
         "collision_hulls":stage.GetPrimAtPath(DYN).GetAttribute("model:shotCollisionHulls").Get(),
         "release_position_m":after["part_position_m"],"rest_position_m":last["part_position_m"],
         "process_load_probe":{"separating_test_n":60_000.,"unlatched_gap_change_m":open_under_load,
                 "latched_peak_gap_change_m":max(locked_deflection),"ram_test_n":20_000.,
                 "ram_unassisted_retreat_m":retreat,"ram_compensated_error_m":compensated},
         "catcher_contact_count":last["catcher_contact_count"],"part_settled":last["part_settled"],
         "trajectory":log}
    out.mkdir(parents=True,exist_ok=True)
    (out/f"physics_{hz}hz.json").write_text(json.dumps(doc,separators=(",",":"),allow_nan=False),encoding="utf-8")
    assert -10.6<mean_g<-8.8,(mean_g,drops)
    print("PHYSX_MECHANICS_OK",hz,mean_g,last["part_position_m"],flush=True)
    press._subscription=None;world.stop();World.clear_instance()
    del press,stage,world
    ctx.close_stage();gc.collect()
    for _ in range(4):app.update()


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage",type=Path,default=BASE/"cell.usda")
    parser.add_argument("--shot",type=Path,default=BASE/"assets/casting/shot.usdc")
    parser.add_argument("--out",type=Path,default=BASE/"evidence/mechanics")
    parser.add_argument("--hz",type=int,nargs="+",default=[24,120,240])
    args=parser.parse_args();sys.argv=sys.argv[:1]
    from isaacsim import SimulationApp
    app=SimulationApp({"headless":True,"multi_gpu":False,"width":64,"height":64,
                       "extra_args":["--/app/vulkan=false","--/app/extensions/registryEnabled=false",
                                     "--/crashreporter/enabled=false"]})
    try:
        for hz in args.hz:validate_one(app,hz,args.stage,args.shot,args.out)
    except BaseException:
        traceback.print_exc();sys.stdout.flush();sys.stderr.flush();os._exit(1)
    app.close()
