"""Record the measured post-maintenance circulation tests in the Isaac Sim RTX viewport."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
CASES = ("normal", "partial_blockage")
WIDTH, HEIGHT, FPS, DURATION = 1440, 810, 20, 19
SECTION_STARTS = (0, 3, 6, 16)


def camera_pose(t):
    """The aisle and instrument cameras move along short, unobstructed tracks."""
    if t < 3:
        name, duration = "Overview", 3
        start = ((-4.35, -6.95, 3.13), (-.03, 0, 1.17), 34)
        end = ((-3.88, -6.05, 2.92), (.10, -.10, 1.19), 34)
        progress = t / duration
    elif t < 6:
        name, duration = "Cooling", 3
        start = ((.13, -3.12, 1.79), (1.18, -1.12, 1.08), 44)
        end = ((.32, -2.70, 1.58), (.94, -1.16, 1.18), 46)
        progress = (t - 3) / duration
    elif t < 16:
        # C01 and C02 LCDs face -Y, centred at x=.64/.84 m, y=-1.286 m.
        name, duration = "Meters", 10
        start = ((.689, -2.06, 1.282), (.748, -1.254, 1.210), 48)
        end = ((.743, -1.895, 1.248), (.743, -1.263, 1.207), 50)
        progress = (t - 6) / duration
    else:
        name, duration = "Tooling", 3
        start = ((-1.18, -1.93, 2.07), (-.04, 0, 1.39), 38)
        end = ((-1.11, -1.89, 2.00), (-.072, 0, 1.37), 38)
        progress = min(1, (t - 16) / 2)
    alpha = progress * progress * (3 - 2 * progress)
    eye, target = (
        tuple(a + alpha * (b - a) for a, b in zip(v1, v2))
        for v1, v2 in zip(start[:2], end[:2])
    )
    return name, eye, target, start[2] + alpha * (end[2] - start[2])


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(app, out):
    import numpy as np
    import omni.replicator.core as rep
    import omni.timeline
    import omni.usd
    from PIL import Image
    from pxr import Gf, UsdGeom
    from isaacsim.core.version import get_version
    from scene.cell import sample_scene, update_instruments

    out.mkdir(parents=True, exist_ok=True)
    stage_path = ROOT / "cell.usda"
    context = omni.usd.get_context()
    if not context.open_stage(str(stage_path)):
        raise RuntimeError("Unable to open the measured cooling cell")
    for _ in range(8):
        app.update()
    stage = context.get_stage()
    stage.SetEditTarget(stage.GetSessionLayer())
    timeline = omni.timeline.get_timeline_interface()
    timeline.stop()
    rep.orchestrator.set_capture_on_play(False)
    movie_cam = UsdGeom.Camera.Define(stage, "/World/Cameras/CirculationRecording")
    movie_cam.CreateHorizontalApertureAttr(36)
    movie_cam.CreateVerticalApertureAttr(20.25)
    movie_cam.CreateClippingRangeAttr((.018, 130))
    transform = movie_cam.AddTransformOp()
    lens = movie_cam.CreateFocalLengthAttr(40)
    rp = rep.create.render_product(str(movie_cam.GetPath()), (WIDTH, HEIGHT))
    rgb = rep.AnnotatorRegistry.get_annotator("rgb", device="cpu")
    rgb.attach(rp)
    stage_digest = sha(stage_path)
    results = {}
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise FileNotFoundError("ffmpeg must be on PATH")
    for case in CASES:
        folder = out / case
        folder.mkdir(exist_ok=True)
        base = ROOT / "evidence" / case
        source = base / "telemetry.json"
        samples = json.loads(source.read_text(encoding="utf-8"))
        if [s["time_s"] for s in samples] != list(range(17)):
            raise ValueError("Expected 17 captured one-second instrument samples")
        decision = json.loads((base / "review.json").read_text(encoding="utf-8"))["decision"]
        expected = "HOLD" if case == "partial_blockage" else "RECOMMEND_RESTART"
        if decision["action"] != expected:
            raise ValueError("The case review did not match the expected recording")
        case_frames = []
        pending = folder / "raw.encoding.mp4"
        with subprocess.Popen(
            [ffmpeg, "-loglevel", "error", "-y", "-f", "rawvideo", "-pixel_format", "rgb24",
             "-video_size", f"{WIDTH}x{HEIGHT}", "-framerate", str(FPS), "-i", "-",
             "-an", "-c:v", "libx264", "-preset", "fast", "-crf", "16", "-pix_fmt", "yuv420p",
             "-movflags", "+faststart", str(pending)], stdin=subprocess.PIPE
        ) as encoder:
            try:
                for frame_i in range(FPS * DURATION):
                    t = frame_i / FPS
                    sec = min(16, int(t))
                    if frame_i % FPS == 0:
                        update_instruments(stage, samples[sec])
                        actual = sample_scene(stage)
                        if actual != samples[sec]["circuits"]:
                            raise ValueError(f"{case} instrument readback differs at {sec} s")
                    view, eye, center, focal = camera_pose(t)
                    m = Gf.Matrix4d().SetLookAt(Gf.Vec3d(*eye), Gf.Vec3d(*center), Gf.Vec3d(0, 0, 1))
                    transform.Set(m.GetInverse())
                    lens.Set(focal)
                    app.update()
                    for _ in range(8 if frame_i == 0 else 3 if t in SECTION_STARTS else 1):
                        rep.orchestrator.step(rt_subframes=2, delta_time=0.0, pause_timeline=True)
                    pixels = rgb.get_data()
                    if isinstance(pixels, dict):
                        pixels = pixels["data"]
                    arr = np.asarray(pixels, dtype=np.uint8)
                    if arr.shape[:2] != (HEIGHT, WIDTH) or not np.any(arr[:, :, :3]):
                        raise RuntimeError(f"Missing render at {case} {t}")
                    color = np.ascontiguousarray(arr[:, :, :3])
                    encoder.stdin.write(color.tobytes())
                    if frame_i in (0, 4*FPS, 6*FPS, 12*FPS, 15*FPS, 16*FPS, 18*FPS):
                        Image.fromarray(color).save(folder / f"{sec:02d}_{frame_i:03d}_{view}.jpg", quality=95)
                    if frame_i % (4 * FPS) == 0:
                        print("RECORDED", case, t, view, flush=True)
                    case_frames.append({"frame": frame_i, "video_s": t, "sensor_s": sec, "camera": view})
            finally:
                encoder.stdin.close()
            if encoder.wait() != 0:
                raise RuntimeError(f"H.264 encoder failed for {case}")
        os.replace(pending, folder / "raw.mp4")
        results[case] = {"film": case + "/raw.mp4", "sha256": sha(folder / "raw.mp4"),
                         "telemetry_sha256": sha(source), "decision": decision,
                         "motion": "Tooling remains in its recorded maintenance pose pending restart authority.",
                         "frames": case_frames}
        (folder / "frames.json").write_text(json.dumps(results[case], indent=2), encoding="utf-8")
    rgb.detach(rp)
    rp.destroy()
    if sha(stage_path) != stage_digest:
        raise RuntimeError("Reference scene was modified")
    manifest = {"renderer": "NVIDIA Isaac Sim RTX RayTracedLighting", "isaac_version": list(get_version()),
                "width": WIDTH, "height": HEIGHT, "fps": FPS, "duration_s": DURATION,
                "scope": "Rendered camera recording of saved USD instrument readbacks; 16 s test followed by final-state hold.",
                "stage_sha256": stage_digest, "cases": results}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print("CASE_RECORDINGS_COMPLETE", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "evidence/case-captures")
    target = parser.parse_args().out.resolve()
    sys.argv = sys.argv[:1]
    from isaacsim import SimulationApp
    app = SimulationApp({"headless": True, "width": WIDTH, "height": HEIGHT,
                         "multi_gpu": False, "renderer": "RayTracedLighting",
                         "extra_args": ["--/app/vulkan=false", "--/app/extensions/registryEnabled=false",
                                        "--/crashreporter/enabled=false"]})
    try:
        run(app, target)
    except BaseException:
        traceback.print_exc()
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(1)
    app.close()
