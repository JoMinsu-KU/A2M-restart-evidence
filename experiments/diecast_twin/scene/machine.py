"""Original maintenance-state, horizontal cold-chamber HPDC cell in metres, Z up.

Dimensional and ergonomic reference: YIZUMI HII 180T–900T product photographs
https://www.yizumi.com/uploads/2025-04-28/c3c4caf7-29e5-48f0-b3f3-7c500028b7541745831513004.pdf
Shop arrangement, gantry, light and fence reference: FISS actual installation,
https://www.fiss-machines.com/product/buehler-evolution-b-270-d-cold-chamber-die-casting-machine-kk1617-used
The geometry and finishes are authored here, with no manufacturer meshes or imagery.
"""
import math
from pathlib import Path

from pxr import Gf, Sdf, Usd, UsdGeom, UsdPhysics

try:
    from .meshlib import Finish, Parts, bezier
except ImportError:
    from meshlib import Finish, Parts, bezier

MACHINE = "/World/Machine"
FACILITY = "/World/Foundry"
TEX = Path(__file__).resolve().parent / "body_assets"


def _materials(stage):
    base="/World/MachineLooks"
    UsdGeom.Scope.Define(stage,base)
    # RGB values are measured in presentation sRGB; Finish converts to scene-linear.
    table={
        "Petrol":((40,98,101),.30,.36), "Turquoise":((39,127,123),.26,.34),
        "Enamel":((200,208,199),.27,.35), "DoorTrim":((78,97,94),.45,.34),
        "CastIron":((61,72,71),.60,.49), "Casting":((102,110,104),.64,.43),
        "Graphite":((53,64,65),.40,.47), "Recess":((34,40,40),.18,.58),
        "Rails":((169,182,182),.78,.245), "Steel":((133,148,147),.72,.37),
        "Fastener":((147,155,150),.76,.35), "Alloy":((178,187,180),.72,.36),
        "Hose":((46,49,48),.01,.64), "Brass":((165,128,69),.73,.37),
        "Lacquer":((223,166,46),.30,.37), "Warning":((209,158,43),.02,.60),
        "Stop":((183,56,39),.15,.34), "Start":((58,129,91),.16,.31),
        "Indicator":((198,180,109),.15,.32), "Glazing":((81,105,103),.34,.25),
        "Building":((152,161,155),.24,.67), "Column":((85,99,102),.49,.49),
        "Seam":((84,89,86),.12,.80), "Furnace":((122,135,131),.38,.64),
        "Refractory":((146,120,99),.04,.84), "Screen":((32,52,56),.16,.35),
        "Crane":((191,144,51),.32,.50), "FinishFloor":((113,122,115),.06,.72),
    }
    textured={"CastIron","Casting","Rails","Petrol","Enamel","Furnace"}
    mats={key:Finish(stage,base,key,*spec,texture=TEX/(key+".jpg") if key in textured else None,
                     tiled=key in textured) for key,spec in table.items()}
    for name,filename,rgb in (
        ("MachinePlate","machine_id.png",(52,80,79)),("SafetyDecal","hazard.png",(204,166,47)),
        ("SerialPlate","dataplate.png",(151,156,148)),("PendantUI","pendant.png",(56,82,84)),
        ("BaySign","bay.png",(188,190,175)),("Concrete","slab.jpg",(126,130,124))):
        mats[name]=Finish(stage,base,name,rgb,.04,.68 if name=="Concrete" else .44,texture=TEX/filename)
    mats["LED"]=Finish(stage,base,"LED",(230,239,223),.03,.5,emission=(1.7,1.8,1.55))
    mats["Daylight"]=Finish(stage,base,"Daylight",(161,184,190),.07,.42,emission=(.24,.30,.33))
    return mats


def _front(p,x,y,z,width,height,name):
    a,b=width/2,height/2
    p.panel([(x-a,y,z-b),(x+a,y,z-b),(x+a,y,z+b),(x-a,y,z+b)],name)


def _bolt(p,x,y,z,axis='y',size=.014):
    # Gasket/washer behind a real six-flat head. Axis points out of the equipment.
    vec={'y':(0,-1,0),'z':(0,0,1),'x':(1,0,0),'-x':(-1,0,0)}[axis]
    point=lambda t:(x+t*vec[0],y+t*vec[1],z+t*vec[2])
    p.rod(point(0),point(.003),size*1.23,"Steel",12)
    p.rod(point(.003),point(size*.65),size,"Fastener",6)


def _handle(p,x,y,z,h=.19):
    p.tube([(x,y,z-h/2),(x,y-.031,z-h/2),(x,y-.044,z-h/2+.014),
            (x,y-.044,z+h/2-.014),(x,y-.031,z+h/2),(x,y,z+h/2)],.008,"Hose")
    for e in (-1,1):
        p.box((x,y+.003,z+e*h/2),(.027,.014,.029),"Recess",.003)


def _collider_box(stage,path,xyz,dimensions):
    # Visual shapes carry bevels, fasteners and cutouts. A hidden simple collision
    # proxy is sufficient for the static floor/bed used in this maintenance scene.
    cube=UsdGeom.Cube.Define(stage,path); cube.CreateSizeAttr(1)
    cube.AddTranslateOp().Set(Gf.Vec3d(*xyz)); cube.AddScaleOp().Set(Gf.Vec3f(*dimensions))
    cube.CreatePurposeAttr().Set(UsdGeom.Tokens.guide)
    cube.CreateVisibilityAttr().Set(UsdGeom.Tokens.invisible)
    UsdPhysics.CollisionAPI.Apply(cube.GetPrim())


