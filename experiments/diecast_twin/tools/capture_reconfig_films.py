"""Record verified PhysX readbacks and replay their measured travel in the two-line shop."""
import argparse
from functools import lru_cache
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import traceback

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from process.reconfig_physics import WINDOW


# Each video can be regenerated directly from its acquired native run.
FILMS={"original":("normal_original","교체 전 정상 시험"),
       "replacement":("normal_replacement","교체 후 정상 시험"),
       "stuck":("stuck","교체 밸브의 스풀 고착"),
       "overlap":("overlap","정상 밸브의 부하 중첩"),
       "no_feedback_stuck":("stuck_close_active","위치 피드백 누락 · 고착"),
       "no_feedback_overlap":("overlap_close_active","위치 피드백 누락 · 부하 중첩"),
       "challenge":("overlap_challenge_active","교체 후 밸브 채널 검증")}
SIZE=(1280,720)
RENDER=(896,504)
FPS=10
WHITE,MUTED,CYAN,AMBER,RED="#eff5f4","#b4c4c8","#73dac3","#ffce8b","#ff998a"


@lru_cache(None)
def font(size,bold):
    from PIL import ImageFont
    return ImageFont.truetype("C:/Windows/Fonts/"+("malgunbd.ttf" if bold else "malgun.ttf"),size)


def camera(t):
    if t<1.4 or t>=8.6:
        return ((-.2,-7.65,3.45),(.05,-.40,1.02),20,"two_press")
    if 4.9<=t<6.3:
        return ((3.18,-2.50,1.33),(3.25,-1.82,1.11),49,"grip")
    return ((-2.57,-3.45,1.54),(-2.53,-1.99,1.042),47,"valves")


def panel(image,trial,rows,idx,key,title,which):
    from PIL import Image,ImageDraw
    canvas=Image.new("RGB",SIZE,"#112027")
    canvas.paste(Image.fromarray(image),(15,81))
    draw=ImageDraw.Draw(canvas)
    r=rows[idx]
    def tx(x,y,msg,pt=18,color=WHITE,b=False):
        draw.text((x,y),str(msg),font=font(pt,b),fill=color,anchor="lt")
    t=r["t_s"]
    missing=key.startswith("no_feedback")
    serial,spare=("VA-17","VA-41") if key=="original" else ("VA-41","VA-17")
    tx(18,10,title,31,WHITE,True)
    tx(20,52,"다이캐스팅 A라인 보조 에어 블로 · B라인 그리퍼",17,MUTED)
    tx(975,29,f"{t:04.1f} s  /  10.0 s",23)
    tx(975,58,f"공용 헤더  {r['header_bar']:.2f} bar(g)",14,MUTED)
    draw.rectangle((15,540,911,585),fill="#24363c")
    desc={"two_press":"왼쪽 A라인 블로 밸브 · 중앙 압축공기 분배기 · 오른쪽 B라인 그리퍼",
          "valves":f"왼쪽 {serial}  배관 연결   /   오른쪽 {spare}  전기 연결·배관 차단",
          "grip":"GF-24 시험 블록  |  구속된 턱의 접촉 충격량과 하중계 변위를 동시 측정"}
    tx(31,552,desc[which],19,WHITE,True)
    draw.rectangle((927,81,1264,585),fill="#1c3037")
    tx(945,101,"A  보조 밸브",23,WHITE,True)
    tx(945,143,f"배관 연결  {serial}",18,CYAN,True)
    tx(945,177,"명령    "+("열기" if r["aux_command"] else "닫기"),19)
    tx(945,208,"위치    "+("피드백 미수집" if missing else f"{r['aux_stroke_m']*1000:.1f} mm / 18 mm"),18,AMBER if missing else WHITE)
    tx(945,240,f"분기 유량  {r['aux_nl_min']:.1f} NL/min",20,AMBER,True)
    tx(945,283,f"배관 차단  {spare}",17,MUTED,True)
    tx(945,314,f"명령  {'열기' if r['spare_command'] else '닫기'}  ·  위치 {r['spare_stroke_m']*1000:.1f} mm",16,MUTED)
    draw.line((946,351,1244,351),fill="#536970")
    tx(945,371,"B  그리퍼",23,WHITE,True)
    tx(945,411,f"라인 압력    {r['grip_bar']:.2f} bar(g)",18)
    tx(945,444,f"하중계    {r['loadcell_n']:.1f} N",23,CYAN if r["loadcell_n"]>=100 else WHITE,True)
    tx(945,485,f"접촉력    {r['contact_force_n']:.1f} N",18)
    tx(945,526,f"시험 블록 변위    {r['proof_compression_m']*1000:.2f} mm",16,MUTED)
    tx(20,611,"하중계 이력",19,WHITE,True)
    tx(20,652,"기준 100 N",16,AMBER)
    x0,x1,y0,y1=177,890,601,680
    def xy(sec,val):
        return (x0+(x1-x0)*sec/10,y1-min(145,max(0,val))/145*(y1-y0))
    a=xy(WINDOW[0],0)[0]
    b=xy(WINDOW[1],0)[0]
    draw.rectangle((a,y0,b,y1),fill="#2a4949")
    yy=xy(0,100)[1]
    draw.line((x0,yy,x1,yy),fill="#a47b4a")
    points=[xy(v["t_s"],v["loadcell_n"]) for v in rows[:idx+1]]
    if len(points)>1:
        draw.line(points,fill=CYAN,width=3)
    tx(945,607,"5–6초 하중 시험",19,WHITE,True)
    if t<6:
        tx(945,650,"측정 중" if t>=5 else "시험 대기",18,MUTED)
    else:
        val=trial["physics"]["min_physx_loadcell_n"]
        tx(945,648,f"최소 {val:.1f} N  ·  "+("통과" if val>=100 else "미달"),19,CYAN if val>=100 else RED,True)
    tx(20,690,"NVIDIA Isaac Sim PhysX  ·  압축공기 축약 모델  ·  가상 설비의 측정 결과",14,MUTED)
    return canvas


