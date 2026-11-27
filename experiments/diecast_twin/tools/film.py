"""Produce the narrated-by-captions RTX inspection film from a measured shot replay."""
import argparse
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
from hashlib import sha256

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))


def shots(trace):
    p={v["to"]:v["t"] for v in trace["transitions"]}
    end=trace["rows"][-1]["t"]
    landed=next(r["t"] for r in trace["rows"] if r["mechanical"]["catcher_hit"] and r["mechanical"]["part_released"])
    return [
        ("Hall",0,p["clamp"],2.1,"냉간실 고압 다이캐스팅","작업자 확인 후 가드가 닫힙니다."),
        ("Press",p["clamp"],p["meter_charge"],2.1,"형체","이동 형판이 닫힘 위치에 도달해야 사출이 허용됩니다."),
        ("Pour",p["meter_charge"],p["slow_shot"],2.3,"용탕 정량 공급","정량로의 수두와 토출구 면적으로 슬리브에 들어가는 양을 계산합니다."),
        ("Ram",p["slow_shot"],p["fast_shot"],1.7,"저속 사출","유압 구동 플런저의 실제 변위로 밀려난 용탕 부피를 구합니다."),
        ("Section",p["fast_shot"],p["hold_pressure"],3.0,"러너와 두 캐비티 충전","압력·수두·유로 저항으로 계산한 충전 전면입니다. 색은 용탕이 도달한 위치를 뜻합니다."),
        ("Section",p["hold_pressure"],p["release_pressure"],2.8,"보압과 응고","금속·금형·냉각수 사이의 열수지와 잠열로 평균 응고율을 계산합니다."),
        ("Tooling",p["release_pressure"],p["eject"],2.8,"형개","응고와 잔압 조건을 만족한 뒤 금형이 열립니다."),
        ("EjectFace",p["eject"],p["catch"],1.8,"이젝터 전진","이젝터핀이 움직이고 주물이 가동측에서 분리됩니다."),
        ("Catch",p["catch"],landed,1.9,"주물 낙하","분리 순간의 위치와 속도를 이어받아 중력 아래에서 낙하합니다."),
        ("Tray",landed,end,2.3,"받이 접촉과 정착","주물이 받이와 부딪힌 후 접촉을 유지하며 속도가 줄어듭니다."),
    ]


