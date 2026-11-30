"""Pack recorded Isaac/MCP cases and camera renders into a self-contained HTML viewer."""

import argparse
import base64
from bisect import bisect_left
import hashlib
import json
from pathlib import Path


CASES = ("normal", "missing", "stale", "partial_blockage")
CAMERAS = ("Overview", "Tooling", "Cooling", "Operator")
TEMPLATES = Path(__file__).with_name("viewer_assets")


def read_json(file):
    return json.loads(file.read_text(encoding="utf-8-sig"))


def read_production(evidence_root):
    folder = evidence_root / "production"
    if not (folder / "physics-check.json").is_file():
        return None
    check = read_json(folder / "physics-check.json")
    trace = read_json(folder / "physics-trace.json")
    trace_hash = hashlib.sha256((folder / "physics-trace.json").read_bytes()).hexdigest()
    if len(trace["rows"]) != check["logged_steps"] or not trace["rows"]:
        raise ValueError("Recorded production steps differ from physics check")
    series = []
    for row in trace["rows"]:
        mech, thermal = row["mechanical"], row["thermal"]
        series.append(
            [
                row["t"],
                row["phase"],
                row["dosing"]["flow_m3_s"] * 1000,
                thermal["metal_temp_c"],
                thermal["solid_fraction"] * 100,
                mech["clamp_m"] * 1000,
                thermal["fill_fraction"] * 100,
                thermal["cavity_pressure_pa"] / 1e6,
                mech["ejector_m"] * 1000,
                mech["part_position_m"][2],
                mech["catcher_contact_count"],
                thermal["coolant_outlet_c"],
                thermal["die_temp_c"],
            ]
        )
    p = {
        "check": check,
        "source": trace["source"],
        "series": series,
        "transitions": trace["transitions"],
    }
    flow_trace, flow_report = folder / "cavity-flow.npz", folder / "cavity-flow.json"
    if flow_report.is_file() and flow_trace.is_file():
        import numpy as np

        report = read_json(flow_report)
        with np.load(flow_trace, allow_pickle=False) as field:
            if (
                report["input_sha256"]["physics-trace.json"] != trace_hash
                or str(field["trace_sha256"]) != trace_hash
            ):
                raise ValueError("Flow-field results differ from this production run")
            if list(field["cv_saturation"].shape) != [
                len(field["time_s"]),
                report["control_volume_count"],
            ]:
                raise ValueError("Flow-field grid counts do not match its recorded report")
            p["flow"] = {
                "cells": report["control_volume_count"],
                "samples": report["sample_count"],
                "series": np.column_stack(
                    (field["time_s"], field["branch_volume_m3"] * 1.0e6)
                ).tolist(),
            }
            variant = report.get("comparisons", {}).get("reduced_right_gate")
            if variant:
                p["flow"]["gateComparison"] = {
                    "time": report["half_cavity_volume_time_s"],
                    "areaRatio": variant["inputs"]["right_gate_scale"],
                    "volumes": [
                        v * 1e6 for v in variant["left_right_volume_at_baseline_half_fill_m3"]
                    ],
                }
    video, frames = folder / "die-casting-cycle.mp4", folder / "film-frames.json"
    if video.is_file() and frames.is_file():
        film = read_json(frames)
        if film.get("physics_trace_sha256",trace_hash) != trace_hash:
            raise ValueError("Film and sensor series belong to different physics runs")
        data = video.read_bytes()
        if data[4:8] != b"ftyp" or not film["frames"] or b"moov" not in data:
            raise ValueError("Production video is incomplete")
        times = [r[0] for r in series]
        frames = film["frames"]
        if abs(frames[-1]["t"] - times[-1]) > 1.0e-5:
            raise ValueError(
                "Film used a different production run. Re-render it before building the viewer."
            )
        matched = []
        for i, frame in enumerate(frames):
            j = bisect_left(times, frame["t"])
            if j == len(series) and abs(times[-1] - frame["t"]) <= 1e-6:
                j -= 1
            if (
                frame["frame"] != i
                or j >= len(series)
                or frame["t"] < 0
                or (i and frame["t"] < frames[i - 1]["t"])
            ):
                raise ValueError(f"Invalid film timeline at frame {i}")
            if series[j][1] != frame["phase"]:
                # Film timestamps are rounded to six decimals after finding
                # the original step; only an adjacent rounding tie is valid.
                if (
                    j + 1 < len(series)
                    and abs(times[j] - frame["t"]) <= 1.0e-6
                    and series[j + 1][1] == frame["phase"]
                ):
                    j += 1
                elif (
                    j > 0
                    and abs(times[j - 1] - frame["t"]) <= 1.0e-6
                    and series[j - 1][1] == frame["phase"]
                ):
                    j -= 1
                else:
                    raise ValueError(f"Film phase differs from physics at frame {i}")
            matched.append(j)
        p["video"] = "data:video/mp4;base64," + base64.b64encode(data).decode("ascii")
        p["film"] = {"fps": film["fps"], "rows": matched}
    return p


def build(evidence_root, output):
    cases = {}
    for case in CASES:
        folder = evidence_root / case
        files = {
            name: read_json(folder / f"{name}.json")
            for name in ("review", "evidence", "aas", "telemetry")
        }
        if files["review"]["scenario"] != case or files["evidence"]["scenario"] != case:
            raise ValueError(f"Case metadata does not match {folder}")
        if not isinstance(files["telemetry"], list) or not files["telemetry"]:
            raise ValueError(f"Missing captured frames for {case}")
        if not all("circuits" in f and "time_s" in f for f in files["telemetry"]):
            raise ValueError(f"Unsupported telemetry frame schema in {folder}")
        if not files["review"].get("trace"):
            raise ValueError(f"Missing actual agent trace for {case}")
        cases[case] = files
    cameras = {}
    for camera in CAMERAS:
        data = (evidence_root / "renders" / (camera + ".png")).read_bytes()
        if not data.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError(f"Invalid PNG for {camera}")
        cameras[camera] = "data:image/png;base64," + base64.b64encode(data).decode("ascii")
    metadata = evidence_root / "renders" / "provenance.json"
    render_meta = read_json(metadata) if metadata.is_file() else {}
    model_path = (
        Path(__file__).resolve().parents[1] / "assets/aas/verified_recovery/model_summary.json"
    )
    data = json.dumps(
        {
            "cases": cases,
            "cameras": cameras,
            "renderMeta": render_meta,
            "production": read_production(evidence_root),
            "modelStudy": read_json(model_path) if model_path.is_file() else None,
        },
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
    ).replace("<", "\\u003c")
    html = (TEMPLATES / "monitor.html").read_text(encoding="utf-8")
    for token, value in {
        "__STYLE__": (TEMPLATES / "monitor.css").read_text(encoding="utf-8"),
        "__APP__": (TEMPLATES / "monitor.js").read_text(encoding="utf-8")
        + "\n"
        + (TEMPLATES / "production.js").read_text(encoding="utf-8"),
        "__DATA__": data,
    }.items():
        html = html.replace(token, value, 1)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(html, encoding="utf-8")
    return output


def main():
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, default=root / "evidence")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    print(build(args.evidence, args.out or args.evidence / "viewer.html"))


if __name__ == "__main__":
    main()
