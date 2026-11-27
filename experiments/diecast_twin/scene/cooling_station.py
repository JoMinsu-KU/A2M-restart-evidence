"""Original metric cooling station geometry, authored directly in OpenUSD."""
import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from pxr import Gf, Sdf, UsdGeom, UsdShade


ROOT = "/World/Cooling"
MAT = "/World/Cooling/Materials"


def _unit(v):
    return Gf.Vec3d(*v).GetNormalized()


class Station:
    def __init__(self, stage, asset_dir):
        self.stage = stage
        self.asset_dir = Path(asset_dir)
        self.asset_dir.mkdir(parents=True, exist_ok=True)
        UsdGeom.Xform.Define(stage, ROOT)
        self.materials = {}
        for key, color, metal, rough in (
            ("shell", (.47,.51,.51), .32,.32), ("teal", (.023,.17,.17), .45,.33),
            ("rubber", (.023,.025,.028), .10,.59), ("black", (.043,.049,.055), .55,.33),
            ("inox", (.58,.63,.64), .86,.27), ("alloy", (.34,.38,.41), .76,.39),
            ("brass", (.63,.39,.12), .74,.31), ("red", (.53,.040,.024), .15,.34),
            ("blue", (.025,.115,.34), .16,.37), ("white", (.79,.83,.81), .18,.36),
            ("amber", (.95,.43,.047), .14,.32)):
            self.materials[key] = self.material(key,color,metal,rough)

    def material(self, key, color, metallic, roughness):
        m = UsdShade.Material.Define(self.stage,f"{MAT}/{key}")
        s = UsdShade.Shader.Define(self.stage,str(m.GetPath())+"/Surface")
        s.CreateIdAttr("UsdPreviewSurface")
        s.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*color))
        s.CreateInput("metallic", Sdf.ValueTypeNames.Float).Set(metallic)
        s.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(roughness)
        m.CreateSurfaceOutput().ConnectToSource(s.ConnectableAPI(),"surface")
        return m

    def bind(self, g, name):
        UsdShade.MaterialBindingAPI.Apply(g.GetPrim()).Bind(self.materials[name])
        return g

    def box(self, path, position, size, mat):
        cube=UsdGeom.Cube.Define(self.stage,ROOT+"/"+path)
        cube.CreateSizeAttr(1.)
        cube.AddTranslateOp().Set(Gf.Vec3d(*position))
        cube.AddScaleOp().Set(Gf.Vec3f(*size))
        return self.bind(cube,mat)

    def rod(self,path,a,b,radius,mat,facets=32):
        return self.tube(path,[a,b],radius,mat,facets)

    def tube(self,path,points,radius,mat,facets=14):
        """Smooth native mesh hose with parallel transported cross section."""
        pts=[Gf.Vec3d(*p) for p in points]
        rings=[]; normals=[]; indices=[]
        previous=None
        for i,p in enumerate(pts):
            axis=(pts[min(i+1,len(pts)-1)]-pts[max(i-1,0)]).GetNormalized()
            seed=previous if previous is not None else (Gf.Vec3d(0,0,1) if abs(axis[2])<.88 else Gf.Vec3d(0,1,0))
            side=(seed-Gf.Dot(seed,axis)*axis).GetNormalized()
            other=Gf.Cross(axis,side)
            for j in range(facets):
                angle=2*math.pi*j/facets
                n=math.cos(angle)*side+math.sin(angle)*other
                rings.append(Gf.Vec3f(p+radius*n)); normals.append(Gf.Vec3f(n))
            previous=side
        for i in range(len(pts)-1):
            for j in range(facets):
                k=(j+1)%facets
                indices.extend([i*facets+j,i*facets+k,(i+1)*facets+k,(i+1)*facets+j])
        count=len(indices)//4
        mesh=UsdGeom.Mesh.Define(self.stage,ROOT+"/"+path)
        mesh.CreatePointsAttr(rings)
        mesh.CreateFaceVertexCountsAttr([4]*count+[facets]*2)
        mesh.CreateFaceVertexIndicesAttr(indices+list(reversed(range(facets)))+list(range(len(rings)-facets,len(rings))))
        mesh.CreateNormalsAttr(normals); mesh.SetNormalsInterpolation("vertex")
        mesh.CreateSubdivisionSchemeAttr("none")
        return self.bind(mesh,mat)

    def hose(self,path,points,radius,mat):
        # Catmull-Rom centerline keeps fittings tangent to the hose ends.
        knots=[Gf.Vec3d(*p) for p in points]
        curve=[]
        for i in range(len(knots)-1):
            a,b,c,d=(knots[max(0,i-1)],knots[i],knots[i+1],knots[min(i+2,len(knots)-1)])
            for j in range(9):
                t=j/9
                curve.append(.5*(2*b+(-a+c)*t+(2*a-5*b+4*c-d)*t*t+(-a+3*b-3*c+d)*t*t*t))
        self.tube(path,curve+[knots[-1]],radius,mat)

    def meter_display(self, name, x, y, z):
        for key,col,emit in [("lcd",(.014,.042,.045),None),("digits",(.22,.90,.66),(.12,.62,.39))]:
            if key not in self.materials:
                self.materials[key]=self.material(key,col,.04,.31)
                if emit:
                    sh=UsdShade.Shader.Get(self.stage,f"{MAT}/{key}/Surface")
                    sh.CreateInput("emissiveColor",Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*emit))
        self.box(name+"/LCD/Glass",(x,y,z),(.098,.004,.039),"lcd")
        for i in range(3):
            xc=x+(i-1)*.027
            for segment,(dx,dz,w,h) in enumerate([
                (0,.014,.016,.003),(.009,.007,.003,.012),(.009,-.007,.003,.012),
                (0,-.014,.016,.003),(-.009,-.007,.003,.012),(-.009,.007,.003,.012),
                (0,0,.016,.003)]):
                g=self.box(f"{name}/LCD/D{i}/S{segment}",(xc+dx,y-.003,dz+z),(w,.001,h),"digits")
                g.CreateVisibilityAttr("inherited" if segment==6 else "invisible")
        self.box(name+"/LCD/Decimal",(x-.013,y-.003,z-.014),(.003,.001,.003),"digits")

    def label(self,name,c,w,h,lines,bg=(22,40,42),fg=(239,241,232),accent=(237,160,55)):
        # Engraved plates and instrument labels face the aisle (-Y).
        width=800; height=max(100,round(width*h/w))
        img=Image.new("RGB",(width,height),bg); draw=ImageDraw.Draw(img)
        draw.rectangle((0,0,round(width*.016),height),fill=accent)
        lineh=(height*.86)/len(lines)
        for i,line in enumerate(lines):
            pts=max(12,int(lineh*.78))
            for fontname in ["C:/Windows/Fonts/bahnschrift.ttf","DejaVuSans.ttf"]:
                try:
                    font=ImageFont.truetype(fontname,pts)
                    break
                except OSError:
                    font=ImageFont.load_default()
            while draw.textlength(line,font=font)>width*.9 and pts>12 and hasattr(font,"font_variant"):
                pts-=2; font=font.font_variant(size=pts)
            draw.text((width*.045,height*.04+i*lineh),line,font=font,fill=fg,stroke_width=0)
        filename="plate_"+name+".png"
        img.save(self.asset_dir/filename)
        m=self.material("label_"+name,(.7,.7,.7),.10,.42)
        s=UsdShade.Shader.Get(self.stage,str(m.GetPath())+"/Surface")
        uv=UsdShade.Shader.Define(self.stage,str(m.GetPath())+"/UV")
        uv.CreateIdAttr("UsdPrimvarReader_float2"); uv.CreateInput("varname",Sdf.ValueTypeNames.Token).Set("st")
        tex=UsdShade.Shader.Define(self.stage,str(m.GetPath())+"/Texture")
        tex.CreateIdAttr("UsdUVTexture"); tex.CreateInput("file",Sdf.ValueTypeNames.Asset).Set("./assets/station/"+filename)
        tex.CreateInput("sourceColorSpace",Sdf.ValueTypeNames.Token).Set("sRGB")
        tex.CreateInput("st",Sdf.ValueTypeNames.Float2).ConnectToSource(uv.ConnectableAPI(),"result")
        s.GetInput("diffuseColor").ConnectToSource(tex.ConnectableAPI(),"rgb")
        x,y,z=c
        g=UsdGeom.Mesh.Define(self.stage,ROOT+"/Labels/"+name)
        g.CreatePointsAttr([(x-w/2,y,z-h/2),(x+w/2,y,z-h/2),(x+w/2,y,z+h/2),(x-w/2,y,z+h/2)])
        g.CreateFaceVertexCountsAttr([4]); g.CreateFaceVertexIndicesAttr([0,1,2,3]);g.CreateSubdivisionSchemeAttr("none")
        UsdGeom.PrimvarsAPI(g).CreatePrimvar("st",Sdf.ValueTypeNames.TexCoord2fArray,"vertex").Set([(0,0),(1,0),(1,1),(0,1)])
        UsdShade.MaterialBindingAPI.Apply(g.GetPrim()).Bind(m)