def _bed(stage,m):
    p=Parts(stage,MACHINE+"/HydraulicBed",m)
    p.box((-.09,0,.38),(6.12,1.37,.53),"Graphite",.045)
    p.box((-.09,0,.655),(6.19,1.42,.085),"CastIron",.012)
    p.box((-.75,0,.716),(4.58,1.15,.055),"Casting",.012)
    for x in (-2.75,-1.35,.15,1.67,2.65):
        for sign in (-1,1):
            y=.62*sign
            p.box((x,y,.062),(.33,.28,.09),"CastIron",.012)
            p.rod((x,y,.096),(x,y,.16),.072,"Steel")
            for dx in (-.105,.105):
                _bolt(p,x+dx,y+.05*sign,.108,'z',.017)
    for x,w in [(-2.48,.90),(-1.46,.95),(-.38,1.02),(.76,1.06),(1.94,1.03),(2.66,.31)]:
        p.box((x,-.690,.393),(w,.023,.357),"Recess",.01)
        p.box((x,-.707,.39),(w-.022,.017,.332),"Graphite",.008)
        for dx in (-w/2+.048,w/2-.048):
            for dz in (-.113,.113):
                _bolt(p,x+dx,-.718,.39+dz,size=.009)
        if w>.4:
            p.box((x,-.723,.505),(.13,.009,.021),"Recess",.005)
    for sy in (-1,1):
        p.box((-.82,sy*.365,.764),(3.9,.083,.065),"Rails",.006)
        p.box((-.82,sy*.557,.755),(3.93,.040,.032),"Steel",.004)
    p.finish()
    _collider_box(stage,MACHINE+"/BedCollision",(-.09,0,.38),(6.12,1.37,.53))


def _platen(stage,path,m,x,thick,movable):
    p=Parts(stage,path,m)
    p.box((x,0,1.355),(thick,1.05,1.03),"Casting",.066)
    p.box((x,0,.855),(thick+.042,1.02,.105),"CastIron",.025)
    direction=1 if movable else -1
    face=x+direction*(thick/2-.003)
    p.box((face,0,1.35),(.014,.81,.82),"Steel",.018)
    # T-slot entrances on the visible periphery of each machined die-mounting face.
    for y in (-.304,-.159,.159,.304):
        for z in (.983,1.737):
            p.box((face+.008*direction,y,z),(.003,.016,.077),"Recess",.002)
    for sy in (-1,1):
        for sz in (-1,1):
            y,z=sy*.435,1.35+sz*.412
            a=x-thick/2; b=x+thick/2
            p.rod((a-.018,y,z),(a+.004,y,z),.084,"CastIron",24)
            p.rod((b-.004,y,z),(b+.018,y,z),.084,"CastIron",24)
            if not movable:
                p.rod((b,y,z),(b+.048,y,z),.066,"Steel",8)
    # Die clamps sandwich plate bosses at the side of the downloaded mold.
    for sy in (-1,1):
        for z in (1.12,1.54):
            p.box((face+direction*.018,sy*.365,z),(.036,.082,.049),"CastIron",.007)
            _bolt(p,face+direction*.034,sy*.380,z,'x' if movable else '-x',.015)
    p.finish()


def _clamp(stage,m,fd,md):
    fixed_x=fd+.114; moving_x=-md-.105
    _platen(stage,MACHINE+"/FixedPlaten",m,fixed_x,.228,False)
    _platen(stage,MACHINE+"/MovingAssembly/MovingPlaten",m,moving_x,.210,True)
    p=Parts(stage,MACHINE+"/TieBarsAndTailstock",m)
    for sy in (-1,1):
        for sz in (-1,1):
            y,z=sy*.435,1.35+sz*.412
            p.rod((-2.14,y,z),(fixed_x+.168,y,z),.050,"Rails",28)
            p.rod((-2.15,y,z),(-1.94,y,z),.066,"Steel",24)
            for i in range(7):
                x=-2.15+i*.013
                p.rod((x,y,z),(x+.005,y,z),.068,"CastIron",20)
    p.box((-1.89,0,1.35),(.27,1.035,1.03),"Casting",.065)
    p.rod((-2.58,0,1.35),(-1.86,0,1.35),.19,"Petrol",24)
    for x in (-2.54,-2.02):
        p.rod((x,0,1.35),(x+.05,0,1.35),.215,"CastIron",24)
    for sy in (-1,1):
        for z in (.966,1.73):
            p.rod((-1.89,sy*.34,z),(-1.75,sy*.34,z),.072,"CastIron")
    p.finish()
    # Each link is authored in its own frame so the visible knee pins follow the die.
    for sy in (-1,1):
        for sz in (-1,1):
            for half in ("Rear","Front"):
                path=_link_path(sy,sz,half)
                body=Parts(stage,path,m)
                length=_link_length(md)
                body.beam((.025,0,0),(length-.025,0,0),.094,.083,"Casting")
                for lx in (0,length):
                    body.rod((lx,-.053,0),(lx,.053,0),.074,"Casting",20)
                    body.rod((lx,-.063,0),(lx,.063,0),.043,"Steel",20)
                    body.rod((lx,-.071,0),(lx,.071,0),.029,"CastIron",12)
                body.finish()
                xf=UsdGeom.Xformable(stage.GetPrimAtPath(path))
                xf.AddTranslateOp(); xf.AddRotateYOp()
    assembly=UsdGeom.Xform(stage.GetPrimAtPath(MACHINE+"/MovingAssembly"))
    assembly.AddTranslateOp()
    stage.GetPrimAtPath(MACHINE).CreateAttribute("casting:movingDieDepth",Sdf.ValueTypeNames.Double,True).Set(md)
    set_machine_opening(stage,0.)


