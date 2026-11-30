"""PhysX constrained press and free-ejected shot for the educational HPDC cell.

Drive masses, gains, forces, friction and ejector retention stroke are engineering
assumptions. They are exposed here for sensitivity runs; no certified press load or
cycle rating is inferred from the supplier's mold CAD.
"""
from dataclasses import dataclass
from pathlib import Path
import math

import numpy as np
from pxr import Gf, Sdf, Usd, UsdGeom, UsdPhysics, UsdShade

from process.ejector_geometry import PAN_CENTER,PAN_SIZE,VisualPose,apply_pose,author_visuals

BASE=Path(__file__).resolve().parents[1]
DYN="/World/PressDynamics"
AXIS_Z=1.35
_sdk_time=0.
_applied_for_step=[]


def solver_substeps(dt):
    # The assumed 48 kg / 1.4 MN/m shot servo has a ~27 Hz natural frequency.
    # A single 24 Hz solve grossly understates its static load displacement.
    # Display/control ticks can stay at 24 Hz while the stiff contact solve runs
    # at 120 Hz or better. At 120 and 240 Hz this leaves one SDK solve per tick.
    return max(1,math.ceil(float(dt)*120.-1e-8))


@dataclass(frozen=True)
class MechanicsConfig:
    initial_open_m: float=.46
    max_open_m: float=.50
    plunger_max_m: float=.42
    ejector_max_m: float=.080
    eject_release_m: float=.045
    eject_clearance_m: float=.35
    close_tolerance_m: float=.0015
    clamp_mass_kg: float=820.
    shot_ram_mass_kg: float=48.
    ejector_mass_kg: float=14.
    clamp_capacity_n: float=2_451_662.5
    plunger_force_limit_n: float=150_000.
    eject_force_limit_n: float=8_000.
    clamp_stiffness_n_m: float=2_400_000.
    ram_stiffness_n_m: float=1_400_000.
    eject_stiffness_n_m: float=180_000.
    damping_ratio: float=1.05
    # TGS contact envelope. Joint-target error and invariant checks stay independent.
    contact_offset_m: float=.00065
    rest_offset_m: float=.00005
    aluminium_density_kg_m3: float=2680.


class InterlockError(ValueError):
    pass


def step_physics(dt,elapsed_s):
    """Advance the PhysX SDK by the requested SI interval on the live stage.

    On pre-opened 4.5 stages, World.step can take SimulationManager's fallback
    1/60 s even when the scene's timeStepsPerSecond is explicitly configured.
    This calls the same simulation/fetch interface with the actual prescribed dt.
    """
    from omni.physx import get_physx_simulation_interface
    simulation=get_physx_simulation_interface()
    count=solver_substeps(dt); h=float(dt)/count
    forces=list(_applied_for_step);_applied_for_step.clear()
    for idx in range(count):
        if idx:
            for dc,handle,force,point in forces:
                dc.apply_body_force(handle,force,point,True)
        simulation.simulate(h,float(elapsed_s)+idx*h)
        simulation.fetch_results()
    global _sdk_time
    _sdk_time=float(elapsed_s)+float(dt)


def _xform(stage,path,position):
    body=UsdGeom.Xform.Define(stage,path); body.AddTranslateOp().Set(Gf.Vec3d(*position))
    body.AddOrientOp().Set(Gf.Quatf(1))
    return body


def _rigid(stage,name,position,mass,config,kinematic=False):
    from pxr import PhysxSchema
    body=_xform(stage,DYN+"/"+name,position); prim=body.GetPrim()
    api=UsdPhysics.RigidBodyAPI.Apply(prim); api.CreateRigidBodyEnabledAttr(True)
    api.CreateKinematicEnabledAttr(kinematic)
    inert=UsdPhysics.MassAPI.Apply(prim)
    inert.CreateMassAttr(mass)
    ext=PhysxSchema.PhysxRigidBodyAPI.Apply(prim)
    ext.CreateSolverPositionIterationCountAttr(32); ext.CreateSolverVelocityIterationCountAttr(4)
    ext.CreateLinearDampingAttr(.04); ext.CreateAngularDampingAttr(.12)
    if not kinematic:ext.CreateEnableCCDAttr(True)
    return prim