def build_cooling(stage, asset_dir, die_face_y=-.235, die_port_x=.085):
    s=Station(stage,asset_dir)
    # Self-contained water temperature control unit: inlet strainer, rear headers,
    # electrical cabinet, service hatch, louvers, rubber mounts and identification.
    x,y=2.12,-1.45
    s.box("TCU/Plinth",(x,y,.135),(.74,.58,.13),"black")
    s.box("TCU/Chassis",(x,y,.70),(.70,.54,1.02),"shell")
    s.box("TCU/Top",(x,y,1.22),(.73,.57,.045),"teal")
    s.box("TCU/FrontPanel",(x,y-.278,.70),(.65,.024,.96),"teal")
    s.box("TCU/ServiceDoor",(x,y-.302,.51),(.58,.022,.53),"shell")
    for k in range(13):
        s.box(f"TCU/Louver{k:02}",(x,y-.320,.30+k*.030),(.45,.025,.014),"black")
    for ix in (-1,1):
        for iy in (-1,1):
            fx,fy=x+ix*.29,y+iy*.21
            s.rod(f"TCU/Foot{ix+1}{iy+1}",(fx,fy,.020),(fx,fy,.09),.046,"rubber")
            s.rod(f"TCU/Adjust{ix+1}{iy+1}",(fx,fy,.08),(fx,fy,.16),.016,"inox")
    s.box("TCU/DisplayBezel",(x-.075,y-.307,1.015),(.39,.035,.21),"black")
    s.label("TCU",(x-.075,y-.33,1.019),.358,.18,["TEMPERATURE CONTROL","TCU-01    /    AUTO","SUPPLY  |  RETURN"],bg=(17,44,51),accent=(54,171,159))
    s.label("Tag",(x,y-.321,.79),.56,.076,["TCU-01     DIE TEMPERING WATER"],(212,210,193),(23,29,30))
    s.rod("TCU/StopBase",(x+.218,y-.295,1.02),(x+.218,y-.322,1.02),.046,"amber")
    s.rod("TCU/Stop",(x+.218,y-.321,1.02),(x+.218,y-.36,1.02),.029,"red")

    # Four outlets on a common manifold; two independently instrumented branches.
    cx,cy=.94,-1.18
    s.box("Stand/Tray",(cx,cy,.945),(.92,.35,.050),"inox")
    for i,xx in enumerate((cx-.36,cx+.36)):
        s.box(f"Stand/Leg{i}",(xx,cy,.46),(.046,.060,.9),"alloy")
        s.box(f"Stand/Foot{i}",(xx,cy,.025),(.13,.26,.04),"black")
    s.box("Stand/Tie",(cx,cy,.27),(.73,.045,.045),"alloy")
    for level,zz in enumerate((1.06,1.34)):
        s.box(f"Manifold/Header{level}",(cx,cy,zz),(.83,.12,.12),"alloy")
        for side in (0,1):
            xx=cx+(-.425 if side==0 else .425)
            s.rod(f"Manifold/Plug{level}{side}",(xx-.012,cy,zz),(xx+.012,cy,zz),.047,"brass",6)
    for i in range(4):
        name=f"C{i+1:02}"
        xx=cx-.30+.20*i
        s.rod(name+"/ValveStem",(xx,cy,1.38),(xx,cy,1.48),.018,"brass")
        s.box(name+"/ValveLever",(xx+.022,cy,1.495),(.118,.027,.019),"blue" if i%2==0 else "red")
        s.rod(name+"/Transmitter",(xx,cy,1.09),(xx,cy,1.29),.029,"inox")
        s.box(name+"/Flowmeter",(xx,cy-.069,1.208),(.104,.057,.147),"black")
        s.label(name,(xx,cy-.100,1.233),.091,.055,[name+"  /  FT","L/min"],accent=(60,167,160))
        if i<2:
            s.meter_display(name,xx,cy-.103,1.181)
        s.rod(name+"/Outlet",(xx,cy-.045,1.055),(xx,cy-.115,1.055),.025,"brass",6)
        if i<2:
            for j,(z,mat) in enumerate(((1.055,"blue"),(1.342,"red"))):
                # Both hose sets terminate on a fixed die service strip.  They
                # remain clear of the moving die throughout its travel.
                portx=die_port_x+.023*(i*2+j)
                portz=1.29+.10*j+.02*i
                s.hose(name+f"/Hose{j}",[(xx,cy-.09,z),(xx+.081,cy-.15,z-.012),(xx+.092,cy-.18,z-.21),
                    (portx+.22,-.91,.91+.03*i),(portx,-.62,1.03+.04*j),
                    (portx,die_face_y-.10,portz),(portx,die_face_y-.035,portz)],.015,mat)
                s.rod(name+f"/DieCoupler{j}",(portx,die_face_y-.08,portz),(portx,die_face_y,portz),.025,"brass",6)
        else:
            s.rod(name+"/Blank",(xx,cy-.104,1.055),(xx,cy-.13,1.055),.024,"black",6)
    s.label("Header",(cx,cy-.064,1.34),.65,.061,["DIE WATER     SUPPLY   /   RETURN"])
    for i,(z,mat) in enumerate(((.68,"black"),(.86,"rubber"))):
        s.hose(f"TCU/Main{i}",[(x-.35,y,z),(x-.47,y,z-.03),(1.54,-1.58,.58+i*.07),
            (1.41,-1.19,.78+i*.08),(1.43,cy,1.055+i*.28),(1.35,cy,1.055+i*.28)],.031,mat)
    return s