def _link_path(sy,sz,half):
    return MACHINE+"/ClampLinkage/"+("Back" if sy>0 else "Near")+("Upper" if sz>0 else "Lower")+half


def _link_length(md):
    return ((-md-.24)-(-1.78))*.5+.002


def set_machine_opening(stage, distance_m, time=None):
    """Set die separation in metres; both the moving platen and four toggles articulate."""
    distance=float(distance_m)
    md=stage.GetPrimAtPath(MACHINE).GetAttribute("casting:movingDieDepth").Get()
    rear=-1.78; front=-md-.24-distance
    length=_link_length(md)
    if not (0. <= distance <= .62) or length<=0:
        raise ValueError("The authored clamp supports an opening from 0 to 0.62 m.")
    frame=Usd.TimeCode.Default() if time is None else Usd.TimeCode(time)
    stage.GetPrimAtPath(MACHINE+"/MovingAssembly").GetAttribute("xformOp:translate").Set(Gf.Vec3d(-distance,0,0),frame)
    run=(front-rear)*.5; rise=math.sqrt(max(0.,length*length-run*run))
    for sy in (-1,1):
        for sz in (-1,1):
            y=sy*.279
            # Separate fore/aft toggle pairs in Y so folded links pass one another.
            y+=sz*.061
            az=1.35+sz*.269; kz=az-sz*rise
            verts=[(rear,az),(rear+run,kz),(front,az)]
            for idx,half in enumerate(("Rear","Front")):
                x,z=verts[idx]; xx,zz=verts[idx+1]
                prim=stage.GetPrimAtPath(_link_path(sy,sz,half))
                prim.GetAttribute("xformOp:translate").Set(Gf.Vec3d(x,y,z),frame)
                prim.GetAttribute("xformOp:rotateY").Set(-math.degrees(math.atan2(zz-z,xx-x)),frame)


def _shot(stage,m,fd):
    p=Parts(stage,MACHINE+"/ColdChamberShotUnit",m)
    z=1.2225; fx=fd+.228
    p.box((1.70,0,.823),(2.63,.87,.257),"Petrol",.033)
    p.box((1.93,0,.969),(2.08,.68,.064),"Casting",.014)
    for x in (1.35,2.41):
        p.box((x,0,1.13),(.14,.66,.40),"CastIron",.030)
        p.box((x,0,.959),(.25,.78,.071),"Steel",.012)
        for yy in (-.285,.285):
            _bolt(p,x+.075,yy,.996,'z',.022)
    p.profile((fx,0,z),(.87,0,z),[(0,.105),(.08,.118),(.17,.118),(.19,.098),(.92,.098),(1,.085)],"CastIron",32)
    p.rod((.85,0,z),(1.35,0,z),.064,"Rails",32)
    # Elevated loading collar with hollow, oval-looking charge opening.
    p.rod((.665,0,z+.066),(.665,0,z+.135),.082,"Casting",26)
    p.rod((.665,0,z+.135),(.665,0,z+.138),.061,"Recess",26)
    p.profile((1.17,0,z),(2.71,0,z),[(0,.088),(.034,.104),(.046,.15),(.14,.15),
        (.15,.127),(.66,.127),(.67,.160),(.74,.160),(.75,.137),(.96,.137),(1,.116)],"Petrol",32)
    for x in (1.24,1.39,2.20,2.39,2.67):
        p.profile((x,0,z),(x+.038,0,z),[(0,.145),(.12,.154),(.90,.154),(1,.141)],"Steel",24)
    for sy in (-1,1):
        for sz in (-1,1):
            yy=sy*.238; zz=z+sz*.165
            p.rod((fx+.018,yy,zz),(2.71,yy,zz),.023,"Rails",16)
            p.rod((2.69,yy,zz),(2.735,yy,zz),.036,"Fastener",6)
    p.box((2.71,0,z),(.16,.61,.44),"CastIron",.040)
    for x,y,height in ((2.42,.24,.82),(2.77,.24,.96)):
        p.box((x,y,1.37),(.25,.29,.25),"Casting",.021)
        p.profile((x,y,1.48),(x,y,1.48+height),[(0,.072),(.04,.086),(.10,.116),(.15,.127),
                 (.82,.127),(.9,.118),(.96,.091),(1,.055)],"Graphite",28)
        for hh in (.24,.62):
            p.rod((x,y,1.48+height*hh),(x,y,1.48+height*hh+.031),.131,"Steel",26)
        p.rod((x,y,1.48+height-.002),(x,y,1.48+height+.042),.028,"Brass",12)
    for j in range(3):
        yy= -.215-j*.055
        for x in (2.04,2.58):
            p.rod((x,yy+.07,1.16),(x,yy,1.16),.03,"Fastener",6)
        p.tube(bezier((2.04,yy,1.16),(2.07,yy-.20,.72+j*.02),(2.53,yy-.18,.68+j*.02),(2.58,yy,1.16)),.014,"Hose")
    for j in range(4):
        x=1.78+j*.112
        p.box((x,.258,1.32),(.088,.117,.14),"Casting",.006)
        p.rod((x,.26,1.389),(x,.26,1.442),.032,"Recess",12)
    p.finish()


