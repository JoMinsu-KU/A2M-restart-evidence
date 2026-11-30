"""Place the recorded C02 observations alongside two 19-second Isaac Sim camera takes."""
import argparse
import hashlib
import json
import os
from functools import lru_cache
from pathlib import Path
import subprocess
import sys
import tempfile

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from control.aas import child, val


FPS = 20
SIZE = (1440, 810)
CASES = {"normal": "01_정상_냉각확인_및_주조.mp4", "partial_blockage": "02_비정상_냉각회로_부분막힘.mp4"}
BG, CARD, EDGE = "#101b20", "#1c2b32", "#41545a"
WHITE, MUTED, GREEN, AMBER = "#f3f7f6", "#b3c5c7", "#77dac1", "#ffbd79"


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def stream_info(path):
    output = subprocess.check_output([
        "ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
        "stream=width,height,r_frame_rate,nb_frames,pix_fmt", "-of", "json", str(path)])
    info = json.loads(output)["streams"][0]
    if (info["width"], info["height"]) != SIZE or info["r_frame_rate"] != "20/1":
        raise ValueError(f"Unexpected source format: {path}, {info}")
    return int(info["nb_frames"])


@lru_cache(maxsize=20)
def font(size, bold):
    fname = "malgunbd.ttf" if bold else "malgun.ttf"
    path = os.environ.get("DIECAST_KOREAN_FONT") or str(Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / fname)
    return ImageFont.truetype(path, size)


def label(draw, xy, message, size, color=WHITE, bold=False, anchor="lt"):
    draw.text(xy, message, fill=color, font=font(size, bold), anchor=anchor)


def trend(draw, rows, sec, band, accent):
    left, right, top, bottom = 1102, 1386, 326, 430
    def xy(t, flow):
        return (left + (right-left)*t/16, bottom-(bottom-top)*flow/2.7)
    draw.rectangle((left, xy(0, band[1])[1], right, xy(0, band[0])[1]), fill="#274b44")
    for amount in (0, 1, 2):
        y = round(xy(0, amount)[1])
        draw.line((left, y, right, y), fill=EDGE)
        label(draw, (left-9, y), str(amount), 15, MUTED, anchor="rm")
    for t in (0, 8, 16):
        x = xy(t, 0)[0]
        label(draw, (x, bottom+7), str(t) + "초", 15, MUTED, anchor="mt")
    pts = [xy(row["time_s"], row["circuits"]["C02"]["flow_lpm"]) for row in rows
           if row["time_s"] <= sec and row["circuits"]["C02"]["sensor_valid"]]
    if pts:
        if len(pts) > 1:
            draw.line(pts, fill=accent, width=4)
        x, y = pts[-1]
        draw.ellipse((x-4, y-4, x+4, y+4), fill=accent)


def cue(sec, row, normal, final_values):
    if sec < 2:
        return "금형 냉각 회로 C02 정비 중", "정비가 끝난 뒤 순환 시험을 시작합니다."
    if sec < 4:
        return "정비 완료 · 순환 시험 준비", "냉각기는 정상입니다. 이제 정비한 회로의 유량을 확인합니다."
    if sec < 7:
        return "냉각수 순환 시작", "유량계가 1초마다 두 회로의 유량을 기록합니다."
    if sec < 16:
        amount = row["circuits"]["C02"]["flow_lpm"]
        if normal:
            return "C02 유량이 시험 범위에 들어왔습니다", f"정비 회로에서 현재 {amount:.2f} L/min이 흐릅니다."
        return "C02 유량이 시험 하한에 못 미칩니다", f"비교 회로는 정상이고, 부분적으로 막힌 C02에는 {amount:.2f} L/min이 흐릅니다."
    if normal:
        return "A2M 재개 권고 · 작업자 확인 후 주조 시작", f"마지막 세 번의 C02 유량이 모두 {final_values[0]:.2f} L/min으로 시험 범위에 들었습니다."
    return "A2M 생산 보류 · 금형 대기", f"마지막 세 번의 C02 유량이 모두 {final_values[0]:.2f} L/min이어서 주조가 시작되지 않습니다."


def dashboard(name, rows, sec, band, final_values):
    normal = name == "normal"
    accent = GREEN if normal else AMBER
    row = rows[min(sec, 16)]
    sample = row["circuits"]["C02"]
    flow = sample["flow_lpm"] if sample["sensor_valid"] else None
    im = Image.new("RGB", SIZE, BG)
    d = ImageDraw.Draw(im)
    label(d, (31, 14), "고압 다이캐스팅   /   금형 냉각 회로 C02", 20, MUTED)
    title = "정상 운전" if normal else "비정상 운전 · 냉각 회로 부분 막힘"
    label(d, (28, 46), title, 40, WHITE, True)
    stage = "정비 후 순환 시험" if sec < 16 else "순환 시험 종료"
    label(d, (1411, 61), f"{stage}     {min(sec, 16):02d} / 16초", 23, MUTED, anchor="rt")
    d.rectangle((1040, 114, 1412, 671), fill=CARD)
    label(d, (1066, 138), "정비 회로  C02", 24, WHITE, True)
    label(d, (1066, 184), "—" if flow is None else f"{flow:.2f}", 57, accent, True)
    label(d, (1387, 214), "L/min", 24, MUTED, anchor="rt")
    label(d, (1067, 267), f"시험 범위   {band[0]:.1f}–{band[1]:.1f} L/min", 21, GREEN)
    trend(d, rows, min(sec, 16), band, accent)
    d.line((1066, 474, 1388, 474), fill=EDGE)
    other = row["circuits"]["C01"]
    metrics = [
        ("비교 회로 C01", f"{other['flow_lpm']:.2f} L/min" if other["sensor_valid"] else "측정 전"),
        ("C02 냉각수 입구", f"{sample['inlet_c']:.1f} °C" if flow is not None else "측정 전"),
        ("C02 냉각수 출구", f"{sample['outlet_c']:.1f} °C" if flow is not None else "측정 전"),
    ]
    for i, (key, value) in enumerate(metrics):
        y = 500 + i*55
        label(d, (1067, y), key, 20, MUTED)
        label(d, (1388, y), value, 23, WHITE, True, "rt")
    title, detail = cue(sec, row, normal, final_values)
    d.rectangle((28, 703, 34, 788), fill=accent)
    label(d, (51, 702), title, 34, WHITE, True)
    label(d, (53, 759), detail, 22, MUTED)
    return im