def verify(folder,selected):
    from pxr import Usd
    from scene.reconfig_display import BASE
    from tools.capture_reconfig_physics import save
    target=folder/"videos"
    assets=json.loads((target/"manifest.json").read_text(encoding="utf-8"))
    result={}
    for key in selected:
        item=assets[key]
        native=folder/item["source"]
        movie=target/item["video"]
        if sha256(native.read_bytes()).hexdigest()!=item["source_sha256"] or sha256(movie.read_bytes()).hexdigest()!=item["sha256"]:
            raise ValueError("Modified source or movie: "+key)
        rows=json.loads(native.read_text(encoding="utf-8"))["samples"]
        stage=Usd.Stage.Open(str(movie.parent/"replay.usda"))
        origin,retired=("VA-17","VA-41") if key=="original" else ("VA-41","VA-17")
        for role,serial,outlet in (("active",origin,"QA-27"),("spare",retired,"BLANKED")):
            node=stage.GetPrimAtPath(f"{BASE}/AirTest/{role}")
            if node.GetAttribute("instrument:serial").Get()!=serial or node.GetAttribute("assembly:pneumaticOutlet").Get()!=outlet:
                raise ValueError("Visual physical endpoint assignment differs from the native rig contract")
        tracks={"AirTest/active/Stem":"aux_stroke_m","AirTest/spare/Stem":"spare_stroke_m",
                "LoadStation/jaw":"jaw_m","LoadStation/proof":"proof_compression_m"}
        attrs={field:stage.GetPrimAtPath(BASE+"/"+path).GetAttribute("xformOp:translate") for path,field in tracks.items()}
        for i,row in enumerate(rows):
            when=Usd.TimeCode(i)
            if any(abs(attribute.Get(when)[0]-row[field])>1e-7 for field,attribute in attrs.items()):
                raise ValueError(f"Replay pose disagrees with native PhysX result at {key}/{i}")
        stream=json.loads(subprocess.check_output(["ffprobe","-v","error","-select_streams","v:0","-show_entries",
                    "stream=nb_frames,width,height,codec_name,duration","-of","json",str(movie)]))["streams"][0]
        if stream!=item["stream"] or stream["codec_name"]!="h264" or int(stream["nb_frames"])!=101:
            raise ValueError("Decoded stream differs from recorded manifest")
        result[key]={"native_samples":len(rows),"matched_pose_components":len(rows)*len(tracks),
                     "active":origin,"spare":retired,"encoded_frames":int(stream["nb_frames"]),"sha256":item["sha256"]}
    save(target/"verification.json",result)
    print("RECONFIG_FILMS_VERIFIED",len(result),flush=True)