def _enclosure(stage,m):
    p=Parts(stage,MACHINE+"/OperatorGuarding",m)
    # Retracted service door parks in front of the toggle end; open bay faces -Y.
    for x in (-2.40,.57):
        p.box((x,.632,1.45),(.071,.073,1.52),"DoorTrim",.008)
    p.box((-.89,.65,2.074),(3.09,.096,.075),"DoorTrim",.008)
    p.box((-1.62,-.65,2.01),(1.53,.072,.085),"DoorTrim",.009)
    for side in (-1,1):
        y=side*.637
        p.box((-1.87,y,1.44),(1.14,.060,1.27),"Enamel",.024)
        p.box((-1.87,y,1.983),(1.16,.074,.066),"DoorTrim",.009)
        p.box((-1.87,y,.874),(1.17,.073,.116),"Petrol",.009)
    p.box((-1.62,-.686,1.43),(.87,.027,1.16),"Turquoise",.018)
    p.box((-1.62,-.710,1.56),(.61,.022,.49),"Recess",.023)
    p.box((-1.62,-.727,1.56),(.554,.014,.424),"Glazing",.018)
    for j in range(5):
        p.box((-1.834+j*.10,-.737,1.56),(.006,.006,.38),"DoorTrim")
    _handle(p,-1.246,-.727,1.335,.272)
    _front(p,-1.68,-.703,1.026,.52,.138,"MachinePlate")
    _front(p,-1.18,-.67,1.80,.16,.103,"SafetyDecal")
    # Rear splash sheet with windows and folded ribs still encloses the casting zone.
    p.box((-.39,.655,1.17),(1.76,.055,.79),"Enamel",.018)
    for x in (-1.215,-.688,-.160,.37):
        p.box((x,.655,1.757),(.046,.055,.43),"DoorTrim",.005)
    for x in (-.951,-.424,.105):
        p.box((x,.652,1.778),(.482,.014,.377),"Glazing",.010)
    p.box((-.42,.655,1.978),(1.71,.075,.064),"Petrol",.008)
    p.finish()
    p=Parts(stage,MACHINE+"/ElectricalCabinet",m)
    p.box((-2.67,.04,1.25),(.79,1.32,1.30),"Enamel",.032)
    p.box((-2.67,.04,.667),(.83,1.36,.098),"DoorTrim",.010)
    p.box((-2.67,.04,1.907),(.84,1.37,.049),"Enamel",.008)
    for x in (-2.86,-2.475):
        p.box((x,-.637,1.286),(.375,.038,1.12),"Recess",.008)
        p.box((x,-.662,1.287),(.358,.023,1.095),"Enamel",.009)
        _handle(p,x+(.135 if x<-2.6 else -.131),-.683,1.30,.13)
        for j in range(7):
            p.box((x,-.682,1.021+j*.022),(.245,.012,.009),"DoorTrim",.002)
    _front(p,-2.85,-.679,1.58,.159,.105,"SafetyDecal")
    _front(p,-2.46,-.679,1.66,.204,.106,"SerialPlate")
    p.rod((-2.63,.29,1.925),(-2.63,.29,2.064),.024,"Steel")
    for j,col in enumerate(("Start","Indicator","Stop")):
        z=2.07+j*.066
        p.rod((-2.63,.29,z),(-2.63,.29,z+.058),.032,col)
        p.rod((-2.63,.29,z+.058),(-2.63,.29,z+.065),.033,"Graphite")
    p.finish()
    p=Parts(stage,MACHINE+"/ControlPendant",m)
    p.box((-2.02,-.765,.977),(.135,.22,.19),"CastIron",.016)
    p.rod((-2.02,-.79,.995),(-2.02,-.97,1.075),.030,"Steel")
    p.box((-2.02,-.96,1.405),(.396,.135,.625),"Graphite",.028)
    p.box((-2.02,-1.037,1.401),(.365,.023,.588),"Enamel",.012)
    p.box((-2.02,-1.054,1.53),(.298,.012,.194),"Recess",.009)
    _front(p,-2.02,-1.066,1.53,.274,.170,"PendantUI")
    for row in range(2):
        for j in range(4):
            x=-2.153+j*.082; z=1.378-row*.066
            p.rod((x,-1.054,z),(x,-1.070,z),.017,"Recess")
            p.rod((x,-1.070,z),(x,-1.075,z),.012,("Start","Steel","Indicator","Steel")[j])
    p.rod((-1.947,-1.054,1.203),(-1.947,-1.069,1.203),.035,"Lacquer")
    p.rod((-1.947,-1.068,1.203),(-1.947,-1.096,1.203),.025,"Stop")
    _handle(p,-2.208,-1.041,1.40,.36)
    p.tube(bezier((-2.01,-.99,1.11),(-1.97,-1.02,.81),(-2.26,-.91,.69),(-2.28,-.71,.78)),.013,"Hose")
    p.finish()


