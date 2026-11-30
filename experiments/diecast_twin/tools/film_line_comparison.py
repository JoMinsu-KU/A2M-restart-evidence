"""Join matching Isaac RTX footage to a completed rules/GPT comparison."""
import argparse
from datetime import datetime, timedelta
from functools import lru_cache
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageStat


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from control.aob_replay import telemetry_window
from control.line_aas import read_bindings, read_graph

W, H, FPS = 1280, 720, 10
BG, INK, MUTED, RULE = "#f5f6f3", "#172e36", "#4b6269", "#c1ccca"
TEAL, OCHRE = "#007164", "#a34a28"
CASES = {
    "normal": ("normal", "정상 공급", "A라인 블로와 B라인 그리퍼에 동시에 부하를 가한다."),
    "shared_air_drop": ("low", "공용 압축공기 저압", "두 라인이 동시에 공기를 쓰면서 공용 배관 압력이 떨어진다."),
    "exchange_unsigned": ("exchange_unsigned", "유량계 교체 후 A라인 설치 기록 누락", "교체 작업은 완료 처리됐지만 A라인에는 서명된 설치 확인 기록이 없다."),
}
METHODS = (("rules", "그래프 기반 규칙"), ("gpt", "GPT 기반 A2M"))
ACTIONS = {"RECOMMEND_RESTART": "재개 권고", "HOLD": "보류", "REQUEST_CHECK": "현장 확인"}
GUARD = {"SUPPORTED": "근거 확인", "INCOMPLETE_EVIDENCE": "재개 근거 부족",
         "UNSUPPORTED_HOLD": "보류 근거 부족", "INVALID_OR_MISSING_CITATION": "인용 근거 부족",
         "VERIFIED_LIMIT_VIOLATION": "기준 이탈", "ADDITIONAL_CHECK_REQUESTED": "추가 점검 요청",
         "INVALID_ACTION": "권고 형식 오류"}
CLIP_START, CLIP_DURATION = 2.5, 6.5  # up to the common 9 s decision instant
ENCODE = ["-an", "-c:v", "libx264", "-crf", "18", "-preset", "fast", "-pix_fmt", "yuv420p",
          "-r", str(FPS), "-threads", "3", "-video_track_timescale", "10000"]


def read(path):
    return json.loads(path.read_bytes())


