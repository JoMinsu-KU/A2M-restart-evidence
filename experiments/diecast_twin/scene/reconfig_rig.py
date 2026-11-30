"""Physics-only acquisition rig. The two-cell RTX replay reads the measured poses."""
import math

from pxr import Gf, PhysxSchema, UsdGeom, UsdPhysics


ROOT = "/World/ProofRig"
STROKE = .018
CELL_K = 8100.
CELL_MASS = 1.6
CELL_DAMPING = 2*math.sqrt(CELL_MASS*CELL_K)*.8
ORIGINS = {"ActiveSpool":(-.25,0,.5),"SpareSpool":(-.25,.14,.5),
           "Jaw":(.00,0,.8),"LoadCell":(.055,0,.8)}


def author(stage, hz):
    world = UsdGeom.Xform.Define(stage,"/World")
    stage.SetDefaultPrim(world.GetPrim())
    UsdGeom.SetStageMetersPerUnit(stage,1.)
    UsdGeom.SetStageUpAxis(stage,"Z")
    scene = UsdPhysics.Scene.Define(stage,"/World/Physics")
    scene.CreateGravityDirectionAttr((0.,0.,-1.))
    scene.CreateGravityMagnitudeAttr(9.81)
    PhysxSchema.PhysxSceneAPI.Apply(scene.GetPrim()).CreateTimeStepsPerSecondAttr(hz)
    for name, xyz in ORIGINS.items():
        base = ROOT+"/"+name
        body = UsdGeom.Xform.Define(stage,base)
        body.AddTranslateOp().Set(xyz)
        body.AddOrientOp().Set(Gf.Quatf(1))
        prim = body.GetPrim()
        UsdPhysics.RigidBodyAPI.Apply(prim).CreateRigidBodyEnabledAttr(True)
        mass = .040 if "Spool" in name else CELL_MASS if name=="LoadCell" else .26
        UsdPhysics.MassAPI.Apply(prim).CreateMassAttr(mass)
        px = PhysxSchema.PhysxRigidBodyAPI.Apply(prim)
        px.CreateSolverPositionIterationCountAttr(16)
        px.CreateSolverVelocityIterationCountAttr(8)
        px.CreateLinearDampingAttr(.03)
        px.CreateSleepThresholdAttr(0.)
        shape = UsdGeom.Cube.Define(stage,base+"/Body")
        shape.CreateSizeAttr(1.)
        shape.AddScaleOp().Set((.045,.05,.06) if "Spool" not in name else (.010,.016,.016))
        UsdPhysics.CollisionAPI.Apply(shape.GetPrim())
        collision = PhysxSchema.PhysxCollisionAPI.Apply(shape.GetPrim())
        collision.CreateContactOffsetAttr(.00025)
        collision.CreateRestOffsetAttr(0.)
        if name=="Jaw":
            PhysxSchema.PhysxContactReportAPI.Apply(prim).CreateThresholdAttr(0.)
        joint = UsdPhysics.PrismaticJoint.Define(stage,ROOT+"/J"+name)
        joint.CreateBody1Rel().SetTargets([base])
        joint.CreateAxisAttr("X")
        joint.CreateLocalPos0Attr(Gf.Vec3f(*xyz))
        joint.CreateLocalPos1Attr(Gf.Vec3f(0.))
        joint.CreateLowerLimitAttr(0.)
        joint.CreateUpperLimitAttr(STROKE if "Spool" in name else .040)
        # The proof block compresses a known spring, independent of piston-area calculations.
        k = 135. if "Spool" in name else 0.
        drive = UsdPhysics.DriveAPI.Apply(joint.GetPrim(),"linear")
        drive.CreateTypeAttr("force")
        drive.CreateStiffnessAttr(k)
        drive.CreateDampingAttr(2*math.sqrt(k*mass))
        drive.CreateMaxForceAttr(8. if "Spool" in name else 500.)
        drive.CreateTargetPositionAttr(0.)
    stage.GetRootLayer().Save()