def build_machine(stage,fixed_depth=.1702,moving_depth=.3102):
    """Author machine and factory once. Add the actual fixed/moving dies separately."""
    UsdGeom.Xform.Define(stage,MACHINE)
    UsdGeom.Xform.Define(stage,MACHINE+"/MovingAssembly")
    materials=_materials(stage)
    _bed(stage,materials)
    _clamp(stage,materials,fixed_depth,moving_depth)
    _shot(stage,materials,fixed_depth)
    _enclosure(stage,materials)
    _service_hardware(stage,materials)
    _building(stage,materials)
    _cell_periphery(stage,materials)
    _workshop(stage,materials)
    return stage.GetPrimAtPath(MACHINE)


def _building(stage,m):
    UsdGeom.Xform.Define(stage,FACILITY)
    p=Parts(stage,FACILITY+"/CastShopFloor",m)
    p.panel([(-14,-13,-.008),(14,-13,-.008),(14,11,-.008),(-14,11,-.008)],"Concrete",
            ((0,0),(14,0),(14,12),(0,12)))
    for x in range(-12,15,4):
        p.box((x,-1,-.007),(0.013,24,.006),"Seam")
    for y in (-10,-6,-2,2,6,10):
        p.box((0,y,-.007),(28,.013,.006),"Seam")
    # Equipment-bay boundary; gaps mark the gate and personnel access.
    for x1,x2 in ((-4.08,-1.74),(1.32,3.92)):
        p.box(((x1+x2)/2,-2.17,-.004),(x2-x1,.071,.004),"Warning")
    for x in (-4.08,3.92):
        p.box((x,.37,-.004),(.071,5.15,.004),"Warning")
    p.box((-.08,2.92,-.004),(8.07,.071,.004),"Warning")
    for x in (-4.65,4.71):
        p.box((x,.45,-.004),(.070,7.4,.004),"Building")
    # Recessed cast-iron service trench away from the camera corridor.
    p.box((.2,2.38,-.002),(7.8,.18,.008),"Recess")
    for i in range(183):
        p.box((-3.68+i*.042,2.38,.002),(.018,.157,.009),"Casting")
    p.finish()
    _collider_box(stage,FACILITY+"/FloorCollision",(0,-1,-.071),(28,24,.126))
    p=Parts(stage,FACILITY+"/PortalFrameAndCladding",m)
    p.box((0,6.81,1.00),(23.7,.16,2.00),"Building",.014)
    p.box((0,6.82,4.90),(23.7,.14,1.76),"Building",.012)
    p.box((11.66,.25,2.68),(.15,13.13,5.36),"Building",.012)
    # Shallow pressed ribs on metal siding, individual glazing panes and seals.
    for i in range(129):
        x=-11.62+i*.182
        p.box((x,6.726,4.91),(.042,.026,1.72),"Enamel",.005)
    for i in range(29):
        x=-11.48+i*.813
        p.box((x,6.77,2.985),(.782,.03,1.92),"Daylight",.006)
        p.box((x+.402,6.70,3.01),(.034,.070,2.08),"Column",.003)
    for z in (1.989,2.72,3.426,4.02):
        p.box((0,6.69,z),(23.53,.068,.042),"Column",.004)
    for x in (-9,-4.5,0,4.5,9):
        # H columns, base plates and head plates reveal structural assembly.
        for yy in (6.42,6.58):
            p.box((x,yy,2.86),(.29,.038,5.72),"Column",.006)
        p.box((x,6.50,2.86),(.039,.18,5.72),"Column")
        p.box((x,6.5,.055),(.45,.36,.11),"Casting",.013)
        for xx in (x-.152,x+.152):
            for yy in (6.38,6.62):
                _bolt(p,xx,yy,.113,'z',.019)
        p.box((x,.73,5.69),(.12,12.1,.235),"Column",.010)
        p.box((x,.73,5.535),(.274,12.1,.052),"Building",.005)
        p.box((x,.73,5.85),(.274,12.1,.047),"Building",.005)
        p.beam((x,6.49,4.66),(x,5.20,5.54),.114,.096,"Column")
        # Pitched top chord, posts and Warren diagonals under the foundry roof.
        # The upper chord shadows the monitor windows in the real shop.
        for j in range(8):
            yy=-4.65+j*1.34
            z0=5.96+.15*(1-abs(j-3.5)/4)
            p.beam((x,yy,5.70),(x,yy+1.34,z0),.044,.052,"Column")
            p.beam((x,yy+1.34,5.70),(x,yy+1.34,z0),.042,.048,"Column")
    for y in (-4.,-.9,2.3,5.4):
        p.box((0,y,5.91),(23.3,.075,.13),"Column")
    # Partial roof gives reflections and context; high exterior key lights can enter.
    for y in (1.1,3.9,6.45):
        p.box((0,y,6.12),(23.6,1.91,.044),"Building")
    for y in (2.52,5.22):
        for i in range(15):
            p.box((-10.5+i*1.48,y,6.14),(1.41,.54,.026),"Daylight")
    for y in (1.6,4.92):
        for x in (-6.70,-2.25,2.26,6.75):
            for xx in (x-.58,x+.58):
                p.rod((xx,y,5.52),(xx,y,4.93),.006,"Steel",8)
            p.box((x,y,4.89),(1.56,.184,.093),"Enamel",.013)
            p.box((x,y,4.836),(1.44,.137,.018),"LED",.006)
    # Closed-section flange crane beam and travelling hoist; all behind the cell.
    for z in (4.31,4.67):
        p.box((0,4.53,z),(14.75,.35,.064),"Crane",.009)
    p.box((0,4.53,4.49),(14.65,.196,.33),"Crane",.009)
    for j in range(24):
        p.box((-7.05+.61*j,4.415,4.49),(.019,.034,.31),"Crane")
    p.box((4.72,4.53,4.22),(.73,.47,.22),"Graphite",.026)
    p.rod((4.47,4.52,4.16),(4.99,4.52,4.16),.153,"CastIron",24)
    for dx in (-.06,.06):
        p.rod((4.75+dx,4.51,4.10),(4.75+dx,4.51,3.45),.009,"Hose",8)
    p.box((4.75,4.51,3.43),(.19,.086,.15),"Crane",.024)
    p.tube(bezier((4.75,4.51,3.4),(4.86,4.51,3.17),(4.55,4.51,3.17),(4.66,4.51,3.32)),.016,"Steel",10)
    # Overhead services attach to the building, not the casting machine.
    for i in range(3):
        yy=6.28-.135*i; zz=4.23+.10*i
        p.rod((-10,yy,zz),(10,yy,zz),.047 if i!=1 else .067,("Steel","DoorTrim","Steel")[i],16)
        for x in (-7.85,-3.35,1.15,5.65,8.9):
            p.rod((x-.020,yy,zz),(x+.020,yy,zz),.060 if i!=1 else .078,"CastIron",12)
    _front(p,-1.72,6.675,1.40,1.47,.295,"BaySign")
    p.finish()


