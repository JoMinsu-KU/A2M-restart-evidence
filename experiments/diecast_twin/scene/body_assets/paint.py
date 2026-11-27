"""Author original concrete and cell-equipment decals. Run only to regenerate artwork."""
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

BASE = Path(__file__).parent
FONT_DIR = Path("C:/Windows/Fonts")


def lettering(size,bold=False,mono=False):
    for name in (("consolab.ttf" if bold else "consola.ttf") if mono else
                 ("segoeuib.ttf" if bold else "segoeui.ttf"), "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(str(FONT_DIR/name) if (FONT_DIR/name).exists() else name,size)
        except OSError:
            pass
    return ImageFont.load_default()


def generate():
    rng=np.random.default_rng(348)
    size=768
    def tile(scale):
        # Wrapped pixel rows/columns produce a continuous texture across repeat seams.
        a=rng.normal(128,36,(scale,scale)).clip(0,255).astype('uint8')
        a=np.pad(a,((1,1),(1,1)),mode='wrap')
        image=Image.fromarray(a).resize(((scale+2)*size//scale,(scale+2)*size//scale),Image.Resampling.BICUBIC)
        edge=size//scale
        return np.asarray(image.crop((edge,edge,edge+size,edge+size))).astype('float32')-128
    field=tile(6)*.12+tile(24)*.11+tile(128)*.10+rng.normal(0,3.2,(size,size))
    floor=np.stack([field+v for v in (125,130,126)],axis=-1).clip(0,255).astype('uint8')
    Image.fromarray(floor).save(BASE/'slab.jpg',quality=86,optimize=True)
    # Small density differences imitate painted castings, bead-blasted steel and
    # axial polishing. These are original stochastic textures rather than photographs.
    for name,base,strength in (
            ("CastIron",(73,84,83),5.5),("Casting",(108,116,110),5.0),
            ("Rails",(175,186,186),1.6),("Petrol",(45,107,107),2.5),
            ("Enamel",(200,208,199),2.0),("Furnace",(131,139,132),5.2)):
        ngr=rng.normal(0,strength,(size,size))
        if name=="Rails":
            ngr+=rng.normal(0,3.4,(size,1))
        matnoise=tile(6)*.036+tile(24)*.035+tile(128)*.058+ngr
        data=np.stack([matnoise+v for v in base],axis=-1).clip(0,255).astype('uint8')
        im=Image.fromarray(data)
        dr=ImageDraw.Draw(im)
        if name in ("Casting","CastIron","Furnace","Rails"):
            for _ in range(110 if name!="Rails" else 26):
                x,y=rng.integers(5,size-15,2); ln=int(rng.integers(3,25))
                dcol=int(rng.integers(-23,13)); color=tuple(max(0,min(255,v+dcol)) for v in base)
                dr.line((x,y,x+ln,y+int(rng.integers(-2,3))),fill=color,width=1)
        im.save(BASE/(name+".jpg"),quality=86,optimize=True)
    def canvas(name,size,bg):
        im=Image.new('RGB',size,bg)
        return im,ImageDraw.Draw(im)
    def line(draw,xy,txt,size,color,bold=False,mono=False):
        draw.text(xy,txt,font=lettering(size,bold,mono),fill=color,stroke_width=0)
    im,d=canvas('id',(940,256),(24,45,49))
    d.rectangle((0,0,15,256),fill=(52,172,150))
    line(d,(38,7),'DC-250',136,(232,237,232),True)
    line(d,(47,175),'COLD CHAMBER     /     CASTING CELL 01',32,(189,204,200),True)
    im.save(BASE/'machine_id.png',optimize=True)
    im,d=canvas('hazard',(384,256),(239,184,34))
    d.rounded_rectangle((6,6,378,249),radius=10,outline=(35,33,29),width=6)
    d.polygon([(40,158),(111,36),(183,158)],fill=(34,34,29))
    d.polygon([(59,148),(111,59),(163,148)],fill=(248,196,39))
    d.polygon([(102,83),(119,83),(115,125),(106,125)],fill=(38,37,31))
    d.ellipse((105,132,117,144),fill=(38,37,31))
    line(d,(195,67),'DANGER',35,(29,29,25),True)
    line(d,(31,173),'CLAMPING AREA',36,(34,34,27),True)
    im.save(BASE/'hazard.png',optimize=True)
    im,d=canvas('spec',(620,320),(174,181,180))
    line(d,(20,13),'DIE CASTING MACHINE',44,(31,39,40),True)
    line(d,(22,77),'EQUIPMENT TAG   /   DC-250-01',25,(42,50,49),True,True)
    for i,(a,b) in enumerate([('PROCESS','COLD CHAMBER'),('ASSET','A2M / CELL 01'),('SERVICE','DIE COOLING')]):
        y=133+i*54
        d.line((21,y-8,597,y-8),fill=(67,78,77),width=3)
        line(d,(23,y),a,24,(44,48,48),True,True)
        line(d,(214,y),b,24,(40,49,49),False,True)
    for x in (10,610):
        for y in (10,310):
            d.ellipse((x-3,y-3,x+3,y+3),fill=(45,50,49))
    im.save(BASE/'dataplate.png',optimize=True)
    im,d=canvas('hmi',(700,450),(19,34,43))
    d.rectangle((0,0,700,62),fill=(39,78,83))
    line(d,(19,9),'DC-250   |   Maintenance',31,(225,236,228),True)
    line(d,(19,82),'MACHINE STATUS',22,(143,172,172),True,True)
    for i,name in enumerate(('Clamp drive','Shot unit','Cooling loop')):
        y=130+i*66
        d.rounded_rectangle((15,y,680,y+47),radius=2,fill=(30,49,59))
        d.ellipse((32,y+16,44,y+28),fill=(176,199,138) if i<2 else (211,176,73))
        line(d,(57,y+6),name,24,(215,222,219))
        line(d,(493,y+7),('INHIBITED','INHIBITED','DIAGNOSTIC')[i],17,(165,192,187),True,True)
    d.line((16,356,679,356),fill=(62,84,93),width=2)
    line(d,(21,375),'SETUP     I/O     MANUAL     ALARMS',24,(152,179,180),False,True)
    im.save(BASE/'pendant.png',optimize=True)
    im,d=canvas('zone',(1000,200),(220,219,204))
    d.rectangle((0,0,158,200),fill=(50,68,71))
    line(d,(21,21),'01',98,(224,228,217),True)
    line(d,(183,25),'DIE CASTING',66,(43,57,57),True)
    line(d,(188,123),'FOUNDRY    /    SERVICE BAY',30,(75,84,81),True)
    im.save(BASE/'bay.png',optimize=True)


if __name__=='__main__':
    generate()
