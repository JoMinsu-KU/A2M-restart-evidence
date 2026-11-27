"""Record the two-line common-air test and verify every time-sampled USD readback."""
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
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from process.line_physics import CHECK_WINDOW, LIMITS, SAMPLE_HZ, simulate


RENDER = (896, 504)
VIDEO = (1280, 720)
CONFIGS = {"normal":{"header":"normal", "meter":"verified", "restriction":None},
           "low":{"header":"low", "meter":"verified", "restriction":None},
           "exchange_unsigned":{"header":"normal","meter":"swapped","restriction":"A"}}
TITLES = {"normal":"정상 공급", "low":"공급 유로 제한", "exchange_unsigned":"유량계 교체 후 A라인 인계 기록 누락"}
WHITE, MUTED = "#eff5f7", "#abc0c8"
TEAL, GOLD, RED = "#72e0cc", "#ffd08c", "#ff9a82"


@lru_cache(None)
def face(point, bold=False):
    from PIL import ImageFont
    return ImageFont.truetype(str(Path(os.environ.get("WINDIR","C:/Windows")) / "Fonts" /
                                  ("malgunbd.ttf" if bold else "malgun.ttf")), point)


def caption(pixels, rows, i, case, bindings):
    from PIL import Image, ImageDraw
    page = Image.new("RGB", VIDEO,"#111d22")
    page.paste(Image.fromarray(pixels),(16,82))
    pen = ImageDraw.Draw(page)
    row = rows[i]
    t = row["t_s"]
    def label(x,y,words,size=20,ink=WHITE,bold=False):
        pen.text((x,y),words,fill=ink,font=face(size,bold),anchor="lt")
    title = "금형 냉각  |  교체 후 계측기 확인" if case=="exchange_unsigned" else "공용 압축공기  |  두 주조 라인 부하 시험"
    label(20,9,title,31,WHITE,True)
    label(20,53,TITLES[case],19,TEAL if case=="normal" else RED,True)
    label(947,28,f"시험 시간   {t:04.1f} / 12.0 s",21)
    if t < 3:
        view = "왼쪽 A라인 · 오른쪽 B라인  |  중앙 공용 압축공기 분배기"
    elif t < 6:
        view = "A라인  |  에어 블로 노즐과 유량 확인용 날개"
    elif t < 9:
        view = "B라인  |  그리퍼가 시험 블록을 잡는 동안의 파지력"
    else:
        view = "부하 해제 후 공용 헤더의 압력 회복"
    if case=="exchange_unsigned":
        if 3 <= t < 6:
            view = "A라인 장착 포트와 시리얼  |  최종 설치 확인표 누락"
        elif 6 <= t < 9:
            view = "B라인 장착 포트와 시리얼  |  독립된 인계 확인표 보유"
    pen.rectangle((16,540,911,585),fill="#19292f")
    label(33,551,view,20,WHITE,True)
    pen.rectangle((928,82,1264,585),fill="#1d2e35")
    label(947,100,"공용 압축공기 헤더",22,WHITE,True)
    label(947,140,f"{row['header_bar']:.2f} bar(g)",32,TEAL if row["header_bar"] >= LIMITS["min_header_bar"] else RED,True)
    label(947,191,"부하 시험 기준   4.8 bar(g) 이상",16,MUTED)
    for line,top in (("A",240),("B",397)):
        state = row["lines"][line]
        drive = "에어 블로" if line=="A" else "그리퍼"
        cooling = "연속 냉각" if line=="A" else "펄스 냉각"
        pen.line((946,top-16,1245,top-16),fill="#49606a",width=1)
        label(946,top, line+"라인   "+cooling+" · "+drive,20,WHITE,True)
        valve = "열림" if state["valve_open"] else "닫힘"
        label(946,top+37,f"밸브 {valve}     {state['flow_lpm']:.2f} L/min",19)
        label(946,top+66,f"라인 압력    {state['air_bar']:.2f} bar(g)",18,MUTED)
        reading = (f"{state['blow_nl_min']:.1f} NL/min" if line=="A" else f"{state['grip_force_n']:.1f} N")
        on = "부하" if state["loaded"] else "대기"
        label(946,top+98,f"{on}     {reading}",22,GOLD if state["loaded"] else MUTED,True)
    label(23,608,"공용 압력 이력",18,WHITE,True)
    left,right,top,bottom = 206,892,604,678
    def xy(sec,bar):
        return (left+(right-left)*sec/12.,bottom-(bottom-top)*(bar-2.)/5.)
    for bar in (3,4.8,6.3):
        _, yy = xy(0,bar)
        pen.line((left,yy,right,yy),fill="#435761" if bar!=4.8 else "#a27852")
    points=[xy(r["t_s"],r["header_bar"]) for r in rows[:i+1]]
    if len(points)>1:
        pen.line(points,fill=TEAL,width=3)
    x,y=points[-1]
    pen.ellipse((x-4,y-4,x+4,y+4),fill=WHITE)
    label(23,648,"기준 4.8 bar(g)",15,GOLD)
    if t < CHECK_WINDOW[0]:
        status, color = "부하 판정 대기", MUTED
    elif t < CHECK_WINDOW[1]:
        status, color = "동시 부하 확인 중", GOLD
    else:
        passed = all(r["header_bar"]>=LIMITS["min_header_bar"] and
                     r["lines"]["A"]["blow_nl_min"]>=LIMITS["min_blow_nl_min"] and
                     r["lines"]["B"]["grip_force_n"]>=LIMITS["min_grip_force_n"]
                     for r in rows if CHECK_WINDOW[0]<=r["t_s"]<=CHECK_WINDOW[1])
        status,color = ("두 라인 부하 시험 통과",TEAL) if passed else ("두 라인 부하 기준 미달",RED)
    if case=="exchange_unsigned":
        status, color = "A라인 설치 확인 필요", GOLD
    label(946,610,status,21,color,True)
    label(946,652,"정책 입력은 시리얼별 유량·인계 기록" if case=="exchange_unsigned" else "공압 기준은 이 실험의 설정값",16,MUTED)
    footer = ("계측기 전면은 현장 확인용 표지  ·  영상은 정책 입력에서 제외" if case=="exchange_unsigned"
              else "NVIDIA Isaac Sim  ·  축약 공압·냉각 모델  ·  가상 설비의 정비 후 시험")
    label(23,685,"  ·  ".join(f"{key}   {v['aas_port']} / {v['usd_circuit']} / {v['serial']}" for key,v in bindings.items()),18,WHITE,True)
    label(705,690,footer,14,MUTED)
    return page