def _service_hardware(stage,m):
    p=Parts(stage,MACHINE+"/HydraulicServices",m)
    # Two rigid hydraulic headers along the rear of the bed with saddle clamps
    # and flared-union elbows. Servicing lines are routed clear of the die travel.
    for j in range(2):
        y=.558+j*.071; z=.855+j*.066
        p.rod((-.84,y,z),(2.68,y,z),.019+j*.002,"Steel",16)
        for xx in (-.81,.45,1.43,2.63):
            p.rod((xx-.023,y,z),(xx+.023,y,z),.029,"Fastener",6)
        p.tube(bezier((2.68,y,z),(2.83,y,z),(2.83,y,1.037),(2.83,y,1.19)),.018,"Steel",12)
    # Oil-level sight gauge, filler/breather, filters and service labels.
    p.box((-2.915,-.721,.37),(.091,.024,.223),"Casting",.013)
    p.box((-2.915,-.742,.37),(.044,.010,.169),"Recess",.006)
    p.box((-2.915,-.750,.355),(.027,.009,.110),"Indicator",.005)
    for zz in (.30,.35,.40,.45):
        p.box((-2.883,-.742,zz),(.014,.007,.003),"Alloy")
    p.profile((2.79,-.39,.717),(2.79,-.39,.817),[(0,.035),(.32,.036),(.39,.046),(.85,.046),(1,.032)],"CastIron",16)
    for xx in (2.15,2.35):
        p.profile((xx,.48,.807),(xx,.48,1.13),[(0,.035),(.09,.054),(.82,.054),(.90,.060),(1,.055)],"DoorTrim",20)
        p.rod((xx,.48,1.125),(xx,.48,1.146),.032,"Fastener",6)
    # Local mechanical pressure gauge on a stand, with pointer behind the rim.
    xx,yy,zz=2.59,-.361,1.51
    p.rod((xx,yy,1.35),(xx,yy,zz-.060),.014,"Brass",10)
    p.rod((xx,yy,zz),(xx,yy-.038,zz),.064,"Steel",24)
    p.rod((xx,yy-.037,zz),(xx,yy-.041,zz),.054,"Enamel",24)
    for k in range(9):
        a=math.radians(-35+k*30)
        p.beam((xx+math.cos(a)*.040,yy-.044,zz+math.sin(a)*.040),
               (xx+math.cos(a)*.049,yy-.044,zz+math.sin(a)*.049),.0025,.003,"Graphite")
    p.beam((xx,yy-.046,zz),(xx-.035,yy-.046,zz+.017),.003,.003,"Stop")
    p.rod((xx,yy-.045,zz),(xx,yy-.051,zz),.005,"CastIron",10)
    p.finish()


def _fence(p, start, end):
    x1,y1=start; x2,y2=end; length=math.hypot(x2-x1,y2-y1)
    ux,uy=(x2-x1)/length,(y2-y1)/length
    bays=max(1,round(length/1.38)); step=length/bays
    def pos(d,z): return (x1+ux*d,y1+uy*d,z)
    for i in range(bays+1):
        d=i*step
        p.box(pos(d,.742),(.058,.058,1.48),"Lacquer",.007)
        p.box(pos(d,.035),(.127,.127,.059),"CastIron",.006)
        p.box(pos(d,1.49),(.06,.06,.026),"Recess",.006)
    for i in range(bays):
        a=i*step+.045; b=(i+1)*step-.045
        for z in (.15,1.42):
            p.beam(pos(a,z),pos(b,z),.027,.028,"Graphite")
        n=max(1,round((b-a)/.082))
        for j in range(n+1):
            d=a+(b-a)*j/n
            p.rod(pos(d,.15),pos(d,1.42),.0028,"Graphite",6)
        for j in range(1,11):
            z=.15+j*.118
            p.rod(pos(a,z),pos(b,z),.003,"Graphite",6)


def _cell_periphery(stage,m):
    p=Parts(stage,FACILITY+"/Safeguards",m)
    _fence(p,(-3.89,-1.37),(-3.89,2.76))
    _fence(p,(-3.89,2.76),(3.72,2.76))
    _fence(p,(3.72,.91),(3.72,2.76))
    # Open/parked gate on the far side of the service approach.
    _fence(p,(-3.89,-1.37),(-3.05,-.52))
    p.finish()