def digest(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check_probes(trace, snapshot):
    physics = {row["t_s"]: row for row in snapshot["physics"]}
    for step in trace:
        tool, row, args = step["tool"], step["result"], step["arguments"]
        if tool not in ("probe_air", "probe_cooling") or "error" in row:
            continue
        if tool == "probe_air":
            scope = args["scope"]
            samples = [physics[t] if scope == "HEADER" else physics[t]["lines"][scope] for t in row["t_s"]]
        else:
            readings = {r["t_s"]: r for r in snapshot["readings"][args["serial"]]}
            samples = [readings[t] for t in row["t_s"]]
        require(len(samples) == row["n_valid"], "Probe sample count differs from its logged window")
        for stat, fn in (("minimum", min), ("maximum", max)):
            for channel, value in row[stat].items():
                require(fn((s[channel] for s in samples), default=None) == value,
                        f"The {tool} readout for {channel} differs from its physical samples")


def inspect_run(comparison, footage):
    report, run = read(comparison), read(comparison.parent / "manifest.json")
    require(report["run_id"] == run["run_id"] and run["gpt"] and report["complete"], "Incomplete comparison")
    require(report["model"] and run["model"] == report["model"], "Missing or inconsistent GPT model")
    film = read(footage / "manifest.json")
    require("Isaac" in film["renderer"], "An Isaac capture manifest is required")
    results = {}
    for case, (folder, _, _) in CASES.items():
        source = film["cases"][folder]
        video = footage / source["movie"]
        require(sha256(video.read_bytes()).hexdigest() == source["sha256"], f"Movie hash mismatch: {case}")
        telemetry = footage / folder / "telemetry.json"
        require(sha256(telemetry.read_bytes()).hexdigest() == source["telemetry_sha256"], f"Telemetry hash mismatch: {case}")
        rows = read(telemetry)
        trial = comparison.parent / case / "with_ibm"
        snapshot = read(trial / "snapshot.json")
        require(run["public_inputs"][case + "/with_ibm"] == digest(snapshot), "Snapshot hash mismatch: " + case)
        require(rows == snapshot["physics"] and len(rows) == source["checked_usd_samples"] == 121,
                f"USD capture and trial have different physical measurements: {case}")
        require(rows[75] == source["simultaneous_load"], "Capture manifest disagrees at simultaneous load")
        graph = read_graph(snapshot["aas_environment"])["lines"]
        for line, circuit in (("A", "C02"), ("B", "C01")):
            port = source["port_crosswalk"][line]
            require(port["aas_port"] == graph[line]["cooling_port"] and port["usd_circuit"] == circuit
                    and port["usd_sensor"] == f"/World/Line{line}/Cooling/{circuit}/Flowmeter",
                    f"AAS and USD ports differ: {case}/{line}")
            require(all(r["lines"][line]["meter_serial"] == port["serial"] for r in rows),
                    f"Filmed nameplate and physical meter serial differ: {case}/{line}")
        require(snapshot["include_history"] and snapshot["history_day"] == "2020-04-20",
                f"Historical window differs: {case}")
        bindings = read_bindings(snapshot["aas_environment"], snapshot["evaluated_at"])
        if case == "exchange_unsigned":
            receipts = bindings["signed_receipts"]
            require(source["signed_handover_lines"] == ["B"] and len(bindings["orders"]) == 2
                    and len(receipts) == 1 and receipts[0]["serial"] == "FT-A",
                    "The exchange film requires a dated B installation receipt and a missing A receipt")
        else:
            require(not bindings["orders"], f"Unexpected meter exchange orders: {case}")
        methods = report["cases"][case]["with_ibm"]
        for method, _ in METHODS:
            arm = methods[method]
            require(arm == read(trial / (method + ".json")), f"Report and arm log differ: {case}/{method}")
            require(arm["status"] == "completed" and arm["call_count"] == len(arm["trace"])
                    and not arm["production_command_sent"], f"Inconsistent trial: {case}/{method}")
            require(all(item["step"] == n for n, item in enumerate(arm["trace"], 1)), "Invalid trace order")
            check_probes(arm["trace"], snapshot)
            if method == "gpt":
                require(any(s.get("status") == "completed" and s.get("response_id")
                            for s in arm["model_steps"]), f"No completed provider response: {case}")
        results[case] = (video, rows[75], methods)
    return report, results


@lru_cache(maxsize=48)
def font(size, bold=False):
    base = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    return ImageFont.truetype(str(base / ("malgunbd.ttf" if bold else "malgun.ttf")), size)


def write(draw, x, y, message, size=27, color=INK, bold=False, width=None):
    face = font(size, bold)
    if width is not None:
        while size > 18 and draw.textlength(message, font=face) > width:
            size -= 1
            face = font(size, bold)
        require(draw.textlength(message, font=face) <= width, f"Text overflow: {message}")
    draw.text((x, y), message, font=face, fill=color, anchor="lt", stroke_width=0)


def page(kicker, title, sub):
    image = Image.new("RGB", (W, H), BG)
    draw = ImageDraw.Draw(image)
    write(draw, 60, 42, kicker, 22, TEAL, True)
    write(draw, 60, 86, title, 48, INK, True, 1160)
    write(draw, 60, 164, sub, 26, MUTED, width=1160)
    draw.line((60, 222, 1220, 222), fill=RULE, width=2)
    return image, draw


def intro(report):
    image, d = page("Isaac Sim  /  다이캐스팅", "두 주조 라인의 재가동 점검",
                    "같은 센서값과 정비기록을 받은 규칙과 GPT가 어떤 점검을 먼저 선택했는지 비교했다.")
    for idx, (_, title, _) in enumerate(CASES.values(), 1):
        y = 268 + (idx - 1) * 86
        write(d, 64, y + 4, f"0{idx}", 35, TEAL, True)
        write(d, 140, y, title, 38, INK, True)
    write(d, 64, 564, f"모델  {report['model']}     |     IBM 이력 제공 조건     |     방식·사례당 1회", 26, MUTED)
    write(d, 64, 626, "화면의 라인 상태는 디지털 트윈의 계산값이다. 재개 권고는 설비를 작동시키지 않는다.", 23, MUTED)
    return image


def history_card(arms):
    channel = "Pneumatic_Panel_Pressure_bar"
    replay = telemetry_window("mp_1", "2020-04-20", "2020-04-27", "2020-04-27", channel)
    evidence = [step["result"]["air_duty_history"] for _, _, methods in arms.values()
                for method, _ in METHODS for step in methods[method]["trace"]
                if step["tool"] == "get_ibm_history" and "air_duty_history" in step["result"]]
    require(evidence and all(r["coverage"] == replay["coverage"] for r in evidence), "IBM replay differs from run")
    coverage = replay["coverage"]
    available = {r["timestamp"] for r in replay["samples"]}
    rate = coverage["samples"] / coverage["expected_bins"]
    hours = int(coverage["channels"][channel]["age_at_as_of_s"] / 3600)
    image, d = page("IBM AssetOpsBench  /  질문 #1003", "정비 후 일주일, 공압 기록은 어디까지 남았나",
                    "철도 공압장치 mp_1의 패널 압력. IBM 질문은 4월 19일 정비 후 상태를 점검하도록 한다.")
    for day in range(7):
        x = 66 + day * 167
        write(d, x, 286, f"4.{20+day}", 26, INK, True)
        for hour in range(24):
            stamp = (datetime(2020, 4, 20) + timedelta(days=day, hours=hour)).isoformat()
            left, top = x + (hour % 6)*23, 344 + (hour//6)*22
            d.rectangle((left, top, left+18, top+16), fill=TEAL if stamp in available else "#ccd3d1")
    write(d, 65, 463, f"168시간 중 {len(available)}시간 관측  ({rate:.0%})", 36, INK, True)
    write(d, 66, 528, f"4월 27일 0시 기준, 마지막 관측은 {hours}시간 전", 30, OCHRE, True)
    write(d, 66, 610, "한 칸은 1시간. 초록은 관측값, 회색은 결측이다. 주조 라인의 현재 압력은 별도로 측정한다.", 23, MUTED)
    return image


def tool_label(step):
    name, arg = step["tool"], step["arguments"]
    if name == "probe_air":
        site = "공용 배관" if arg["scope"] == "HEADER" else arg["scope"]+"라인"
        moment = {"loaded": "부하 중", "idle": "대기 중"}[arg["window"]]
        return f"{site} 공압  ·  {moment}"
    if name == "probe_cooling":
        moment = {"background": "배경 구간", "valve_open": "밸브 개방"}[arg["window"]]
        return f"{arg['serial']} 유량  ·  {moment}"
    return {"get_line_graph":"AAS 설비 연결 관계", "get_ibm_history":"IBM 정비·센서 이력",
            "get_meter_bindings":"유량계 설치·서명 기록"}[name]


def sequence(case, methods):
    _, title, subtitle = CASES[case]
    image, d = page(title, "점검을 선택한 순서", subtitle)
    d.line((640, 251, 640, 654), fill=RULE, width=2)
    for i, (method, label) in enumerate(METHODS):
        arm, x = methods[method], 63 + i * 602
        write(d, x, 247, label, 33, INK, True)
        write(d, x+340, 255, f"조회 {arm['call_count']}회", 25, TEAL, True)
        for j, step in enumerate(arm["trace"], 1):
            y = 309 + (j-1)*31
            write(d, x, y+2, f"{j:02d}", 19, TEAL, True)
            label = tool_label(step)
            if step["result"].get("error"):
                label += "  ·  조회 실패"
            write(d, x+50, y, label, 24, INK, width=495)
    write(d, 63, 668, "번호는 실제 호출 순서이며, 최종 보고는 조회 횟수에서 제외했다.", 21, MUTED)
    return image


def decisions(case, measurement, methods):
    title = CASES[case][1]
    a, b = measurement["lines"]["A"], measurement["lines"]["B"]
    observation = (f"동시 부하 7.5초   공용 {measurement['header_bar']:.2f} bar(g)     "
                   f"A 블로 {a['blow_nl_min']:.1f} NL/min     B 그립 {b['grip_force_n']:.1f} N")
    if case == "exchange_unsigned":
        observation = (f"영상의 7.5초 물리값   A라인 P17 / C02   {a['flow_lpm']:.2f} L/min"
                       f"     B라인 P24 / C01   {b['flow_lpm']:.2f} L/min")
    image, d = page(title, "최초 권고와 공통 검증 결과", observation)
    for idx, (method, label) in enumerate(METHODS):
        arm = methods[method]
        x = 64 + idx*602
        write(d, x, 254, label, 33, INK, True)
        for j, line in enumerate(("A", "B")):
            y = 328 + j * 95
            entry = arm["lines"][line]
            raw, guarded = ACTIONS[entry["raw_action"]], ACTIONS[entry["final_action"]]
            corrected = entry["raw_action"] != entry["final_action"]
            write(d, x, y, line+"라인", 27, MUTED, True)
            write(d, x+95, y-3, f"{raw}  →  {guarded}", 33, OCHRE if corrected else INK, True, 465)
            discrimination = arm["first_discriminating_by_line"][line]
            evidence = f"첫 판단 근거 {discrimination['step']}번째" if discrimination else "판단 근거 미확보"
            review = GUARD[entry["guard_reason"]]
            write(d, x+95, y+40, f"{evidence}   ·   {review}", 21,
                  OCHRE if entry["guard_reason"] == "UNSUPPORTED_HOLD" else MUTED, width=457)
        count = sum(bool(v["querying_human"]) for v in arm["lines"].values())
        write(d, x, 546, f"현장 확인 요청   {count}개 라인", 27, TEAL, True)
    d.line((640, 251, 640, 594), fill=RULE, width=2)
    if any(item["guard_reason"] == "UNSUPPORTED_HOLD" for arm in methods.values() for item in arm["lines"].values()):
        write(d, 65, 624, "공통 검증은 근거가 부족한 재개를 차단한다. 근거가 부족한 보류는 표시한 뒤 유지한다.", 22, MUTED)
    else:
        write(d, 65, 624, "화살표 왼쪽은 방식별 최초 권고, 오른쪽은 같은 소프트웨어 검증 규칙을 거친 결과다.", 22, MUTED)
    return image


def across_cases(report):
    image, d = page("전체 비교  /  IBM 이력 제공·제외", "이력을 제공하자 어떤 선택이 달라졌나",
                    "같은 물리 조건의 두 실행에서 점검 경로와 검증 전 최초 권고를 각각 비교했다.")
    write(d, 65, 273, "방식", 26, MUTED, True)
    write(d, 475, 273, "조회 경로가 달라진 사례", 26, MUTED, True)
    write(d, 883, 273, "권고가 달라진 사례", 26, MUTED, True)
    for i, (key, label) in enumerate(METHODS):
        paths_changed = actions_changed = count = 0
        for conditions in report["cases"].values():
            if "without_ibm" not in conditions:
                continue
            a, b = (conditions[k][key] for k in ("with_ibm", "without_ibm"))
            require(a["status"] == b["status"] == "completed", "Incomplete paired trial")
            paths = [[(s["tool"], s["arguments"]) for s in v["trace"]] for v in (a,b)]
            actions = [[v["lines"][line]["raw_action"] for line in ("A", "B")] for v in (a,b)]
            count += 1
            paths_changed += paths[0] != paths[1]
            actions_changed += actions[0] != actions[1]
        require(count > 0, "No paired with/without-IBM trials for the summary")
        y = 350 + i*103
        write(d, 65, y, label, 34, INK, True)
        write(d, 481, y-4, f"{paths_changed} / {count}건", 42, TEAL, True)
        write(d, 886, y-4, f"{actions_changed} / {count}건", 42, INK, True)
    write(d, 65, 575, "조회 경로에는 도구 순서와 대상·측정 구간의 차이가 포함된다.", 24, MUTED)
    write(d, 65, 626, "조건당 1회 실행했으므로 GPT의 응답 변동도 함께 반영된다.", 24, MUTED)
    return image


def ffmpeg(args, **kwargs):
    return subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *map(str, args)],
                          check=True, **kwargs)