def _shape(prim,config,material):
    from pxr import PhysxSchema
    UsdPhysics.CollisionAPI.Apply(prim)
    px=PhysxSchema.PhysxCollisionAPI.Apply(prim)
    px.CreateContactOffsetAttr(config.contact_offset_m);px.CreateRestOffsetAttr(config.rest_offset_m)
    UsdShade.MaterialBindingAPI.Apply(prim).Bind(material,materialPurpose="physics")
    im=UsdGeom.Imageable(prim); im.CreatePurposeAttr().Set(UsdGeom.Tokens.guide)
    im.CreateVisibilityAttr().Set(UsdGeom.Tokens.invisible)


def _box(stage,path,center,dimensions,config,material):
    cube=UsdGeom.Cube.Define(stage,path);cube.CreateSizeAttr(1.)
    cube.AddTranslateOp().Set(Gf.Vec3d(*center));cube.AddScaleOp().Set(Gf.Vec3f(*dimensions))
    _shape(cube.GetPrim(),config,material)
    return cube.GetPrim()


def _joint(stage,name,parent,child,world_origin,limits,mass,stiff,force,target,config):
    j=UsdPhysics.PrismaticJoint.Define(stage,DYN+"/Joints/"+name)
    if parent:
        j.CreateBody0Rel().SetTargets([DYN+"/"+parent])
    j.CreateBody1Rel().SetTargets([DYN+"/"+child])
    j.CreateAxisAttr(UsdPhysics.Tokens.x)
    j.CreateLocalPos0Attr(Gf.Vec3f(*(world_origin if not parent else (0,0,0))))
    j.CreateLocalPos1Attr(Gf.Vec3f(0))
    j.CreateCollisionEnabledAttr(False)
    j.CreateLowerLimitAttr(limits[0]); j.CreateUpperLimitAttr(limits[1])
    drive=UsdPhysics.DriveAPI.Apply(j.GetPrim(),UsdPhysics.Tokens.linear)
    drive.CreateTypeAttr(UsdPhysics.Tokens.force)
    drive.CreateStiffnessAttr(stiff)
    drive.CreateDampingAttr(2.*config.damping_ratio*math.sqrt(mass*stiff))
    drive.CreateMaxForceAttr(force); drive.CreateTargetPositionAttr(target)
    return j


def _cast_collision(stage,source_file,config,material):
    """One convex collision hull per actual CAD product / runner mesh, in shot coordinates."""
    source=Usd.Stage.Open(str(source_file))
    if not source:
        raise FileNotFoundError(source_file)
    cache=UsdGeom.XformCache()
    total_volume=0.; number=0
    for identity in ("Casting","Runner"):
        root=source.GetPrimAtPath("/Shot/"+identity)
        if not root: continue
        for p in Usd.PrimRange(root):
            if not p.IsA(UsdGeom.Mesh): continue
            mesh=UsdGeom.Mesh(p); verts=np.asarray(mesh.GetPointsAttr().Get(),dtype=float)
            if len(verts)<4: continue
            transform=np.array(cache.GetLocalToWorldTransform(p))
            xyz=verts@transform[:3,:3]+transform[3,:3]
            counts=list(mesh.GetFaceVertexCountsAttr().Get()); indices=list(mesh.GetFaceVertexIndicesAttr().Get())
            if counts and min(counts)==3 and max(counts)==3:
                tri=xyz[np.asarray(indices).reshape(-1,3)]
                total_volume+=abs(np.einsum('ij,ij->i',tri[:,0],np.cross(tri[:,1],tri[:,2])).sum())/6.
            hull=UsdGeom.Mesh.Define(stage,DYN+"/Shot/Hull"+str(number))
            hull.CreatePointsAttr(xyz.astype(np.float32).tolist())
            hull.CreateFaceVertexCountsAttr(counts); hull.CreateFaceVertexIndicesAttr(indices)
            hull.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)
            _shape(hull.GetPrim(),config,material)
            UsdPhysics.MeshCollisionAPI.Apply(hull.GetPrim()).CreateApproximationAttr(UsdPhysics.Tokens.convexHull)
            number+=1
    if number==0 or not .000001<total_volume<.003:
        raise ValueError(f"Invalid shot CAD hulls/volume: {number}, {total_volume}")
    return total_volume*config.aluminium_density_kg_m3,number


def _exclude(a,b):
    UsdPhysics.FilteredPairsAPI.Apply(a).CreateFilteredPairsRel().AddTarget(b.GetPath())