def camera(t, case):
    if t < 3 or t >= 9:
        return ((-.2,-7.65,3.45),(.05,-.40,1.02),20)
    if case=="exchange_unsigned":
        # A uses the original cell's C02 port (+0.20 m), B uses C01.
        meter_x = -3.25+.84 if t < 6 else 3.25+.64
        return ((meter_x-.1,-2.13,1.32),(meter_x+.02,-1.27,1.205),53)
    if t < 6:
        return ((-3.60,-3.00,1.36),(-3.21,-1.80,1.07),45)
    return ((3.10,-2.83,1.37),(3.26,-1.79,1.09),50)


def save(path, item):
    tmp = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    tmp.write_text(json.dumps(item,ensure_ascii=False,indent=2,allow_nan=False), encoding="utf-8")
    os.replace(tmp, path)


def run(app, out, cases):
    import numpy as np
    import omni.replicator.core as rep
    import omni.timeline
    import omni.usd
    from isaacsim.core.version import get_version
    from pxr import Gf, Usd, UsdGeom
    from scene.line_utilities import build, port_crosswalk, sample_scene
    ffmpeg,ffprobe = shutil.which("ffmpeg"),shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        raise RuntimeError("Install FFmpeg and put ffmpeg and ffprobe on PATH")
    ctx = omni.usd.get_context()
    previous = out/"manifest.json"
    results = json.loads(previous.read_text(encoding="utf-8"))["cases"] if previous.exists() else {}
    for case in cases:
        folder = out/case
        folder.mkdir(parents=True,exist_ok=True)
        config = CONFIGS[case]
        recorded = simulate(**config)
        bindings = port_crosswalk(recorded)
        # Use a sibling layer for atomic replacement without changing USD reference paths.
        temp_stage = folder / f".build-{uuid4().hex}.usda"
        stage = build(temp_stage,recorded)
        del stage
        scene = folder/"cell.usda"
        os.replace(temp_stage,scene)
        if not ctx.open_stage(str(scene)):
            raise RuntimeError("Isaac Sim could not open "+str(scene))
        for _ in range(8):
            app.update()
        stage = ctx.get_stage()
        for line, binding in bindings.items():
            base = f"/World/Line{line}/Cooling"
            for port in ("C01","C02"):
                if stage.GetPrimAtPath(f"{base}/{port}/LCD").IsActive() or not stage.GetPrimAtPath(f"{base}/Nameplates/{port}"):
                    raise RuntimeError(f"Unexpected legacy display on {line}/{port}")
            tag = stage.GetPrimAtPath(binding["usd_sensor"])
            if (tag.GetAttribute("physical:port").Get()!=binding["aas_port"]
                    or tag.GetAttribute("a2m:circuit").Get()!=binding["usd_circuit"]
                    or tag.GetAttribute("physical:serial").Get()!=binding["serial"]):
                raise ValueError("A port tag and physical installation disagree")
        stage.SetEditTarget(stage.GetSessionLayer())
        timeline = omni.timeline.get_timeline_interface()
        timeline.stop()
        rep.orchestrator.set_capture_on_play(False)
        cam = UsdGeom.Camera.Define(stage,"/World/ReviewCamera")
        cam.CreateHorizontalApertureAttr(36)
        cam.CreateVerticalApertureAttr(20.25)
        cam.CreateClippingRangeAttr((.02,160.))
        pose = cam.AddTransformOp()
        lens = cam.CreateFocalLengthAttr(35.)
        rp = rep.create.render_product(str(cam.GetPath()),RENDER)
        reader = rep.AnnotatorRegistry.get_annotator("rgb",device="cpu")
        reader.attach(rp)
        saved = []
        tmp_video = folder / "inspection.encoding.mp4"
        command = [ffmpeg,"-v","error","-y","-f","rawvideo","-pix_fmt","rgb24",
                   "-video_size",f"{VIDEO[0]}x{VIDEO[1]}","-framerate",str(SAMPLE_HZ),
                   "-i","-","-an","-c:v","libx264","-preset","fast","-crf","18",
                   "-pix_fmt","yuv420p","-movflags","+faststart",str(tmp_video)]
        with subprocess.Popen(command,stdin=subprocess.PIPE) as movie:
            try:
                for i,expected in enumerate(recorded):
                    actual = sample_scene(stage,i)
                    if actual != expected:
                        raise ValueError(f"USD readback differs at {case}/{i}: {actual}")
                    for line,binding in bindings.items():
                        sensor = stage.GetPrimAtPath(binding["usd_sensor"])
                        when = Usd.TimeCode(i)
                        if (not sensor.GetAttribute("telemetry:valid").Get(when)
                                or sensor.GetAttribute("telemetry:flowLpm").Get(when)!=actual["lines"][line]["flow_lpm"]):
                            raise ValueError(f"Physical sensor readback differs at {case}/{line}/{i}")
                    saved.append(actual)
                    t = actual["t_s"]
                    eye,focus,mm = camera(t,case)
                    pose.Set(Gf.Matrix4d().SetLookAt(Gf.Vec3d(*eye),Gf.Vec3d(*focus),Gf.Vec3d(0,0,1)).GetInverse())
                    lens.Set(mm)
                    timeline.set_current_time(t)
                    app.update()
                    rep.orchestrator.step(rt_subframes=5 if i in (0,30,60,90) else 1,delta_time=0.,pause_timeline=True)
                    pixels = reader.get_data()
                    if isinstance(pixels,dict):
                        pixels = pixels["data"]
                    arr = np.asarray(pixels,dtype=np.uint8)
                    if arr.shape[:2] != RENDER[::-1] or arr[:,:,:3].std() < 5.:
                        raise RuntimeError(f"Missing or empty Isaac capture {case} {t}")
                    page = caption(np.ascontiguousarray(arr[:,:,:3]), saved, i, case, bindings)
                    movie.stdin.write(page.tobytes())
                    if i in (10,46,75):
                        page.save(folder/f"frame-{i:03d}.jpg",quality=92)
                    if i % 30 == 0:
                        print("RTX_FRAME",case,i,flush=True)
            finally:
                movie.stdin.close()
            if movie.wait():
                raise RuntimeError(f"Failed to encode {case} film")
        probe = json.loads(subprocess.check_output([ffprobe,"-v","error","-select_streams","v:0",
                           "-show_entries","stream=width,height,nb_frames,duration,r_frame_rate,codec_name",
                           "-of","json",str(tmp_video)]))["streams"][0]
        if (int(probe["nb_frames"]) != len(saved) or (probe["width"],probe["height"]) != VIDEO
                or probe["r_frame_rate"] != f"{SAMPLE_HZ}/1"):
            raise RuntimeError("Encoded film differs from the reviewed frame count, size or cadence")
        target = folder/"inspection.mp4"
        os.replace(tmp_video,target)
        save(folder/"telemetry.json",saved)
        results[case] = {"movie":f"{case}/inspection.mp4","sha256":sha256(target.read_bytes()).hexdigest(),
                         "port_crosswalk":bindings,
                         "config":config, "telemetry_sha256":sha256((folder/"telemetry.json").read_bytes()).hexdigest(),
                         "signed_handover_lines":["B"] if case=="exchange_unsigned" else ["A","B"],
                         "stage":f"{case}/cell.usda","stream":probe,"checked_usd_samples":len(saved),
                         "simultaneous_load":saved[75]}
        reader.detach(rp)
        rp.destroy()
        ctx.close_stage()
        del stage, reader, rp, cam
    save(out/"manifest.json",{"renderer":"NVIDIA Isaac Sim RTX RayTracedLighting","version":list(get_version()),
         "model":"Two-line utility commissioning. Reduced-order flow/pressure/heat and kinematic proof fixtures.",
         "pressure":"bar gauge; idealized local air receiver and calibrated test load, not an IBM pressure trace.",
         "cases":results})
    print("LINE_UTILITY_FILMS_COMPLETE",flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path,default=ROOT/"evidence/line-utilities")
    parser.add_argument("--case",choices=list(CONFIGS),action="append",help="Select one or more cases to refresh")
    args = parser.parse_args()
    out = args.out.resolve()
    sys.argv = sys.argv[:1]
    from isaacsim import SimulationApp
    app = SimulationApp({"headless":True,"renderer":"RayTracedLighting","width":RENDER[0],"height":RENDER[1],
        "multi_gpu":False,"extra_args":["--/app/vulkan=false","--/app/extensions/registryEnabled=false",
                                        "--/crashreporter/enabled=false"]})
    try:
        run(app,out,args.case or list(CONFIGS))
    except BaseException:
        traceback.print_exc()
        sys.stderr.flush()
        sys.stdout.flush()
        os._exit(1)
    app.close()