def frame(path, at):
    out = ffmpeg(["-ss", at, "-i", path, "-frames:v", "1", "-c:v", "png", "-threads", "1",
                  "-f", "image2pipe", "-"], stdout=subprocess.PIPE)
    with Image.open(BytesIO(out.stdout)) as image:
        return image.convert("RGB")


def render(comparison, footage, output):
    report, cases = inspect_run(comparison, footage)
    output.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as temporary:
        temp = Path(temporary)
        pieces, checkpoints = [], []
        total = 0.
        def add(media, duration):
            nonlocal total
            k = len(pieces)
            part = temp / f"part-{k}.mp4"
            if isinstance(media, Image.Image):
                png = temp / f"card-{k}.png"
                media.save(png)
                ffmpeg(["-loop", "1", "-framerate", FPS, "-i", png, "-t", duration, *ENCODE, part])
                reference = media
            else:
                ffmpeg(["-ss", CLIP_START, "-i", media, "-t", duration, *ENCODE, part])
                reference = frame(media, CLIP_START + 2.)
            checkpoints.append((total + 2., reference))
            total += duration
            pieces.append(part)
        add(intro(report), 4.5)
        add(history_card(cases), 7.5)
        for case, (video, sample, methods) in cases.items():
            add(video, CLIP_DURATION)
            add(sequence(case, methods), 9.0)
            add(decisions(case, sample, methods), 7.5)
        add(across_cases(report), 7.)
        index = temp / "pieces.txt"
        index.write_text("".join(f"file '{p.name}'\n" for p in pieces), encoding="ascii")
        movie = temp / "result.mp4"
        ffmpeg(["-f", "concat", "-safe", "1", "-i", index, "-c", "copy", "-movflags", "+faststart", movie])
        probe = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-show_streams",
            "-select_streams", "v:0", "-of", "json", str(movie)]))["streams"][0]
        require((probe["codec_name"], probe["width"], probe["height"], probe["r_frame_rate"]) ==
                ("h264", W, H, f"{FPS}/1") and int(probe["nb_frames"]) == round(total*FPS)
                and abs(float(probe["duration"])-total)<.01, "Final video size or timing differs")
        for at, reference in checkpoints:
            actual = frame(movie, at)
            error = max(ImageStat.Stat(ImageChops.difference(actual, reference)).mean)
            require(error < 7.5, f"Decoded frame differs from expected chapter at {at} seconds ({error:.2f})")
        os.replace(movie, output)
    print(f"{output}  |  {total:.1f} s, {round(total*FPS)} frames, {len(checkpoints)} chapter frames verified")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--comparison", type=Path, required=True)
    parser.add_argument("--footage", type=Path, default=ROOT/"evidence/line-utilities")
    parser.add_argument("--output", type=Path, default=ROOT/"evidence/line-restart/decision-replay.mp4")
    args = parser.parse_args()
    render(args.comparison, args.footage, args.output)
