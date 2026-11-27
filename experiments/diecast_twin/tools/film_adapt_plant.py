"""Show the localized and relocated instruments, then compare two matched native retiming trials."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.capture_adapt_plant import OUT
from tools.capture_reconfig_physics import save

CHAPTERS = (
    ("position","overlap","baseline","교체 전 · 실제 밸브 변위 센서",(-2.56,-3.40,1.51),(-2.60,-1.99,1.06)),
    ("branch","overlap","baseline","위치 센서 제거 · A라인 분기 유량계",(-2.52,-3.40,1.52),(-2.56,-1.94,1.11)),
    ("aggregate_trial","overlap","baseline","유량계 이전 · 공용 공급부",(-1.08,-3.10,1.49),(-.32,-1.38,1.04)),
    ("aggregate_trial","overlap","retime","B라인 파지 유지 · 블로 지연 후 회복",(3.25,-2.64,1.41),(3.25,-1.82,1.10)),
    ("aggregate_trial","stuck","retime","같은 시험 · 밸브 고착으로 미회복",(3.25,-2.64,1.41),(3.25,-1.82,1.10)),
    ("aggregate_locked","stuck","baseline","블로 변경 잠금 · 현장 확인",(-1.10,-3.15,1.58),(-.30,-1.40,1.04)),
)


def author(dest,layout,records,public):
    from pxr import Gf,Sdf,UsdGeom,UsdShade
    from scene.adapt_metrology import tube
    from scene.reconfig_display import BASE,compose
    stage=compose(dest,records,False)
    bank=BASE+"/AirTest"
    if layout!="branch":
        for prim in ("QA27","FlowLabel","MeterTube"):
            stage.OverridePrim(bank+"/"+prim).SetActive(False)
        tube(stage,bank+"/PlainNozzleTube",(-.135,.28,.99),(-.135,.28,1.25),.011,(.09,.31,.46))
    def box(path,xyz,dims,color):
        item=UsdGeom.Cube.Define(stage,path)
        item.CreateSizeAttr(1.)
        item.AddTranslateOp().Set(xyz)
        item.AddScaleOp().Set(dims)
        item.CreateDisplayColorAttr([color])
        return item.GetPrim()
    if layout=="position":
        sensor=box(bank+"/VA41Transducer",(-.13,-.027,1.127),(.13,.052,.048),(.05,.42,.41))
        tube(stage,bank+"/TravelWire",(-.13,-.027,1.150),(-.13,.174,1.150),.004,(.055,.06,.055))
    elif layout=="branch":
        sensor=stage.GetPrimAtPath(bank+"/QA27")
    else:
        upstream=BASE+"/HeaderInlet"
        UsdGeom.Xform.Define(stage,upstream)
        # A new upstream inlet reaches the receiver wall. Air then exits via the common rail at its top.
        tube(stage,upstream+"/Pipe",(-1.15,-1.38,1.),(-.13,-1.38,1.),.035,(.05,.29,.45))
        for i,x in enumerate((-.61,-.36)):
            tube(stage,upstream+f"/Flange{i}",(x-.012,-1.38,1.),(x+.012,-1.38,1.),.065,(.48,.42,.25))
        tube(stage,upstream+"/Inline",(-.59,-1.38,1.),(-.38,-1.38,1.),.046,(.54,.43,.17))
        tube(stage,upstream+"/Stem",(-.48,-1.38,1.03),(-.48,-1.38,1.11),.02,(.56,.58,.57))
        sensor=box(upstream+"/QA27",(-.48,-1.38,1.16),(.195,.088,.119),(.14,.27,.28))
        mesh=UsdGeom.Mesh.Define(stage,upstream+"/Serial")
        mesh.CreatePointsAttr([(-.57,-1.425,1.138),(-.39,-1.425,1.138),(-.39,-1.425,1.183),(-.57,-1.425,1.183)])
        mesh.CreateFaceVertexCountsAttr([4]);mesh.CreateFaceVertexIndicesAttr([0,1,2,3]);mesh.CreateSubdivisionSchemeAttr("none")
        UsdGeom.PrimvarsAPI(mesh).CreatePrimvar("st",Sdf.ValueTypeNames.TexCoord2fArray,"vertex").Set([(0,0),(1,0),(1,1),(0,1)])
        UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(UsdShade.Material.Get(stage,BASE+"/Looks/PlateFlowLabel"))
        if layout=="aggregate_locked":
            box(upstream+"/Interlock",(-.22,-1.43,1.03),(.08,.08,.11),(.62,.10,.025))
    instrument=next(v for k,v in public["sensors"].items() if k in ("aux_spool","aux_nl_min","common_nl_min"))
    sensor.CreateAttribute("survey:physicalPort",Sdf.ValueTypeNames.String).Set(instrument["physical_port"])
    sensor.CreateAttribute("survey:serial",Sdf.ValueTypeNames.String).Set(instrument["serial"])
    stage.GetRootLayer().Save()
    return stage


def movie(app):
    import omni.replicator.core as rep
    import omni.timeline
    import omni.usd
    import numpy as np
    from PIL import Image,ImageDraw,ImageFont
    from pxr import Gf,Usd,UsdGeom
    from hashlib import sha256
    out=OUT/"visual"
    out.mkdir(parents=True,exist_ok=True)
    movie=out/"instrument-change.mp4"
    pending=out/"pending.mp4"
    ctx=omni.usd.get_context()
    cmd=[shutil.which("ffmpeg"),"-v","error","-y","-f","rawvideo","-pix_fmt","rgb24","-video_size","1280x720",
         "-framerate","10","-i","-","-an","-c:v","libx264","-preset","fast","-crf","18","-pix_fmt","yuv420p",
         "-movflags","+faststart",str(pending)]
    encoder=subprocess.Popen(cmd,stdin=subprocess.PIPE)
    rendered=[]
    font=lambda size,b=False:ImageFont.truetype("C:/Windows/Fonts/"+("malgunbd" if b else "malgun")+".ttf",size)
    titlefont,labelfont,valuefont,tinyfont=font(29,True),font(18),font(28,True),font(15)
    try:
        for idx,(layout,cause,trial,title,eye,look) in enumerate(CHAPTERS):
            file=f"{cause}-v0-{trial}.json"
            public=json.loads((OUT/layout/file).read_bytes())
            physics=json.loads((OUT/layout/"private"/file).read_bytes())
            reference=json.loads((OUT/layout/f"{cause}-v0-baseline.json").read_bytes())
            folder=out/f"shot{idx+1}"
            folder.mkdir(exist_ok=True)
            usd=folder/"replay.usda"
            stage=author(usd,layout,physics["samples"],public)
            del stage
            if not ctx.open_stage(str(usd)):raise RuntimeError("Unable to reopen cell replay")
            for _ in range(6):app.update()
            stage=ctx.get_stage()
            stage.SetEditTarget(stage.GetSessionLayer())
            timeline=omni.timeline.get_timeline_interface()
            timeline.stop()
            rep.orchestrator.set_capture_on_play(False)
            camera=UsdGeom.Camera.Define(stage,"/World/AdaptCamera")
            camera.CreateHorizontalApertureAttr(36);camera.CreateVerticalApertureAttr(20.25)
            camera.CreateFocalLengthAttr(41);camera.CreateClippingRangeAttr((.015,100.))
            camera.AddTransformOp().Set(Gf.Matrix4d().SetLookAt(Gf.Vec3d(*eye),Gf.Vec3d(*look),Gf.Vec3d(0,0,1)).GetInverse())
            rp=rep.create.render_product(str(camera.GetPath()),(896,504))
            rgb=rep.AnnotatorRegistry.get_annotator("rgb",device="cpu")
            rgb.attach(rp)
            for n,i in enumerate(range(72,142,2)):
                t=i/20
                timeline.set_current_time(t);app.update()
                rep.orchestrator.step(rt_subframes=4 if n==0 else 1,delta_time=0.,pause_timeline=True)
                pixels=rgb.get_data()
                if isinstance(pixels,dict):pixels=pixels["data"]
                array=np.ascontiguousarray(np.asarray(pixels,dtype=np.uint8)[:,:,:3])
                if array.shape!=(504,896,3) or array.std()<6:raise RuntimeError("Missing RTX image")
                frame=Image.new("RGB",(1280,720),"#15262c")
                frame.paste(Image.fromarray(array),(16,86))
                graph=ImageDraw.Draw(frame)
                graph.text((16,12),title,font=titlefont,fill="#fff")
                graph.text((17,52),"다이캐스팅 셀  |  A라인 금형 블로와 B라인 그리퍼의 공유 압축공기",font=labelfont,fill="#bcd4d1")
                row,ref=public["samples"][i],reference["samples"][i]
                lines=[("취득 시각",f"{t:.1f} s"),("B  파지력",f"{row['loadcell_n']:.0f} N")]
                if "common_nl_min" in row:lines.append(("공용 공급 유량",f"{row['common_nl_min']:.0f} NL/min"))
                if "aux_nl_min" in row:lines.append(("A  보조 분기 유량",f"{row['aux_nl_min']:.0f} NL/min"))
                if "aux_spool" in row:lines.append(("A  실제 스풀 변위",f"{row['aux_spool']*100:.0f}%"))
                lines.append(("A  블로 지연 시험",{"baseline":"미실행","retime":"실행"}[trial] if layout!="aggregate_locked" else "잠금"))
                if trial=="retime":lines.append(("동일 시각 기준 파지력",f"{ref['loadcell_n']:.0f} N"))
                for j,(label,val) in enumerate(lines):
                    y=90+j*94
                    graph.text((941,y),label,font=labelfont,fill="#b1c7c9")
                    graph.text((940,y+27),val,font=valuefont,fill="#77ddc4" if j==1 else "#fff")
                port={"position":"A 밸브 변위 센서 + PLC 명령", "branch":"A 보조밸브 출구의 QA-27 + PLC 명령",
                      "aggregate_trial":"압축공기 수신기 입구의 QA-27 + B라인 하중계","aggregate_locked":"공용 QA-27 + B라인 하중계 · 개입 허가 없음"}[layout]
                graph.text((18,610),port,font=labelfont,fill="#f0ce8d")
                graph.text((18,654),"계측 구간 5–6초   |   파지력 기준 100 N   |   Isaac Sim 4.5, PhysX 접촉 응답과 공압 축약 모델",font=tinyfont,fill="#c2cecb")
                encoder.stdin.write(frame.tobytes())
                if i==112:frame.save(folder/"proof.jpg",quality=91)
            rgb.detach(rp);rp.destroy();ctx.close_stage()
            rendered.append({"layout":layout,"cause":cause,"trial":trial,"source":f"{layout}/{file}",
                             "public_sha256":sha256((OUT/layout/file).read_bytes()).hexdigest(),"usd":usd.relative_to(out).as_posix()})
            print("RTX",layout,cause,trial,flush=True)
    finally:
        encoder.stdin.close()
    if encoder.wait():raise RuntimeError("Video encoder failed")
    stream=json.loads(subprocess.check_output(["ffprobe","-v","error","-select_streams","v:0","-show_entries",
                      "stream=nb_frames,width,height,duration","-of","json",str(pending)]))["streams"][0]
    if int(stream["nb_frames"])!=210:raise RuntimeError("Missing timeline frames")
    os.replace(pending,movie)
    save(out/"manifest.json",{"chapters":rendered,"stream":stream,"sha256":sha256(movie.read_bytes()).hexdigest(),
         "movie":movie.name,"clock":"Each chapter replays 3.6 to 7.0 seconds at 10 fps from a matched independent native capture."})


if __name__=="__main__":
    from isaacsim import SimulationApp
    app=SimulationApp({"headless":True,"width":896,"height":504,"multi_gpu":False,
        "extra_args":["--/app/vulkan=false","--/app/extensions/registryEnabled=false","--/crashreporter/enabled=false"]})
    try:
        movie(app)
    except BaseException:
        import traceback
        traceback.print_exc();sys.stderr.flush();os._exit(1)
    app.close()