def _workshop(stage,m):
    """The occupied bays beyond the guard, visible from both sides of the cell."""
    p=Parts(stage,FACILITY+"/EndWalls",m)
    # West wall wraps the work floor. The west-facing camera previously saw sky
    # below the roof line where this building gable should stand.
    p.box((-10.75,.00,2.88),(.18,19.00,5.76),"Building",.010)
    p.box((0,-9.43,2.91),(22,.14,5.82),"Building",.010)
    for yy in (-6.5,-2.2,2.1,6.42):
        p.box((-10.62,yy,2.84),(.25,.24,5.68),"Column",.012)
        p.box((-10.60,yy,.085),(.45,.41,.17),"Casting",.010)
        p.beam((-10.56,yy,4.71),(-9.40,yy,5.61),.097,.128,"Column")
    for i in range(22):
        yy=-7.9+i*.678
        p.box((-10.62,yy,3.51),(.030,.64,1.28),"Daylight")
        p.box((-10.596,yy+.329,3.53),(.050,.029,1.32),"Column")
    for z in (2.89,3.52,4.17):
        p.box((-10.57,-.715,z),(.076,14.98,.044),"Column",.005)
    # Roll-up door and bolted tracks toward the west material aisle.
    p.box((-10.59,.16,1.58),(.095,3.22,3.15),"Graphite",.025)
    for i in range(29):
        p.box((-10.525,.16,.079+i*.103),(.086,3.02,.090),"Building",.010)
    for yy in (-1.43,1.75):
        p.box((-10.47,yy,1.57),(.16,.090,3.14),"Column",.010)
    p.box((-10.45,.16,3.22),(.30,3.38,.26),"Column",.027)
    # Far east wall faces the overall shot. An emergency exit, kick plate and stop
    # posts add scale against the large, matte wall.
    p.box((11.54,2.84,1.14),(.058,1.15,2.28),"Column",.014)
    p.box((11.501,2.84,1.125),(.036,1.01,2.14),"Petrol",.011)
    p.box((11.479,2.84,.22),(.018,.90,.32),"Steel")
    p.box((11.455,2.84,1.07),(.075,.76,.044),"Alloy",.007)
    for yy in (2.13,3.55):
        p.rod((11.12,yy,.0),(11.12,yy,.62),.055,"Crane",12)
        p.rod((11.12,yy,.47),(11.12,yy,.54),.057,"Graphite",12)
    # A U-section cable tray with visible rungs and three wire bundles.
    for z in (2.15,2.27):
        p.box((0,6.24,z),(20,.036,.031),"Steel")
        p.box((0,6.49,z),(20,.036,.031),"Steel")
    for i in range(78):
        xx=-9.95+i*.255
        p.box((xx,6.37,2.16),(.020,.28,.018),"Steel")
    for yi in range(3):
        p.rod((-10,6.28+.058*yi,2.208),(10,6.28+.058*yi,2.208),.016,"Hose",8)
    for x in (-6.4,-3.3,.22,4.37,8.85):
        p.rod((x,6.425,.32),(x,6.425,2.19),.015,"Steel",10)
        p.box((x,6.385,1.16),(.190,.089,.286),"Enamel",.018)
    p.finish()
    p=Parts(stage,FACILITY+"/MaintenanceAndStorage",m)
    # A rolling tool chest on real casters. Handles are horizontal, recessed.
    x,y=-3.62,3.78
    p.box((x,y,.57),(1.02,.51,.74),"Petrol",.027)
    p.box((x,y,.961),(1.074,.56,.066),"Recess",.015)
    for j in range(6):
        zz=.287+j*.105
        p.box((x,y-.267,zz),(.894,.032,.090),"Turquoise",.008)
        p.box((x,y-.294,zz+.028),(.78,.032,.012),"Alloy",.003)
    for dx in (-.385,.385):
        for dy in (-.178,.178):
            p.box((x+dx,y+dy,.174),(.11,.09,.11),"Steel",.009)
            p.rod((x+dx,y+dy-.047,.088),(x+dx,y+dy+.047,.088),.078,"Hose")
            p.rod((x+dx,y+dy-.050,.088),(x+dx,y+dy+.050,.088),.030,"Steel",12)
    # Fixed service bench, guides and two unfinished alloy samples on the top.
    bx,by=-1.30,4.72
    for dx in (-.79,.79):
        for dy in (-.36,.36):
            p.box((bx+dx,by+dy,.464),(.056,.056,.93),"DoorTrim",.006)
    p.box((bx,by,.93),(1.80,.90,.066),"Casting",.013)
    p.box((bx,by,.327),(1.62,.75,.044),"Building",.006)
    p.box((bx,by+.424,1.011),(1.81,.044,.164),"Steel",.008)
    for j in range(2):
        sx=bx-.45+j*.54; sy=by-.07
        p.box((sx,sy,.995),(.32,.239,.060),"Alloy",.020)
        for k in range(4):
            p.box((sx-.104+k*.070,sy,1.043),(.018,.205,.062),"Alloy",.006)
        p.rod((sx+.14,sy+.083,1.001),(sx+.14,sy+.083,1.064),.029,"Steel",12)
    # Four orange legs and galvanised shelves of a material rack. Cast aluminium
    # ingots sit in short staggered stacks on hardwood dunnage.
    for rx,ry in ((-6.12,4.90),(6.17,5.14)):
        for dx in (-1.10,1.10):
            for dy in (-.44,.44):
                p.box((rx+dx,ry+dy,1.14),(.067,.067,2.28),"Crane",.007)
                for u in range(13):
                    p.box((rx+dx,ry+dy-.035,.26+u*.133),(.013,.004,.029),"Recess")
        for level in (.16,1.04,1.93):
            p.box((rx,ry,level),(2.27,.96,.065),"Steel",.008)
            p.box((rx,ry-.46,level-.036),(2.27,.055,.10),"Petrol",.004)
            for stack in range(2):
                for iy in range(3):
                    for iz in range(2):
                        xx=rx-.59+stack*1.13+(iy%2)*.033
                        yy=ry-.255+.255*iy
                        p.box((xx,yy,level+.079+iz*.100),(.755,.169,.10),"Alloy",.022)
        p.beam((rx-1.08,ry+.45,.21),(rx+1.08,ry+.45,1.89),.027,.026,"Steel")
    # Flared-bin work-in-process totes at the handoff aisle.
    for sx,sy in ((3.60,4.19),(4.67,4.19)):
        p.box((sx,sy,.172),(.86,.70,.18),"Column",.018)
        for sign in (-1,1):
            p.box((sx+sign*.41,sy,.40),(.058,.72,.46),"Enamel",.009)
            p.box((sx,sy+sign*.33,.40),(.82,.061,.46),"Enamel",.009)
            p.box((sx,sy+sign*.34,.634),(.92,.068,.054),"DoorTrim",.008)
        for ci in range(6):
            cx=sx-.254+(ci%3)*.245; cy=sy-.156+(ci//3)*.269
            p.box((cx,cy,.56),(.18,.21,.12),"Alloy",.026)
            p.rod((cx,cy,.576),(cx,cy,.666),.055,"Casting",14)
    # Wall-mounted fire extinguishers: pinned handle, gauge and rubber hose.
    for x in (-4.19,3.88):
        y=6.06
        p.box((x,y+.126,.83),(.18,.085,.46),"CastIron",.012)
        p.profile((x,y,.40),(x,y,1.05),[(0,.060),(.05,.088),(.84,.088),(.93,.078),(1,.026)],"Stop",20)
        p.rod((x,y,1.04),(x,y,1.105),.024,"Brass",12)
        p.beam((x-.004,y,1.076),(x+.116,y,1.105),.018,.025,"Graphite")
        p.tube(bezier((x+.009,y,1.062),(x+.219,y,1.10),(x+.16,y,.67),(x+.13,y,.51)),.010,"Hose",8)
        p.box((x,y-.09,.735),(.117,.012,.169),"Enamel",.008)
    p.finish()
    p=Parts(stage,FACILITY+"/CoveredHoldingFurnace",m)
    x,y=1.83,1.57
    p.box((x,y,.132),(1.25,1.06,.221),"Graphite",.036)
    p.profile((x,y,.24),(x,y,1.19),[(0,.427),(.07,.514),(.13,.536),(.87,.536),(.98,.515),(1,.492)],
              "Furnace",36)
    for z in (.35,.865,1.13):
        p.rod((x,y,z),(x,y,z+.032),.543,"Steel",32)
    p.rod((x,y,1.19),(x,y,1.24),.48,"Refractory",36)
    p.profile((x,y,1.24),(x,y,1.335),[(0,.488),(.32,.47),(.71,.328),(1,.246)],"CastIron",36)
    p.box((x+.34,y+.202,1.302),(.28,.207,.092),"CastIron",.019)
    p.rod((x+.16,y+.08,1.285),(x+.16,y+.08,1.395),.031,"Steel",12)
    for i in range(10):
        theta=i*math.tau/10
        xx=x+.514*math.cos(theta); yy=y+.514*math.sin(theta)
        p.box((xx,yy,.72),(.045,.045,.65),"DoorTrim",.005)
    # Covered refractory transfer trough, aimed at the shot loading end.
    p.beam((1.50,1.16,1.255),(.67,.15,1.38),.122,.108,"CastIron")
    p.beam((1.50,1.16,1.317),(.67,.15,1.441),.091,.064,"Refractory")
    p.finish()
    p=Parts(stage,FACILITY+"/ExtractionDuct",m)
    p.box((.16,1.15,2.74),(1.96,1.01,.13),"Graphite",.034)
    p.box((.16,1.26,2.88),(1.43,.77,.20),"Steel",.035)
    p.box((.16,1.36,3.05),(.83,.55,.19),"Steel",.034)
    p.rod((.16,1.36,3.10),(.16,1.36,3.58),.194,"Steel",28)
    curve=bezier((.16,1.36,3.56),(.16,1.36,3.89),(.16,1.56,3.95),(.16,1.88,3.95))
    p.tube(curve,.194,"Steel",24)
    p.rod((.16,1.88,3.95),(.16,6.67,3.95),.194,"Steel",28)
    for yy in (2.04,2.98,3.92,4.86,5.80):
        p.rod((.16,yy-.014,3.95),(.16,yy+.014,3.95),.203,"CastIron",24)
        p.beam((-.08,yy,5.53),(-.08,yy,3.85),.015,.015,"Steel")
        p.beam((.40,yy,5.53),(.40,yy,3.85),.015,.015,"Steel")
        p.box((.16,yy,3.742),(.51,.023,.024),"Steel")
    p.finish()
