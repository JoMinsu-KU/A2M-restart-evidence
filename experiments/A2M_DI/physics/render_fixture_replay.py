"""Render an annotated F3 top view from the archived physical trace and the authored USDA boxes."""
import ast
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess

from PIL import Image,ImageDraw,ImageFont
from config import ROOT,load,parameters

FPS=30
SCALE=3.8
FONT=Path("C:/Windows/Fonts")
PAPER="#f7f7f3";INK="#172b36";MUTED="#4c606a";GRID="#d5dde0"
BLUE="#146983";ORANGE="#b94e2d";METAL="#52616a";OBJECT="#f0bd62"


def font(size,bold=False):
    return ImageFont.truetype(str(FONT/("malgunbd.ttf" if bold else "malgun.ttf")),size)


def native_boxes(scene,lane):
    name=f'L{lane:03d}'
    content=scene.read_text(encoding="utf8").split(f'def Xform "{name}"',1)[1].split('def Xform "L',1)[0]
    def vector(part,key):
        return ast.literal_eval(re.search(r'xformOp:'+key+r' = (\([^\n]+\))',part).group(1))
    origin=vector(content.split('def Cube "Solid"')[0],"translate")
    solid=content.split('def Cube "Solid"')[1].split("}")[0]
    boxes={"coupon":((0.,0.),tuple(1000*x for x in vector(solid,"scale")[:2]))}
    for part in ("Stop","SecondStop","Neighbour"):
        fragment=content.split(f'def Cube "{part}"')[1].split("}")[0]
        c=vector(fragment,"translate");size=vector(fragment,"scale")
        boxes[part]=(tuple(1000*(v-u) for v,u in zip(c[:2],origin[:2])),tuple(1000*x for x in size[:2]))
    if 'physics:axis = "Y"' not in content:raise ValueError("These top views require the two-pad Y-axis holdout")
    return boxes


def main():
    source=ROOT/"private/F3/ood/hz240"
    stage=source/"fixture_10.usda"
    base=parameters("ood","F3",0)["base"]
    raw=[source/base/p/"R0.json.gz" for p in ("fit","miss")]
    records=[load(p) for p in raw]
    geom=[native_boxes(stage,i) for i in (0,1)]
    color=[BLUE,ORANGE]
    dest=ROOT/"figures";dest.mkdir(exist_ok=True)
    video=dest/"f3_ood_trace_replay_ko.mp4"
    sources={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in [stage,*raw]}
    (dest/"f3_ood_trace_replay.sources.json").write_text(json.dumps(sources,indent=2),encoding="utf8")
    faces={n:font(n,n in (28,32)) for n in (16,18,20,23,28,32)}
    def text(d,xy,s,size,fill=INK):
        d.text(xy,s,fill=fill,font=faces[size])
    encoder=subprocess.Popen([shutil.which("ffmpeg") or "ffmpeg","-hide_banner","-loglevel","error","-y",
        "-f","rawvideo","-pix_fmt","rgb24","-s","1280x720","-r",str(FPS),"-i","-","-an","-c:v","libx264",
        "-preset","veryfast","-crf","19","-threads","2","-pix_fmt","yuv420p","-movflags","+faststart",str(video)],stdin=subprocess.PIPE)
    try:
        for frame in range(6*FPS):
            second=min(5.75,(frame+1)/FPS)
            index=min(574,max(0,round(second*100)-1))
            im=Image.new("RGB",(1280,720),PAPER);d=ImageDraw.Draw(im)
            text(d,(36,16),"금형 지그의 정렬과 모의 운전",32)
            text(d,(36,65),"Isaac Sim / PhysX 원시 궤적 재생  ·  OOD 지그의 USD 형상을 위에서 본 모습",18,MUTED)
            for xpos,tone,label in [(872,OBJECT,"공작물"),(971,METAL,"로케이터"),(1102,"#b4bfc4","주변 지그")]:
                d.rectangle((xpos,72,xpos+13,85),fill=tone,outline=METAL)
                text(d,(xpos+19,65),label,16,MUTED)
            for col,(record,boxes) in enumerate(zip(records,geom)):
                left=36+col*625;top=150;origin=(left+114,367)
                text(d,(left,104),("로케이터 정렬" if col==0 else "로케이터 이탈"),28,color[col])
                draw=record["rows"][index]
                x=draw[record["field"].index("coupon_mm")]
                touched=draw[record["field"].index("coupon_stop_events")]>0
                def rect(center,size,fill,outline):
                    a,b=center;w,h=size
                    form=(origin[0]+SCALE*(a-w/2),origin[1]-SCALE*(b+h/2),
                          origin[0]+SCALE*(a+w/2),origin[1]-SCALE*(b-h/2))
                    d.rectangle(form,fill=fill,outline=outline,width=2)
                d.rounded_rectangle((left,top,left+584,418),radius=10,fill="white",outline=GRID,width=1)
                d.line((origin[0],top+7,origin[0],407),fill=GRID,width=1)
                for k in ("Neighbour","Stop","SecondStop"):
                    c,s=boxes[k]
                    rect(c,s,"#b4bfc4" if k=="Neighbour" else METAL,METAL)
                rect((0.,x),boxes["coupon"][1],OBJECT,INK)
                text(d,(left+348,367),f"접촉 보고  {'있음' if touched else '없음'}",18,MUTED)
                text(d,(left,427),f"공작물 변위  {x:.2f} mm",23,color[col])
                d.line((left+8,570,left+560,570),fill=GRID)
                d.line((left+8,666,left+560,666),fill=GRID)
                def xy(t,value):return (left+8+t/5.75*552,666-min(13.,max(0.,value))/13.*119)
                threshold=xy(0,2)[1]
                for dash in range(0,552,9):d.line((left+8+dash,threshold,left+8+dash+4,threshold),fill=MUTED)
                points=[xy(r[1],r[2]) for r in record["rows"][:index+1:2]]
                if len(points)>1:d.line(points,fill=color[col],width=3)
                text(d,(left+8,540),"운전 변위 기준 2 mm (점선)",16,MUTED)
                text(d,(left+8,669),"0 s",16,MUTED);text(d,(left+506,669),"5.75 s",16,MUTED)
            phase=next(name for end,name in [(1.5,"초기 하중"),(2,"진단 하중 +3 N"),(3.5,"복귀"),
                (4,"공통 기준 입력"),(5,"복귀"),(6,"모의 운전 하중 +10 N")] if second<=end)
            text(d,(36,481),f"시뮬레이션 {second:4.2f}초     {phase}",28)
            encoder.stdin.write(im.tobytes())
    finally:
        encoder.stdin.close()
        if encoder.wait():raise RuntimeError("ffmpeg could not encode the recorded trace")
    print(video,flush=True)


if __name__=="__main__":main()