def run(app,folder,selected):
    import numpy as np
    import omni.replicator.core as rep
    import omni.timeline
    import omni.usd
    from pxr import Gf,Usd,UsdGeom
    from scene.reconfig_display import BASE,compose
    from tools.capture_reconfig_physics import save
    ctx=omni.usd.get_context()
    target=folder/"videos"
    target.mkdir(parents=True,exist_ok=True)
    meta=target/"manifest.json"
    results=json.loads(meta.read_text(encoding="utf-8")) if meta.exists() else {}
    for key in selected:
        case,title=FILMS[key]
        source=folder/(case+".json")
        trial=json.loads(source.read_text(encoding="utf-8"))
        rows=trial["samples"]
        out=target/key
        out.mkdir(parents=True,exist_ok=True)
        stage_file=out/"replay.usda"
        tmp=out/"pending.usda"
        stage=compose(tmp,rows,key=="original")
        del stage
        os.replace(tmp,stage_file)
        if not ctx.open_stage(str(stage_file)):
            raise RuntimeError("Unable to open capture replay")
        for _ in range(8):app.update()
        stage=ctx.get_stage()
        stage.SetEditTarget(stage.GetSessionLayer())
        timeline=omni.timeline.get_timeline_interface()
        timeline.stop()
        rep.orchestrator.set_capture_on_play(False)
        cam=UsdGeom.Camera.Define(stage,"/World/ReconfigurationCamera")
        cam.CreateHorizontalApertureAttr(36)
        cam.CreateVerticalApertureAttr(20.25)
        cam.CreateClippingRangeAttr((.015,100.))
        pose=cam.AddTransformOp()
        focal=cam.CreateFocalLengthAttr(40)
        rp=rep.create.render_product(str(cam.GetPath()),RENDER)
        rgb=rep.AnnotatorRegistry.get_annotator("rgb",device="cpu")
        rgb.attach(rp)
        pending=out/"pending.mp4"
        command=[shutil.which("ffmpeg"),"-v","error","-y","-f","rawvideo","-pix_fmt","rgb24","-video_size","1280x720","-framerate",str(FPS),
                 "-i","-","-an","-c:v","libx264","-preset","fast","-crf","18","-pix_fmt","yuv420p","-movflags","+faststart",str(pending)]
        with subprocess.Popen(command,stdin=subprocess.PIPE) as enc:
            try:
                for i,row in enumerate(rows):
                    if i%2:
                        continue
                    t=row["t_s"]
                    eye,focus,mm,which=camera(t)
                    pose.Set(Gf.Matrix4d().SetLookAt(Gf.Vec3d(*eye),Gf.Vec3d(*focus),Gf.Vec3d(0,0,1)).GetInverse())
                    focal.Set(mm)
                    timeline.set_current_time(t)
                    app.update()
                    rep.orchestrator.step(rt_subframes=5 if i in (0,28,98,126,172) else 1,delta_time=0.,pause_timeline=True)
                    pixels=rgb.get_data()
                    if isinstance(pixels,dict):pixels=pixels["data"]
                    arr=np.asarray(pixels,dtype=np.uint8)[:,:,:3]
                    if arr.shape[:2]!=RENDER[::-1] or arr.std()<5.:
                        raise RuntimeError("Incomplete RTX frame")
                    prim=stage.GetPrimAtPath(BASE)
                    for field in ("aux_nl_min","aux_spool","spare_spool","loadcell_n","contact_force_n"):
                        if abs(prim.GetAttribute("capture:"+field).Get(Usd.TimeCode(i))-row[field])>1e-7:
                            raise ValueError("USD recorded signal/source mismatch")
                    page=panel(np.ascontiguousarray(arr),trial,rows,i,key,title,which)
                    enc.stdin.write(page.tobytes())
                    if i in (10,84,110,136):
                        page.save(out/f"frame-{i:03d}.jpg",quality=93)
            finally:
                enc.stdin.close()
            if enc.wait():
                raise RuntimeError("FFmpeg encode failed")
        movie=out/"inspection.mp4"
        probe=json.loads(subprocess.check_output(["ffprobe","-v","error","-select_streams","v:0","-show_entries",
                    "stream=nb_frames,width,height,codec_name,duration","-of","json",str(pending)]))["streams"][0]
        if int(probe["nb_frames"])!=101 or (probe["width"],probe["height"])!=SIZE:
            raise RuntimeError("Unexpected encoded frame count or size")
        os.replace(pending,movie)
        results[key]={"source":source.name,"source_sha256":sha256(source.read_bytes()).hexdigest(),
              "video":f"{key}/inspection.mp4","sha256":sha256(movie.read_bytes()).hexdigest(),"stream":probe,
              "location_feedback_published":not key.startswith("no_feedback"),"physics":trial["physics"]}
        save(meta,results)
        print("RECONFIG_RTX",key,probe["nb_frames"],flush=True)
        rgb.detach(rp)
        rp.destroy()
        ctx.close_stage()
        del stage,cam,rgb,rp


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root",type=Path,default=ROOT/"evidence/reconfiguration/physics")
    p.add_argument("--film",choices=list(FILMS),action="append")
    p.add_argument("--verify-only",action="store_true",help="Independently reopen USD and compare every measured transform and film hash")
    args=p.parse_args()
    if args.verify_only:
        verify(args.root.resolve(),args.film or list(FILMS))
        sys.exit(0)
    sys.argv=sys.argv[:1]
    from isaacsim import SimulationApp
    app=SimulationApp({"headless":True,"width":RENDER[0],"height":RENDER[1],"multi_gpu":False,
        "extra_args":["--/app/vulkan=false","--/app/extensions/registryEnabled=false","--/crashreporter/enabled=false"]})
    try:
        run(app,args.root.resolve(),args.film or list(FILMS))
        verify(args.root.resolve(),args.film or list(FILMS))
    except BaseException:
        traceback.print_exc()
        sys.stderr.flush()
        sys.stdout.flush()
        os._exit(1)
    app.close()
