"""Gravity-fed reference dosing unit and service door for the virtual casting cycle."""
import math
from pxr import Gf, Sdf, Usd, UsdGeom
from scene.meshlib import Finish, Parts

NODE="/World/ProcessEquipment"
LIP=(.665,0.,1.65)
SLEEVE_HEIGHT=1.3605


class Dose:
    """Finite-volume gravity dose with measured gate position and mass accounting.

    Metering pot is replenished between simulated shots. Bernoulli discharge
    uses a submerged orifice with a coefficient and finite reservoir area.
    The last bit remaining in the pot is retained, as in a metered dose.
    """
    def __init__(self,target_m3):
        self.target=target_m3
        self.area=.012
        self.heel=.00042
        self.poured=0.
        self.valve=0.
        self.rate=0.
        self.door=0.;self.door_velocity=0.

    def advance_door(self,dt,closed):
        desired=1.24 if closed else 0.
        gap=desired-self.door
        vmax=min(.75,math.sqrt(2*1.4*abs(gap)))
        vel=math.copysign(vmax,gap) if gap else 0.
        self.door_velocity+=max(-1.4*dt,min(1.4*dt,vel-self.door_velocity))
        travel=self.door_velocity*dt
        if abs(travel)>=abs(gap):
            self.door=desired;self.door_velocity=0.
        else:self.door+=travel

    def advance(self,dt,enabled):
        opened=enabled and self.door>=1.238 and self.poured<self.target
        self.valve=max(0.,min(1.,self.valve+(1 if opened else -1)*3*dt))
        head=(self.heel+self.target-self.poured)/self.area
        discharge=.65*math.pi*.008**2*math.sqrt(2*9.81*head)*self.valve
        delivered=min(max(0,self.target-self.poured),discharge*dt) if opened else 0.
        self.rate=delivered/dt;self.poured+=delivered


def add_geometry(stage):
    UsdGeom.Xform.Define(stage,NODE)
    m={key:Finish(stage,NODE+"/Looks",key,rgb,metal,rough,emission=glow) for key,rgb,metal,rough,glow in [
        ("Housing",(95,109,106),.45,.45,None),("Carbon",(53,58,63),.55,.43,None),
        ("HotMetal",(203,187,162),.77,.24,(.19,.052,.013)),("Refractory",(135,125,108),.10,.83,None),
        ("Brass",(182,141,60),.65,.3,None),("Steel",(185,196,192),.77,.34,None),
        ("Guard",(44,106,104),.38,.39,None),("Rails",(119,133,137),.72,.28,None)]}
    p=Parts(stage,NODE+"/DosingUnit",m)
    # Insulated dosing pot stands on the rear side, gravity spout exactly above
    # the stationary manufacturer's-layout shot hole.
    for x in (.82,1.15):
        p.box((x,.59,1.35),(.048,.05,1.08),"Housing",.006)
    p.box((.985,.57,1.87),(.46,.32,.042),"Steel",.009)
    p.profile((1.,.46,1.79),(1.,.46,2.19),[(0,.099),(.19,.142),(.92,.166),(1,.166)],"Carbon",40)
    p.rod((1.,.46,2.19),(1.,.46,2.21),.168,"Refractory",40)
    p.rod((1.,.46,2.21),(1.,.46,2.212),.123,"HotMetal",40)
    p.tube([(1.,.46,1.83),(.91,.35,1.77),(.81,.18,1.72),(.68,.04,1.70),LIP],.026,"Refractory",24)
    p.box((.77,.12,1.77),(.08,.12,.075),"Housing",.009)
    p.rod((.76,.14,1.77),(.76,.14,1.87),.021,"Brass",12)
    p.finish()
    p=Parts(stage,NODE+"/MovingGuard/Frame",m)
    # Open position is parked behind the fixed cover. The glazing aperture uses
    # wire mesh, allowing a sightline to the tool with the powered guard shut.
    x,y=-1.42,-.635
    for z in (.91,1.94):
        p.box((x,y,z),(1.39,.043,.073),"Guard",.008)
    for dx in (-.66,.66):
        p.box((x+dx,y,1.427),(.068,.044,1.07),"Guard",.006)
    for j in range(15):
        xx=x-.631+j*.09
        p.rod((xx,y,.95),(xx,y,1.90),.0025,"Rails",6)
    for j in range(11):
        zz=.96+.09*j
        p.rod((x-.63,y,zz),(x+.63,y,zz),.0025,"Rails",6)
    p.finish()
    move=UsdGeom.Xformable(stage.GetPrimAtPath(NODE+"/MovingGuard"))
    if not move.GetOrderedXformOps():move.AddTranslateOp()
    flow=UsdGeom.Cylinder.Define(stage,NODE+"/PourStream")
    flow.CreateAxisAttr("Z");flow.CreateHeightAttr(LIP[2]-SLEEVE_HEIGHT);flow.CreateRadiusAttr(.006)
    flow.AddTranslateOp().Set((LIP[0],LIP[1],(LIP[2]+SLEEVE_HEIGHT)*.5))
    from pxr import UsdShade
    UsdShade.MaterialBindingAPI.Apply(flow.GetPrim()).Bind(m["HotMetal"].material)
    flow.CreateVisibilityAttr("invisible")


def display(stage,door,rate,when=Usd.TimeCode.Default()):
    stage.GetPrimAtPath(NODE+"/MovingGuard").GetAttribute("xformOp:translate").Set(Gf.Vec3d(door,0,0),when)
    flow=UsdGeom.Cylinder.Get(stage,NODE+"/PourStream")
    flow.GetVisibilityAttr().Set("inherited" if rate>1.e-10 else "invisible",when)
    if rate>1.e-10:
        velocity=math.sqrt(2*9.81*(LIP[2]-SLEEVE_HEIGHT))
        flow.GetRadiusAttr().Set(math.sqrt(rate/(math.pi*velocity)),when)