def author_mechanics(stage,cast_source=None,config=None):
    """Call before world.reset() on the same USD stage as the imported mold."""
    from pxr import PhysxSchema
    c=config or MechanicsConfig(); source=Path(cast_source or BASE/"assets/casting/shot.usdc").resolve()
    if not source.is_file(): raise FileNotFoundError(source)
    if stage.GetPrimAtPath(DYN): raise RuntimeError("Press dynamics already exist")
    root=UsdGeom.Xform.Define(stage,DYN).GetPrim()
    for key,val in vars(c).items(): root.CreateAttribute("model:"+key,Sdf.ValueTypeNames.Double,True).Set(val)
    phys=PhysxSchema.PhysxSceneAPI.Apply(stage.GetPrimAtPath("/World/Physics"))
    phys.CreateEnableCCDAttr(True)
    material=UsdShade.Material.Define(stage,DYN+"/ContactMaterial")
    sm=UsdPhysics.MaterialAPI.Apply(material.GetPrim())
    sm.CreateStaticFrictionAttr(.47);sm.CreateDynamicFrictionAttr(.36);sm.CreateRestitutionAttr(.035)
    base=_rigid(stage,"Frame",(0,0,AXIS_Z),4000.,c,True)
    clamp=_rigid(stage,"Clamp",(-c.initial_open_m,0,AXIS_Z),c.clamp_mass_kg,c)
    ram=_rigid(stage,"Plunger",(0,0,AXIS_Z),c.shot_ram_mass_kg,c)
    ejector=_rigid(stage,"Ejector",(-c.initial_open_m,0,AXIS_Z),c.ejector_mass_kg,c)
    shot=_rigid(stage,"Shot",(-c.initial_open_m,0,AXIS_Z),.33,c)
    fixed_sides=[("upper",0,.229,.70,.084),("lower",0,-.229,.70,.084),
                 ("near",-.30,0,.094,.365),("back",.30,0,.094,.365)]
    # Open annular proxy segments leave the real cavity, runner and ejector pins
    # free. Close-joint contact occurs at the steel lands along the parting plane.
    for name,y,z,w,h in fixed_sides:
        _box(stage,DYN+"/Frame/"+name,(.0852,y,z),(.170,w,h),c,material)
        _box(stage,DYN+"/Clamp/"+name,(-.1552,y,z),(.310,w,h),c,material)
    _box(stage,DYN+"/Clamp/Platen",(-.4152,0,0),(.208,1.034,1.016),c,material)
    _box(stage,DYN+"/Frame/FixedPlaten",(.2842,0,0),(.225,1.034,1.016),c,material)
    # Ram runs in the shot sleeve, whose inner bore is omitted from the static
    # contact proxy. A thin carriage pad sets ejector inertia without touching die.
    cyl=UsdGeom.Cylinder.Define(stage,DYN+"/Plunger/Piston")
    cyl.CreateAxisAttr(UsdGeom.Tokens.x);cyl.CreateRadiusAttr(.0295);cyl.CreateHeightAttr(.46)
    cyl.AddTranslateOp().Set((.91,0,-.1275));_shape(cyl.GetPrim(),c,material)
    _box(stage,DYN+"/Ejector/Carriage",(-.212,0,0),(.022,.36,.20),c,material)
    _exclude(ejector,clamp);_exclude(ejector,base);_exclude(ejector,shot);_exclude(ram,base)
    mass,count=_cast_collision(stage,source,c,material)
    UsdPhysics.MassAPI(shot).GetMassAttr().Set(mass)
    root.CreateAttribute("model:shotMassKg",Sdf.ValueTypeNames.Double,True).Set(mass)
    root.CreateAttribute("model:shotCollisionHulls",Sdf.ValueTypeNames.Int,True).Set(count)
    tray=_rigid(stage,"Catcher",(0,0,0),25.,c,True)
    _box(stage,DYN+"/Catcher/Plate",PAN_CENTER,PAN_SIZE,c,material)
    x,y,z=PAN_CENTER;sx,sy,sz=PAN_SIZE
    for suffix,side in (("Near",-1),("Far",1)):
        _box(stage,DYN+"/Catcher/"+suffix,(x,y+side*sy*.5,z+.017),(sx,.011,.035),c,material)
    _box(stage,DYN+"/Catcher/End",(x+sx*.5,y,z+.017),(.014,sy,.036),c,material)
    _box(stage,DYN+"/Catcher/Back",(x-sx*.5,y,z+.017),(.014,sy,.036),c,material)
    _joint(stage,"Clamp",None,"Clamp",(0,0,AXIS_Z),(-c.max_open_m,.002),c.clamp_mass_kg,
           c.clamp_stiffness_n_m,c.clamp_capacity_n,-c.initial_open_m,c)
    _joint(stage,"Plunger",None,"Plunger",(0,0,AXIS_Z),(-.00005,0.),c.shot_ram_mass_kg,
           c.ram_stiffness_n_m,c.plunger_force_limit_n,0.,c)
    _joint(stage,"Ejector","Clamp","Ejector",(0,0,0),(0.,c.ejector_max_m),c.ejector_mass_kg,
           c.eject_stiffness_n_m,c.eject_force_limit_n,0.,c)
    weld=UsdPhysics.FixedJoint.Define(stage,DYN+"/Joints/Retention")
    weld.CreateBody0Rel().SetTargets([ejector.GetPath()]);weld.CreateBody1Rel().SetTargets([shot.GetPath()])
    weld.CreateLocalPos0Attr(Gf.Vec3f(0));weld.CreateLocalPos1Attr(Gf.Vec3f(0))
    weld.CreateJointEnabledAttr(True)
    # The servo traverses the platen; the over-centre toggle carries filling and
    # intensification load only after closure. The reaction goes to the fixed frame.
    toggle=UsdPhysics.FixedJoint.Define(stage,DYN+"/Joints/ToggleLock")
    toggle.CreateBody0Rel().SetTargets([base.GetPath()]);toggle.CreateBody1Rel().SetTargets([clamp.GetPath()])
    toggle.CreateLocalPos0Attr(Gf.Vec3f(0));toggle.CreateLocalPos1Attr(Gf.Vec3f(0))
    toggle.CreateBreakForceAttr(c.clamp_capacity_n)
    toggle.CreateJointEnabledAttr(False)
    for b in (shot,clamp):
        PhysxSchema.PhysxContactReportAPI.Apply(b).CreateThresholdAttr(0.)
    author_visuals(stage,source)
    return c


