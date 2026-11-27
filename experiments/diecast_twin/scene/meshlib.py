"""Small polygon tools used to author the original machine and building geometry."""
import itertools
import math
import os
from collections import defaultdict
from pathlib import Path

from pxr import Gf, Sdf, UsdGeom, UsdShade


def add(a, b):
    return tuple(x + y for x, y in zip(a, b))


def sub(a, b):
    return tuple(x - y for x, y in zip(a, b))


def mul(a, value):
    return tuple(x * value for x in a)


def dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def cross(a, b):
    return (a[1]*b[2] - a[2]*b[1], a[2]*b[0] - a[0]*b[2], a[0]*b[1] - a[1]*b[0])


def unit(a):
    length = math.sqrt(dot(a, a))
    return mul(a, 1.0 / length) if length else (0., 0., 1.)


def to_linear(rgb):
    def channel(v):
        v /= 255.
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
    return tuple(channel(v) for v in rgb)


class Finish:
    def __init__(self, stage, path, name, rgb, metal, rough, *, emission=None, texture=None, tiled=False):
        self.name = name
        self.rgb = to_linear(rgb)
        self.tiled = tiled
        self.material = UsdShade.Material.Define(stage, path + "/" + name)
        location = str(self.material.GetPath())
        model = UsdShade.Shader.Define(stage, location + "/Surface")
        model.CreateIdAttr("UsdPreviewSurface")
        color = model.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f)
        color.Set(self.rgb)
        model.CreateInput("metallic", Sdf.ValueTypeNames.Float).Set(metal)
        model.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(rough)
        if emission:
            model.CreateInput("emissiveColor", Sdf.ValueTypeNames.Color3f).Set(emission)
        if texture:
            reader = UsdShade.Shader.Define(stage, location + "/UV")
            reader.CreateIdAttr("UsdPrimvarReader_float2")
            reader.CreateInput("varname", Sdf.ValueTypeNames.Token).Set("st")
            reader.CreateOutput("result", Sdf.ValueTypeNames.Float2)
            image = UsdShade.Shader.Define(stage, location + "/Image")
            image.CreateIdAttr("UsdUVTexture")
            target_layer = stage.GetEditTarget().GetLayer().realPath
            relative = os.path.relpath(texture, Path(target_layer).parent) if target_layer else str(texture)
            image.CreateInput("file", Sdf.ValueTypeNames.Asset).Set(Sdf.AssetPath(relative.replace(os.sep, "/")))
            image.CreateInput("sourceColorSpace", Sdf.ValueTypeNames.Token).Set("sRGB")
            image.CreateInput("wrapS", Sdf.ValueTypeNames.Token).Set("repeat")
            image.CreateInput("wrapT", Sdf.ValueTypeNames.Token).Set("repeat")
            image.CreateInput("st", Sdf.ValueTypeNames.Float2).ConnectToSource(reader.ConnectableAPI(), "result")
            image.CreateOutput("rgb", Sdf.ValueTypeNames.Float3)
            color.ConnectToSource(image.ConnectableAPI(), "rgb")
        model.CreateOutput("surface", Sdf.ValueTypeNames.Token)
        self.material.CreateSurfaceOutput().ConnectToSource(model.ConnectableAPI(), "surface")


class Buffer:
    """One indexed mesh per subassembly and finish; no per-fastener USD overhead."""
    def __init__(self):
        self.points, self.counts, self.indices, self.normals, self.uvs = [], [], [], [], []

    def face(self, points, normals=None, uv=None):
        first = len(self.points)
        self.points.extend(points)
        self.counts.append(len(points))
        self.indices.extend(range(first, first + len(points)))
        normal = unit(cross(sub(points[1], points[0]), sub(points[2], points[0])))
        self.normals.extend(normals or [normal] * len(points))
        if uv:
            self.uvs.extend(uv)


