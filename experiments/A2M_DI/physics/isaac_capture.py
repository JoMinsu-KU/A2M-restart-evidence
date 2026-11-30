"""Run a bank of physical workholding tests on a fresh Isaac 4.5 stage per fork."""
import argparse
import math
from pathlib import Path
import sys
import traceback

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
from config import FORKS, PHASES, ROOT, SPLITS, force_n, parameters, save, stage_phase

PROFILES=("fit","miss","irrelevant","other_fit")


def collision(stage,path,center,extent):
    from pxr import UsdGeom, UsdPhysics, PhysxSchema
    shape=UsdGeom.Cube.Define(stage,path)
    shape.CreateSizeAttr(1.)
    shape.AddTranslateOp().Set(center)
    shape.AddScaleOp().Set(extent)
    UsdPhysics.CollisionAPI.Apply(shape.GetPrim())
    px=PhysxSchema.PhysxCollisionAPI.Apply(shape.GetPrim())
    px.CreateContactOffsetAttr(.00009)
    px.CreateRestOffsetAttr(0.)
    return shape


def author(path,split,indices,hz,commissioned=False,selections=None):
    from pxr import Gf,Sdf,Usd,UsdGeom,UsdPhysics,PhysxSchema
    stage=Usd.Stage.CreateNew(str(path)) if not path.exists() else Usd.Stage.Open(str(path))
    if stage.GetPrimAtPath("/World"):
        stage.RemovePrim("/World")
    prim=UsdGeom.Xform.Define(stage,"/World")
    stage.SetDefaultPrim(prim.GetPrim())
    UsdGeom.SetStageMetersPerUnit(stage,1.)
    UsdGeom.SetStageUpAxis(stage,"Z")
    scene=UsdPhysics.Scene.Define(stage,"/World/Physics")
    scene.CreateGravityDirectionAttr((0.,0.,-1.))
    scene.CreateGravityMagnitudeAttr(9.81)
    PhysxSchema.PhysxSceneAPI.Apply(scene.GetPrim()).CreateTimeStepsPerSecondAttr(hz)
    layouts={}
    setup=((i,PROFILES) for i in indices) if selections is None else ((i,(profile,)) for i,profile in selections)
    for index,profiles in setup:
        p=parameters(split,"F3",index)
        axis=1 if p["ood"] else 0
        perp=1-axis
        for profile in profiles:
            lane="/World/L"+str(len(layouts)).zfill(3)
            UsdGeom.Xform.Define(stage,lane)
            origin=[0.,0.,.1]
            origin[perp]=len(layouts)*.3
            if p["ood"]: origin[axis]=.01 * (index%3)
            body=UsdGeom.Xform.Define(stage,lane+"/Coupon")
            body.AddTranslateOp().Set(tuple(origin))
            body.AddOrientOp().Set(Gf.Quatf(1.))
            rb=body.GetPrim()
            UsdPhysics.RigidBodyAPI.Apply(rb).CreateRigidBodyEnabledAttr(True)
            UsdPhysics.MassAPI.Apply(rb).CreateMassAttr(p["mass"])
            dynamic=PhysxSchema.PhysxRigidBodyAPI.Apply(rb)
            dynamic.CreateSolverPositionIterationCountAttr(20)
            dynamic.CreateSolverVelocityIterationCountAttr(10)
            dynamic.CreateSleepThresholdAttr(0.)
            PhysxSchema.PhysxContactReportAPI.Apply(rb).CreateThresholdAttr(0.)
            collision(stage,lane+"/Coupon/Solid",(0.,0.,0.),(.025,.025,.025))
            guide=UsdPhysics.PrismaticJoint.Define(stage,lane+"/LinearGuide")
            guide.CreateBody1Rel().SetTargets([lane+"/Coupon"])
            guide.CreateAxisAttr("Y" if axis else "X")
            guide.CreateLocalPos0Attr(Gf.Vec3f(*origin))
            guide.CreateLocalPos1Attr((0.,0.,0.))
            guide.CreateLowerLimitAttr(-.03)
            guide.CreateUpperLimitAttr(.04)
            # Shadowed locator deliberately misses the coupon's contact plane.
            # The passive locator and parallel guide remain physical even in the miss condition.
            for name,distance,side in (
                    ("Stop",.025+p["gap_mm"]*.001,.065 if profile=="miss" and not commissioned else 0.),
                    ("SecondStop",.025+p["gap_mm"]*.001+.00015 if profile=="other_fit" else .080,
                     0. if p["ood"] or profile=="other_fit" else .07),
                    ("Neighbour",.043,.107 if profile=="irrelevant" else .086)):
                extent=[.025,.025,.035]
                if p["ood"] and name in ("Stop","SecondStop"):
                    # Structural holdout: the coupon bridges two physically separate
                    # narrow locator pads on opposite lateral edges for a Y-axis load.
                    # Misalignment shifts the entire paired locator out of the work lane.
                    extent[perp]=.010
                    side=(-.011 if name=="Stop" else .011)+(.065 if profile=="miss" and not commissioned else 0.)
                    distance=.025+p["gap_mm"]*.001
                    if profile=="other_fit" and name=="SecondStop":distance+=.00005
                center=origin.copy()
                center[axis]+=distance
                center[perp]+=side
                collision(stage,lane+"/"+name,tuple(center),tuple(extent))
            layouts[lane]=(p,profile,origin,axis)
    stage.GetRootLayer().Save()
    return layouts