class PressMechanics:
    """Read actual SDK rigid-body poses. Draw calls never modify those poses."""
    def __init__(self,stage,physics_dt=1/120,config=None):
        from omni.isaac.dynamic_control import _dynamic_control
        from omni.physx import get_physx_simulation_interface
        self.stage=stage; self.dt=float(physics_dt)
        root=stage.GetPrimAtPath(DYN)
        self.c=config or MechanicsConfig(**{k:root.GetAttribute("model:"+k).Get() for k in vars(MechanicsConfig())})
        self.dc=_dynamic_control.acquire_dynamic_control_interface()
        self.bodies={k:self.dc.get_rigid_body(DYN+"/"+k) for k in ("Clamp","Plunger","Ejector","Shot")}
        if not all(self.bodies.values()):
            raise RuntimeError("PhysX actors unavailable. Call world.reset()/play and step physics before creating PressMechanics.")
        self.joints={k:UsdPhysics.PrismaticJoint.Get(stage,DYN+"/Joints/"+k) for k in ("Clamp","Plunger","Ejector")}
        self.drives={k:UsdPhysics.DriveAPI.Get(v.GetPrim(),"linear") for k,v in self.joints.items()}
        self.weld=UsdPhysics.FixedJoint.Get(stage,DYN+"/Joints/Retention")
        self.toggle=UsdPhysics.FixedJoint.Get(stage,DYN+"/Joints/ToggleLock")
        self.separating=0.;self.resistance=0.;self.ram_assist=0.;self.locked=False
        self.ready=False; self.released=False
        self.hit=False; self.impact_count=0; self.touching=False
        self._tray_pairs=set(); self._calm_since=None
        self.last_tray_impulse_ns=0.
        self.visual=VisualPose(stage)
        self.clamp_target=float(self.c.initial_open_m)
        self.ejector_target=0.
        self._interlock_state=(False,True)
        self._subscription=get_physx_simulation_interface().subscribe_contact_report_events(self._on_contact)

    def _on_contact(self,headers,data):
        from pxr import PhysicsSchemaTools
        from omni.physx.bindings._physx import ContactEventType
        for h in headers:
            names=[str(PhysicsSchemaTools.intToSdfPath(int(i))) for i in (h.actor0,h.actor1)]
            if set(names)!={DYN+"/Shot",DYN+"/Catcher"}:continue
            pair=(min(h.collider0,h.collider1),max(h.collider0,h.collider1))
            if h.type==ContactEventType.CONTACT_LOST:self._tray_pairs.discard(pair)
            else:self._tray_pairs.add(pair)
            self.touching=bool(self._tray_pairs)
            if h.type!=ContactEventType.CONTACT_LOST and self.released:
                self.hit=True
                if h.type==ContactEventType.CONTACT_FOUND:self.impact_count+=1
                impulses=[data[i].impulse for i in range(h.contact_data_offset,h.contact_data_offset+h.num_contact_data)]
                self.last_tray_impulse_ns=sum(math.sqrt(sum(float(v)**2 for v in imp)) for imp in impulses)

    def _limits(self,closed,open_for_eject):
        pair=(closed,open_for_eject)
        if pair!=self._interlock_state:
            self.joints["Plunger"].GetLowerLimitAttr().Set(-self.c.plunger_max_m if closed else -.00005)
            self.joints["Ejector"].GetUpperLimitAttr().Set(self.c.ejector_max_m if open_for_eject else .00005)
            self._interlock_state=pair

    def observe(self):
        poses={k:self.dc.get_rigid_body_pose(v) for k,v in self.bodies.items()}
        gap=-float(poses["Clamp"].p[0]); plunge=-float(poses["Plunger"].p[0])
        eject=float(poses["Ejector"].p[0]-poses["Clamp"].p[0])
        closed=abs(gap)<=self.c.close_tolerance_m; free=gap>=self.c.eject_clearance_m
        self._limits(closed,free)
        # Rate-limit the carriage's catch-up distance using a PD servo's Kd/Kp.
        # Without this, a step reference can move this industrial platen at 8 m/s
        # and briefly pull the nested ejector a few mm against its stop.
        def limited(position,target,ratio,speed):
            return position+max(-ratio*speed,min(ratio*speed,target-position))
        clamp_ratio=2*self.c.damping_ratio*math.sqrt(self.c.clamp_mass_kg/self.c.clamp_stiffness_n_m)
        traverse=.45 if self.clamp_target>gap else (.075 if gap<.040 else .32)
        clamp_set=limited(gap,self.clamp_target,clamp_ratio,traverse)
        self.drives["Clamp"].GetTargetPositionAttr().Set(-clamp_set)
        eject_ratio=2*self.c.damping_ratio*math.sqrt(self.c.ejector_mass_kg/self.c.eject_stiffness_n_m)
        self.drives["Ejector"].GetTargetPositionAttr().Set(limited(eject,self.ejector_target,eject_ratio,.14))
        shot=poses["Shot"]; velocity=list(self.dc.get_rigid_body_linear_velocity(self.bodies["Shot"]))
        omega=list(self.dc.get_rigid_body_angular_velocity(self.bodies["Shot"]))
        calm=self.released and self.hit and self.touching and sum(v*v for v in velocity)<.0016 and sum(v*v for v in omega)<.25
        if not calm:self._calm_since=None
        elif self._calm_since is None:self._calm_since=_sdk_time
        return {"clamp_m":gap,"plunger_m":plunge,"ejector_m":eject,"clamp_closed":closed,
                "clamp_capacity_n":self.c.clamp_capacity_n,"available_clamp_n":self.c.clamp_capacity_n if closed else 0.,
                "applied_separating_n":self.separating,"applied_ram_resistance_n":self.resistance,
                "ram_hydraulic_assist_n":self.ram_assist,"toggle_locked":self.locked,
                "clamp_load_margin_n":self.c.clamp_capacity_n-self.separating,
                "ram_servo_force_budget_n":self.c.plunger_force_limit_n-self.ram_assist,
                "part_position_m":[float(q) for q in shot.p],"part_orientation_xyzw":[float(q) for q in shot.r],
                "part_linear_velocity_m_s":[float(q) for q in velocity],
                "part_angular_velocity_rad_s":[float(q) for q in omega],
                "part_ready":self.ready,"part_released":self.released,"catcher_hit":self.hit,
                "catcher_touching":self.touching,"catcher_contact_count":self.impact_count,
                "catcher_impulse_ns":self.last_tray_impulse_ns,
                "part_settled":bool(calm and _sdk_time-self._calm_since>=.25)}

    def command(self,clamp_m=None,plunger_m=None,ejector_m=None):
        """Command SI positions. Positive clamp opens; positive shot/eject advances."""
        s=self.observe(); c=self.c
        for name,value,limit in (("Clamp",clamp_m,c.max_open_m),("Plunger",plunger_m,c.plunger_max_m),
                                 ("Ejector",ejector_m,c.ejector_max_m)):
            if value is not None and (not math.isfinite(value) or not 0<=value<=limit):
                raise ValueError(f"{name} travel outside physical joint limit: {value}")
        if plunger_m is not None and plunger_m>.0005 and (
                not s["clamp_closed"] or (clamp_m is not None and clamp_m>c.close_tolerance_m)):
            raise InterlockError("Shot drive inhibited until measured die closure")
        if ejector_m is not None and ejector_m>.0005 and (
                s["clamp_m"]<c.eject_clearance_m or (clamp_m is not None and clamp_m<c.eject_clearance_m)):
            raise InterlockError("Ejector inhibited until measured die clearance")
        if clamp_m is not None:
            if clamp_m>c.close_tolerance_m and self.locked:
                raise InterlockError("Release casting pressure and toggle lock before opening")
            if clamp_m>c.close_tolerance_m and s["plunger_m"]>.0015:
                raise InterlockError("Retract shot ram before opening")
            if clamp_m<c.eject_clearance_m and s["ejector_m"]>.0015:
                raise InterlockError("Retract ejector before closing")
        for k,value,sign in (("Clamp",clamp_m,-1),("Plunger",plunger_m,-1),("Ejector",ejector_m,1)):
            if value is not None:
                if k=="Clamp":self.clamp_target=value
                elif k=="Ejector":self.ejector_target=value
                else:self.drives[k].GetTargetPositionAttr().Set(sign*value)
                self.dc.wake_up_rigid_body(self.bodies[k])
        return s

    def _axial_force(self,actor,force,axis_z):
        # Global mode takes a world-space application point, not a local offset.
        # Both loads act on the mechanism along its actual axial line of action.
        body=self.bodies[actor]
        x=self.dc.get_rigid_body_pose(body).p[0]
        self.dc.wake_up_rigid_body(body)
        vector=(float(force),0.,0.); pos=(x,0.,axis_z)
        if not self.dc.apply_body_force(body,vector,pos,True):
            raise RuntimeError("PhysX rejected the pressure force on "+actor)
        # PhysX clears force accumulators on each simulate call. A slower
        # controller's pressure must persist through every internal substep.
        _applied_for_step.append((self.dc,body,vector,pos))

    def set_process_loads(self,separating_force_n,ram_resistance_n):
        """Apply the two actual process forces for the next SDK integration step.

        Force readings here are solver inputs. The finite hydraulic force budget
        is shared by ram feed-forward and position correction. No inferred load
        is presented as a calibrated simulation or machine force-sensor reading.
        """
        sep=float(separating_force_n);ram=float(ram_resistance_n);c=self.c
        if not all(math.isfinite(v) and v>=0 for v in (sep,ram)):
            raise ValueError("Process forces must be finite, nonnegative newtons")
        if sep>c.clamp_capacity_n:raise InterlockError("Nominal clamp load exceeded")
        if ram>c.plunger_force_limit_n:raise InterlockError("Nominal shot hydraulic force exceeded")
        loaded=max(sep,ram)>1e-5
        if loaded and not self.locked:
            gap=-float(self.dc.get_rigid_body_pose(self.bodies["Clamp"]).p[0])
            if abs(gap)>c.close_tolerance_m:raise InterlockError("Pressure requested while die is open")
            self.toggle.GetLocalPos0Attr().Set(Gf.Vec3f(-gap,0.,0.))
            self.toggle.GetJointEnabledAttr().Set(True)
            self.locked=True
        elif not loaded and self.locked:
            self.toggle.GetJointEnabledAttr().Set(False);self.locked=False
        self.separating,self.resistance,self.ram_assist=sep,ram,ram
        self.drives["Plunger"].GetMaxForceAttr().Set(c.plunger_force_limit_n-ram)
        if sep:self._axial_force("Clamp",-sep,AXIS_Z)
        if ram:
            self._axial_force("Plunger",ram,1.2225)
            self._axial_force("Plunger",-ram,1.2225)

    def prepare_cast(self):
        s=self.observe()
        if not s["clamp_closed"] or self.released:raise InterlockError("Solid shot may be armed only in the closed die")
        self.ready=True
        return self.observe()

    def release_on_ejection(self):
        if self.released:return self.observe()
        s=self.observe()
        if not self.ready or s["clamp_m"]<self.c.eject_clearance_m or s["ejector_m"]<self.c.eject_release_m:
            raise InterlockError("Casting retention releases only after opening and ejector travel")
        # Disabling the constraint preserves the actual position and momentum. No
        # pose, velocity or supporting collision is written during the free fall.
        self.weld.GetJointEnabledAttr().Set(False)
        self.released=True;self.dc.wake_up_rigid_body(self.bodies["Shot"])
        return self.observe()

    def sync_visuals(self,state=None):
        s=state or self.observe();self.visual.apply(s);return s