class Parts:
    def __init__(self, stage, path, finishes):
        self.stage, self.path, self.finishes = stage, path, finishes
        self.buffers = defaultdict(Buffer)
        UsdGeom.Xform.Define(stage, path)

    def box(self, center, size, name, bevel=.0):
        half = tuple(v / 2. for v in size)
        radius = min(bevel, .43 * min(size))
        if not radius:
            for axis in range(3):
                a, b = (axis + 1) % 3, (axis + 2) % 3
                for direction in (-1, 1):
                    points = []
                    for u, v in ((-1,-1),(1,-1),(1,1),(-1,1)):
                        p = list(center)
                        p[axis] += direction * half[axis]
                        p[a] += u * half[a]
                        p[b] += v * half[b]
                        points.append(p)
                    self.buffers[name].face(points if direction > 0 else points[::-1])
            return
        signs = list(itertools.product((-1,1), repeat=3))
        verts = {(s, a): tuple(center[i] + s[i] * (half[i] - (0 if i == a else radius))
                                 for i in range(3)) for s in signs for a in range(3)}
        def face(keys):
            pts = [verts[k] for k in keys]
            n = cross(sub(pts[1], pts[0]), sub(pts[2], pts[0]))
            if dot(n, sub(pts[0], center)) < 0:
                pts.reverse()
            self.buffers[name].face(pts)
        for axis in range(3):
            a,b = (axis+1)%3,(axis+2)%3
            for direction in (-1,1):
                keys=[]
                for i,j in ((-1,-1),(1,-1),(1,1),(-1,1)):
                    v=[0,0,0]; v[axis]=direction; v[a]=i; v[b]=j
                    keys.append((tuple(v),axis))
                face(keys)
            for i,j in itertools.product((-1,1), repeat=2):
                v=[0,0,0]; v[a]=i; v[b]=j
                v[axis]=-1; lo=tuple(v)
                v[axis]=1; hi=tuple(v)
                face([(lo,a),(lo,b),(hi,b),(hi,a)])
        for s in signs:
            face([(s,0),(s,1),(s,2)])

    def profile(self, start, end, rings, name, sides=20, smooth=True):
        """Lathe axial profile given (distance fraction, radius) along start->end."""
        axis = unit(sub(end, start))
        basis = (0, 1, 0) if abs(axis[1]) < .9 else (0, 0, 1)
        u = unit(cross(axis, basis)); v = cross(axis,u)
        dirs = [add(mul(u,math.cos(i*math.tau/sides)),mul(v,math.sin(i*math.tau/sides))) for i in range(sides)]
        scale = sub(end,start)
        circles = [[add(add(start,mul(scale,t)),mul(direction,r)) for direction in dirs] for t,r in rings]
        out = self.buffers[name]
        out.face(circles[0][::-1]); out.face(circles[-1])
        for idx,(p,q) in enumerate(zip(circles,circles[1:])):
            dx = math.sqrt(dot(scale,scale)) * (rings[idx+1][0]-rings[idx][0])
            dr = rings[idx+1][1]-rings[idx][1]
            ns = [unit(sub(mul(d,dx),mul(axis,dr))) for d in dirs]
            for j in range(sides):
                k=(j+1)%sides
                out.face([p[j],p[k],q[k],q[j]], [ns[j],ns[k],ns[k],ns[j]] if smooth else None)

    def rod(self, start, end, r, name, sides=16):
        self.profile(start,end,[(0,r),(1,r)],name,sides,sides>8)

    def tube(self, path, radius, name, sides=10):
        """A continuous tube with bisector rings at bends (use sampled control curves)."""
        tangents = [unit(sub(path[min(i+1,len(path)-1)],path[max(i-1,0)])) for i in range(len(path))]
        u = unit(cross(tangents[0], (0,0,1) if abs(tangents[0][2])<.9 else (0,1,0)))
        circles, normals = [], []
        for p,t in zip(path,tangents):
            u=unit(sub(u,mul(t,dot(u,t)))); v=cross(t,u)
            ds=[add(mul(u,math.cos(i*math.tau/sides)),mul(v,math.sin(i*math.tau/sides))) for i in range(sides)]
            circles.append([add(p,mul(d,radius)) for d in ds]); normals.append(ds)
        out=self.buffers[name]
        for a in range(len(circles)-1):
            for j in range(sides):
                k=(j+1)%sides
                out.face([circles[a][j],circles[a][k],circles[a+1][k],circles[a+1][j]],
                         [normals[a][j],normals[a][k],normals[a+1][k],normals[a+1][j]])
        out.face(circles[0][::-1]); out.face(circles[-1])

    def beam(self, p, q, width, depth, name):
        t=unit(sub(q,p)); seed=(0,1,0) if abs(t[1])<.9 else (1,0,0)
        u=mul(unit(cross(t,seed)), width/2); v=mul(unit(cross(t,u)),depth/2)
        ring=[add(mul(u,i),mul(v,j)) for i,j in ((-1,-1),(1,-1),(1,1),(-1,1))]
        a,b = [add(p,s) for s in ring],[add(q,s) for s in ring]
        buf=self.buffers[name]; buf.face(a[::-1]); buf.face(b)
        for j in range(4):
            k=(j+1)%4; buf.face([a[j],a[k],b[k],b[j]])

    def panel(self, corners, name, uv=((0,0),(1,0),(1,1),(0,1))):
        self.buffers[name].face(corners,uv=uv)

    def finish(self):
        for name,b in self.buffers.items():
            mat=self.finishes[name]
            mesh=UsdGeom.Mesh.Define(self.stage,self.path+"/"+name)
            mesh.CreatePointsAttr(b.points)
            mesh.CreateFaceVertexCountsAttr(b.counts)
            mesh.CreateFaceVertexIndicesAttr(b.indices)
            mesh.CreateNormalsAttr(b.normals)
            mesh.SetNormalsInterpolation(UsdGeom.Tokens.vertex)
            mesh.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)
            mesh.CreateExtentAttr(UsdGeom.PointBased.ComputeExtent(b.points))
            mesh.CreateDisplayColorAttr([mat.rgb])
            if mat.tiled:
                # Factory finish maps repeat in physical space. Choose the most
                # face-on projection for each polygon; feature scale stays in metres.
                coords=[]; offset=0
                for count in b.counts:
                    normal=b.normals[offset]
                    drop=max(range(3),key=lambda k:abs(normal[k]))
                    a,c=[k for k in range(3) if k != drop]
                    coords.extend((pt[a]*2.3,pt[c]*2.3) for pt in b.points[offset:offset+count])
                    offset+=count
                b.uvs=coords
            if b.uvs:
                assert len(b.points)==len(b.uvs), "Textured material mixed with non-UV mesh: "+name
                UsdGeom.PrimvarsAPI(mesh).CreatePrimvar("st",Sdf.ValueTypeNames.TexCoord2fArray,UsdGeom.Tokens.vertex).Set(b.uvs)
            UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(mat.material)
        self.buffers.clear()


def bezier(a,b,c,d,n=14):
    return [tuple((1-t)**3*a[k] + 3*(1-t)**2*t*b[k] + 3*(1-t)*t*t*c[k] + t**3*d[k]
                  for k in range(3)) for t in (j/(n-1) for j in range(n))]