def run_fork(app,scene,layouts,hz,fork,out,prefix=0,dispatch=None):
    import omni.usd
    from isaacsim.core.api import World
    from omni.isaac.dynamic_control import _dynamic_control
    from omni.physx import get_physx_simulation_interface
    from omni.physx.bindings._physx import ContactEventType
    from pxr import PhysicsSchemaTools
    ctx=omni.usd.get_context()
    if not ctx.open_stage(str(scene)): raise RuntimeError("USD stage unavailable")
    for _ in range(3): app.update()
    world=World(stage_units_in_meters=1.,physics_dt=1/hz,rendering_dt=1/30,physics_prim_path="/World/Physics")
    world.reset()
    dc=_dynamic_control.acquire_dynamic_control_interface()
    sim=get_physx_simulation_interface()
    bodies={lane:dc.get_rigid_body(lane+"/Coupon") for lane in layouts}
    if any(handle in (0,_dynamic_control.INVALID_HANDLE) for handle in bodies.values()):
        raise RuntimeError("Missing native PhysX coupon")
    counts={lane:[0,0.] for lane in layouts}
    def contact(headers,data):
        for h in headers:
            if h.type==ContactEventType.CONTACT_LOST: continue
            paths=[str(PhysicsSchemaTools.intToSdfPath(int(a))) for a in (h.actor0,h.actor1)]
            coupon=next((x for x in paths if "/Coupon" in x),None)
            if not coupon or not any("/Stop" in x or "/SecondStop" in x for x in paths): continue
            lane=coupon.split("/Coupon")[0]
            axis=layouts[lane][3]
            counts[lane][0]+=1
            counts[lane][1]+=sum(abs(float(data[i].impulse[axis])) for i in range(
                h.contact_data_offset,h.contact_data_offset+h.num_contact_data))
    subscription=sim.subscribe_contact_report_events(contact)
    records={lane:[] for lane in layouts}
    prefix_records={lane:[] for lane in layouts}
    dt=1/hz
    sample=1
    for i in range(round((PHASES[-1][0]+2*prefix)*hz)):
        phase=stage_phase(i/hz,prefix)
        if dispatch is not None and phase=="ref": phase="reset"
        for lane,(p,profile,origin,axis) in layouts.items():
            body=bodies[lane]
            position=dc.get_rigid_body_pose(body).p
            v=float(dc.get_rigid_body_linear_velocity(body)[axis])
            x=float(position[axis])-origin[axis]
            f=force_n(p,phase,fork!="counterfactual")-p["k"]*x-2*math.sqrt(p["k"]*p["mass"])*v
            vector=[0.,0.,0.]
            vector[axis]=f
            dc.wake_up_rigid_body(body)
            if not dc.apply_body_force(body,tuple(vector),tuple(position),True): raise RuntimeError("Rejected force")
        sim.simulate(dt,i/hz)
        sim.fetch_results()
        t=(i+1)/hz
        if t+1e-10 < sample/100: continue
        for lane,(p,profile,origin,axis) in layouts.items():
            body=bodies[lane]
            x=(float(dc.get_rigid_body_pose(body).p[axis])-origin[axis])*1000
            v=float(dc.get_rigid_body_linear_velocity(body)[axis])*1000
            events,impulse=counts[lane]
            data=[round(x,7),round(v,7),events,round(impulse,9),round(force_n(p,phase,fork!="counterfactual"),6)]
            if prefix and sample<=150+200*prefix: prefix_records[lane].append([sample,round(t,9)]+data)
            if sample>200*prefix: records[lane].append([sample-200*prefix,round(t-2*prefix,9)]+data)
            counts[lane]=[0,0.]
        sample+=1
    for lane,(p,profile,origin,axis) in layouts.items():
        target=out/p["base"]/profile/(fork+".json.gz") if dispatch is None else out/(dispatch[lane]+".json.gz")
        obj={"field":["sample_100hz","actual_s","coupon_mm",
            "velocity_mm_s","coupon_stop_events","coupon_stop_impulse_Ns","applied_external_N"],
            "config":p,"axis":axis,"profile":profile,"physics_hz":hz,"fork":fork,"rows":records[lane],
            "prefix_count":prefix,"canonical_origin_s":2*prefix,"global_prefix_rows":prefix_records[lane]}
        if dispatch is not None:obj["sim_dispatch_intent"]=dispatch[lane]
        save(target,obj)
    subscription=None
    world.stop()
    World.clear_instance()
    ctx.close_stage()
    for _ in range(2): app.update()
    print("F3 saved",out.name,hz,fork,len(records),flush=True)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--split",choices=list(SPLITS),default="dev")
    parser.add_argument("--hz",type=int,nargs="+",default=[240])
    parser.add_argument("--count",type=int,default=None)
    parser.add_argument("--forks",nargs="+",choices=FORKS,default=list(FORKS))
    parser.add_argument("--prefix",type=int,nargs="+",default=[0],choices=range(9))
    args=parser.parse_args()
    sys.argv=sys.argv[:1]
    from isaacsim import SimulationApp
    app=SimulationApp({"headless":True,"multi_gpu":False,"width":320,"height":240,"extra_args":[
        "--/app/vulkan=false","--/app/extensions/registryEnabled=false","--/crashreporter/enabled=false"]})
    try:
        from isaacsim.core.version import get_version
        from itertools import product
        for hz,prefix in product(args.hz,args.prefix):
            dirname=f"hz{hz}" if not prefix else f"hz{hz}_prefix{prefix}"
            out=ROOT/"private"/"F3"/args.split/dirname
            out.mkdir(parents=True,exist_ok=True)
            count=args.count or SPLITS[args.split]
            scene=out/("fixture_"+str(count)+".usda")
            layouts=author(scene,args.split,range(count),hz)
            save(out/"runtime.json",{"isaac":list(get_version()),"hz":hz,"forks":args.forks,"bases":count,
                 "reset":"reopen authored USD; new World and PhysX contact/filter subscribers per fork"})
            if not prefix:
                commissioned=out/("commissioned_"+str(count)+".usda")
                commission_layout=author(commissioned,args.split,range(count),hz,commissioned=True)
                run_fork(app,commissioned,commission_layout,hz,"counterfactual",out/"commissioning")
            for fork in args.forks:
                run_fork(app,scene,layouts,hz,fork,out,prefix)
    except BaseException:
        traceback.print_exc()
        raise
    finally: app.close()


if __name__=="__main__":main()