def font(size,bold=False):
    from PIL import ImageFont
    for f in ([os.environ.get("DIECAST_KOREAN_FONT")] if os.environ.get("DIECAST_KOREAN_FONT") else [])+[
            "C:/Windows/Fonts/malgunbd.ttf" if bold else "C:/Windows/Fonts/malgun.ttf",
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"]:
        if Path(f).is_file():return ImageFont.truetype(f,size)
    raise FileNotFoundError("A Korean font is required for the film captions; set DIECAST_KOREAN_FONT.")


def film(app,args):
    import numpy as np
    from PIL import Image,ImageDraw
    from pxr import UsdGeom
    import omni.usd
    import omni.timeline
    import omni.replicator.core as rep
    from bisect import bisect_left
    W,H,F=args.width,args.height,args.fps;out=args.out;folder=out/"production"
    trace=json.loads((folder/"physics-trace.json").read_text(encoding="utf-8"))
    verified=json.loads((folder/"physics-check.json").read_text(encoding="utf-8"))
    if not verified["passed"]:raise ValueError("Physics verification must pass before filming.")
    ctx=omni.usd.get_context()
    from production_run import replay_path
    if not ctx.open_stage(str(replay_path(out))):raise RuntimeError("Unable to open measured replay")
    stage=ctx.get_stage();stage.SetEditTarget(stage.GetSessionLayer())
    digest=sha256((folder/"physics-trace.json").read_bytes()).hexdigest()
    if stage.GetRootLayer().customLayerData.get("physicsTraceSHA256")!=digest:
        raise RuntimeError("The replay belongs to a different acquisition. Rebuild the production stage.")
    from pxr import Usd
    timeline=omni.timeline.get_timeline_interface()
    timeline.stop()
    rep.orchestrator.set_capture_on_play(False)
    for _ in range(10):app.update()
    times=[v["t"] for v in trace["rows"]]
    cameras=shots(trace)
    ff=shutil.which("ffmpeg")
    if not ff:raise FileNotFoundError("ffmpeg is required for the MP4.")
    output=folder/"die-casting-cycle.mp4"
    pending=output.with_suffix(".encoding.mp4")
    enc=subprocess.Popen([ff,"-loglevel","error","-y","-f","rawvideo","-pixel_format","rgb24","-video_size",f"{W}x{H}",
        "-framerate",str(F),"-i","-","-c:v","libx264","-preset","fast","-crf","18","-pix_fmt","yuv420p",
        "-movflags","+faststart",str(pending)],stdin=subprocess.PIPE)
    scale=W/1440; f_small=font(max(12,round(18*scale)));f_mid=font(max(15,round(23*scale)))
    f_main=font(max(20,round(36*scale)),True)
    evidence=[];rp=None
    try:
        for idx,(name,t0,t1,dur,title,desc) in enumerate(cameras):
            rp=rep.create.render_product("/World/Cameras/"+name,(W,H))
            rgb=rep.AnnotatorRegistry.get_annotator("rgb",device="cpu")
            rgb.attach(rp); n=max(3,round(dur*F))
            for i in range(n):
                t=t0+(t1-t0)*i/max(1,n-1)
                # Replicator pauses the timeline for capture; set_current_time is
                # reapplied for every measured sample, including slow-motion shots.
                timeline.set_current_time(max(times[0],t))
                app.update()
                for _ in range(4 if i==0 else 1):rep.orchestrator.step(rt_subframes=3,delta_time=0.,pause_timeline=True)
                pixels=rgb.get_data()
                if isinstance(pixels,dict):pixels=pixels["data"]
                arr=np.asarray(pixels,dtype=np.uint8)
                if arr.shape[:2]!=(H,W):raise RuntimeError(f"Invalid frame at {name} {t}")
                effective=timeline.get_current_time()
                if abs(effective-max(times[0],t))>.055: raise RuntimeError(f"Render time {effective} differs from recorded state {t}")
                im=Image.fromarray(arr[:,:,:3]).convert("RGBA"); layer=Image.new("RGBA",(W,H))
                d=ImageDraw.Draw(layer)
                left=int(W*.035); y0=int(H*.765)
                d.rectangle((0,y0,W,H),fill=(10,23,28,221))
                d.rectangle((left,y0+int(H*.038),left+int(W*.004),H-int(H*.04)),fill=(85,200,176,255))
                x=left+int(W*.018)
                d.text((x,y0+H*.019),title,font=f_main,fill="white")
                d.text((x,y0+H*.088),desc,font=f_mid,fill=(229,237,235))
                row=trace["rows"][min(len(times)-1,bisect_left(times,t))]
                m,th=row["mechanical"],row["thermal"]
                metrics=f'시뮬레이션 {t:05.2f} s     형판 간격 {max(0,m["clamp_m"])*1000:5.1f} mm     캐비티 충전 {th["fill_fraction"]*100:5.1f}%     응고 {th["solid_fraction"]*100:5.1f}%     압력 {th["cavity_pressure_pa"]/1e6:5.1f} MPa'
                d.text((x,y0+H*.155),metrics,font=f_small,fill=(157,205,193))
                frame=Image.alpha_composite(im,layer).convert("RGB")
                enc.stdin.write(frame.tobytes())
                if i==n//2:
                    frame.save(folder/f"{idx+1:02}-{name}.jpg",quality=92)
                evidence.append({"frame":len(evidence),"t":round(t,6),"kit_t":round(effective,6),"camera":name,"phase":row["phase"]})
            rgb.detach(rp);rp.destroy();rp=None
            print("FILM_SEGMENT",idx+1,name,flush=True)
        enc.stdin.close();code=enc.wait()
        if code:raise RuntimeError(f"ffmpeg returned {code}")
        os.replace(pending,output)
    finally:
        if enc.poll() is None:
            enc.stdin.close();enc.wait()
    (folder/"film-frames.json").write_text(json.dumps({"renderer":"Isaac Sim RTX","physics_trace_sha256":digest,"fps":F,"frames":evidence},separators=(",",":")),encoding="utf-8")
    print("RTX_FILM_READY",output,flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path,default=ROOT/"evidence")
    parser.add_argument("--fps",type=int,default=20)
    parser.add_argument("--width",type=int,default=1440);parser.add_argument("--height",type=int,default=810)
    args=parser.parse_args();args.out=args.out.resolve();sys.argv=sys.argv[:1]
    from isaacsim import SimulationApp
    app=SimulationApp({"headless":True,"width":args.width,"height":args.height,"multi_gpu":False,"renderer":"RayTracedLighting",
                       "extra_args":["--/app/vulkan=false","--/app/extensions/registryEnabled=false","--/crashreporter/enabled=false"]})
    try:film(app,args)
    except BaseException:
        import traceback
        traceback.print_exc();sys.stdout.flush();sys.stderr.flush();os._exit(1)
    app.close()