class Rig:
    def __init__(self,stage):
        from omni.isaac.dynamic_control import _dynamic_control
        from omni.physx import get_physx_simulation_interface
        self.dc = _dynamic_control.acquire_dynamic_control_interface()
        self.bodies = {n:self.dc.get_rigid_body(ROOT+"/"+n) for n in ORIGINS}
        if not all(self.bodies.values()):
            raise RuntimeError("PhysX did not create the actuator bodies")
        self.joints = {n:UsdPhysics.PrismaticJoint.Get(stage,ROOT+"/J"+n) for n in ORIGINS}
        self.drives = {n:UsdPhysics.DriveAPI.Get(j.GetPrim(),"linear") for n,j in self.joints.items()}
        self.locked = False
        self.contact_ns = 0.
        self.contact_count = 0
        self.subscription = get_physx_simulation_interface().subscribe_contact_report_events(self._contact)

    def _contact(self,headers,data):
        from omni.physx.bindings._physx import ContactEventType
        from pxr import PhysicsSchemaTools
        for header in headers:
            if header.type==ContactEventType.CONTACT_LOST:
                continue
            if {str(PhysicsSchemaTools.intToSdfPath(int(k))) for k in (header.actor0,header.actor1)} != {
                    ROOT+"/Jaw",ROOT+"/LoadCell"}:
                continue
            self.contact_count += 1
            self.contact_ns += sum(abs(float(data[i].impulse[0])) for i in range(
                                  header.contact_data_offset,header.contact_data_offset+header.num_contact_data))

    def reset(self):
        from omni.isaac.dynamic_control import _dynamic_control
        self.joints["ActiveSpool"].GetLowerLimitAttr().Set(0.)
        self.locked = False
        for name,body in self.bodies.items():
            self.dc.set_rigid_body_pose(body,_dynamic_control.Transform(ORIGINS[name],(0,0,0,1)))
            self.dc.set_rigid_body_linear_velocity(body,(0,0,0))
            self.dc.set_rigid_body_angular_velocity(body,(0,0,0))
            self.drives[name].GetTargetPositionAttr().Set(0.)
        self.contact_ns = 0.
        self.contact_count = 0

    def position(self,name):
        return float(self.dc.get_rigid_body_pose(self.bodies[name]).p[0]) - ORIGINS[name][0]

    def set_drive(self,cmd,spare_cmd,locked,grip_active,piston_force):
        if locked != self.locked:
            # A hard stop seizes the already-open spool. The command remains the independent PLC signal.
            self.joints["ActiveSpool"].GetLowerLimitAttr().Set(STROKE-.000003 if locked else 0.)
            self.locked = locked
        for name,signal in (("ActiveSpool",cmd),("SpareSpool",spare_cmd)):
            self.drives[name].GetTargetPositionAttr().Set(STROKE if signal else 0.)
            self.dc.wake_up_rigid_body(self.bodies[name])
        body = self.bodies["Jaw"]
        pose = self.dc.get_rigid_body_pose(body).p
        force = piston_force if grip_active else -9.
        self.dc.wake_up_rigid_body(body)
        if not self.dc.apply_body_force(body,(force,0,0),(pose[0],pose[1],pose[2]),True):
            raise RuntimeError("PhysX rejected jaw force")
        # Use the instrument's explicit Hooke law on the rigid proof block.
        # Its spring constant then has the same SI meaning at every solver timestep.
        block=self.bodies["LoadCell"]
        point=self.dc.get_rigid_body_pose(block).p
        velocity=self.dc.get_rigid_body_linear_velocity(block)[0]
        restoring=-CELL_K*(point[0]-ORIGINS["LoadCell"][0])-CELL_DAMPING*velocity
        self.dc.wake_up_rigid_body(block)
        if not self.dc.apply_body_force(block,(restoring,0,0),(point[0],point[1],point[2]),True):
            raise RuntimeError("PhysX rejected load-cell restoring force")

    def observe(self):
        a,b = self.position("ActiveSpool"),self.position("SpareSpool")
        return {"aux_spool":min(1.,max(0.,a/STROKE)),"spare_spool":min(1.,max(0.,b/STROKE)),
                "aux_stroke_m":a,"spare_stroke_m":b,"jaw_m":self.position("Jaw"),
                "proof_compression_m":self.position("LoadCell"),
                "loadcell_n":max(0.,CELL_K*self.position("LoadCell"))}