def export(case, evidence, captures, output_dir):
    folder = evidence / case
    rows = read(folder/"telemetry.json")
    if [r["time_s"] for r in rows] != list(range(17)):
        raise ValueError("Expected the complete 0–16 second circulation test")
    review = read(folder/"review.json")
    expected = "RECOMMEND_RESTART" if case == "normal" else "HOLD"
    if review["decision"]["action"] != expected or review["target_circuit"] != "C02":
        raise ValueError("The retained decision no longer matches the recorded scenario")
    ui = read(evidence/"console-smoke/console-smoke.json")
    if not ui["passed"] or ui["confirmed_case"] != "normal" or "completed partial_blockage" not in ui["interlocks"]:
        raise ValueError("Expected a verified operator confirmation and the observed blockage interlock")
    calls = {s["tool"]:s["result"] for s in review["trace"]}
    policy = child(calls["get_submodels"], "ReviewPolicy")
    band = (float(val(policy, "LowerFlow")), float(val(policy, "UpperFlow")))
    chosen = set(review["decision"]["evidence_ids"])
    final_values = [r["flow_lpm"] for r in calls["get_circuit_observations"]["records"] if r["id"] in chosen]
    if chosen != {"C02.14","C02.15","C02.16"} or len(final_values) != 3 or len(set(final_values)) != 1:
        raise ValueError("The final three readings changed. Recheck the decision caption.")
    raw = captures/case/"raw.mp4"
    take = read(captures/case/"frames.json")
    if (take["sha256"] != hashlib.sha256(raw.read_bytes()).hexdigest()
            or take["telemetry_sha256"] != hashlib.sha256((folder/"telemetry.json").read_bytes()).hexdigest()
            or take["decision"] != review["decision"]):
        raise ValueError("Recording and displayed readings belong to different runs")
    expected_seconds = [min(i//FPS,16) for i in range(19*FPS)]
    if stream_info(raw) != len(expected_seconds) or [r["sensor_s"] for r in take["frames"]] != expected_seconds:
        raise ValueError("The 19-second take must match the telemetry clock")
    production = evidence/"production/die-casting-cycle.mp4"
    dest = output_dir/CASES[case]
    output_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="edit-", dir=captures, ignore_cleanup_errors=True) as temp:
        tmp = Path(temp)
        for sec in range(19):
            dashboard(case, rows, sec, band, final_values).save(tmp / f"panel-{sec:02d}.png")
        args = ["ffmpeg","-v","error","-nostdin","-y","-i",str(raw),
                "-framerate","1","-i",str(tmp/"panel-%02d.png")]
        filters = ("[1:v]fps=20,setsar=1[board];[0:v]scale=992:558:flags=lanczos,setsar=1[cam];"
                   "[board][cam]overlay=28:114:shortest=1,setsar=1,format=yuv420p")
        total = 19*FPS
        if case == "normal":
            check = read(evidence/"production/physics-check.json")
            if not check["passed"] or check["authorization"]["case"] != "normal":
                raise ValueError("The production recording must be an approved normal run")
            total += stream_info(production)
            args += ["-i", str(production)]
            filters += "[prefix];[2:v]setsar=1[cycle];[prefix][cycle]concat=n=2:v=1:a=0"
        pending = tmp/"finished.mp4"
        subprocess.run(args+["-filter_complex",filters+"[out]","-map","[out]","-an","-c:v","libx264",
                             "-preset","fast","-crf","17","-pix_fmt","yuv420p","-movflags","+faststart",
                             str(pending)],check=True)
        if stream_info(pending) != total:
            raise RuntimeError("Export did not preserve the expected frame count")
        subprocess.run(["ffmpeg","-v","error","-xerror","-nostdin","-i",str(pending),
                        "-map","0:v:0","-f","null","-"],check=True)
        os.replace(pending, dest)
    print(f"{total/FPS:.1f} s   {dest}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=CASES)
    parser.add_argument("--evidence", type=Path, default=ROOT/"evidence")
    parser.add_argument("--captures", type=Path, default=ROOT/"evidence/case-captures")
    parser.add_argument("--out", type=Path, default=ROOT/"녹화영상")
    args = parser.parse_args()
    for case in ([args.case] if args.case else CASES):
        export(case,args.evidence,args.captures,args.out)
