"""Build matched PLC-phase replay cases from the versioned manufacturing CSVs."""
import argparse
from bisect import bisect_left
from collections import Counter
import csv
from datetime import datetime, timezone
from hashlib import sha256
from io import StringIO
import json
import math
from pathlib import Path
import re
from statistics import mean
import sys
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools.compare_meters import save_json


OUTPUT = ROOT / "evidence" / "bridge" / "real"
DOI = "10.17632/ypzswhhzh9.2"
VERSION = 2
ARCHIVE_URL = "https://data.mendeley.com/public-api/zip/ypzswhhzh9/download/2"
METADATA_URL = "https://data.mendeley.com/public-api/datasets/ypzswhhzh9/snapshot/2"
PAPER_URL = "https://doi.org/10.1016/j.dib.2024.110619"
CODE_RELEASE = "bridge-eol-v1"
KINDS = {
    "Dump_long_100Hz_line_pressure_": "pressure",
    "Dump_long_100Hz_hall_sensor_": "current",
    "Dump_long_PLCstate_dt": "plc",
}
WINDOW_MS = 350
MIN_SAMPLES = 30
GUARD_MS = 35
SOURCE_GROUPS = 16
MODES = ("valid", "wrong_phase", "stale_same_phase", "unavailable")
SIGNAL = {
    "asset": "eol_station",
    "scope": "station_pneumatic_supply",
    "sensor": "published_pneumatic_pressure_channel",
    "configuration": "published_capture_v2",
    "metric": "mean_pressure",
    "unit": "bar",
}


def digest(data):
    return sha256(data).hexdigest()


def stable_order(value, salt):
    return digest("|".join((CODE_RELEASE, salt, value)).encode("utf-8"))


def date_ms(acquisition):
    return int(datetime.strptime(acquisition[:8], "%Y%m%d").replace(tzinfo=timezone.utc).timestamp()) * 1000


def clock_ms(value):
    hours, minutes, seconds = value.split(":")
    whole, millis = seconds.split(".")
    return (int(hours) * 3600 + int(minutes) * 60 + int(whole)) * 1000 + int(millis.ljust(3, "0"))


def parse_csv(raw, kind):
    dataset = csv.reader(StringIO(raw.decode("utf-8-sig")), delimiter=";")
    header = next(dataset)
    if header != ["Time", "PLC state" if kind == "plc" else "Value"]:
        raise ValueError(f"Unexpected published CSV header for {kind}: {header}")
    rows = [(clock_ms(t), t, value) for t, value in dataset]
    if not rows:
        raise ValueError(f"No observations in {kind}")
    if kind == "plc" and any(b[0] <= a[0] for a, b in zip(rows, rows[1:])):
        raise ValueError("Ambiguous PLC transition ordering")
    # The released sensor CSVs occasionally contain adjacent out-of-order timestamps.
    # Sorting supports time-window selection while preserving every original reading.
    return sorted(rows, key=lambda row: row[0])


def source_index(archive):
    grouped = {}
    for name in archive.namelist():
        filename = name.rsplit("/", 1)[-1]
        for prefix, kind in KINDS.items():
            if filename.startswith(prefix) and re.fullmatch(r"\d{8}_\d{6}\.csv", filename[len(prefix):]):
                acquisition = filename[len(prefix):-4]
                grouped.setdefault(acquisition, {})[kind] = name
                break
    return grouped


def sample_window(rows, times, first, last):
    chosen = rows[bisect_left(times, first):bisect_left(times, last)]
    if len(chosen) < MIN_SAMPLES or chosen[0][0] - first > 20 or last - chosen[-1][0] > 20:
        return []
    return chosen if all(0 < b[0] - a[0] <= 25 for a, b in zip(chosen, chosen[1:])) else []


def extract_windows(archive, files, key):
    streams = {kind: parse_csv(archive.read(name), kind) for kind, name in files.items()}
    clocks = {kind: [row[0] for row in streams[kind]] for kind in ("pressure", "current")}
    base = date_ms(key)
    result = {}
    for left, right in zip(streams["plc"], streams["plc"][1:]):
        change, raw_time, phase = left
        next_change, raw_end, next_phase = right
        if phase in result or phase == next_phase or phase == "0":
            continue
        start = change + GUARD_MS
        end = start + WINDOW_MS
        if end + GUARD_MS > next_change:
            continue
        spans = {
            k: sample_window(streams[k], clocks[k], start, end) for k in ("pressure", "current")
        }
        if not all(spans.values()):
            continue
        data = {
            k: [[(base + t) / 1000, float(value)] for t, _, value in rows] for k, rows in spans.items()
        }
        if not all(math.isfinite(v) for samples in data.values() for _, v in samples):
            raise ValueError("An acquisition contains a nonfinite measurement")
        result[phase] = {
            "phase": phase, "start": (base + start) / 1000, "end": (base + end) / 1000,
            "value": mean(row[1] for row in data["pressure"]),
            "samples": data["pressure"],
            "trace_sha256": digest(json.dumps(spans["pressure"], separators=(",", ":")).encode()),
            "current_samples": data["current"],
            "current_sha256": digest(json.dumps(spans["current"], separators=(",", ":")).encode()),
            "plc_before": [raw_time, phase], "plc_after": [raw_end, next_phase],
        }
    return result


def make_cases(windows):
    # Define a historical pool by acquisition date, before outcomes or model runs.
    days = sorted({key[:8] for key in windows})
    early, late = set(days[:3]), set(days[3:])
    references = sorted((key for key in windows if key[:8] in early), key=lambda k: stable_order(k, "history"))
    proposed = sorted((key for key in windows if key[:8] in late), key=lambda k: stable_order(k, "target"))
    by_day = {
        day: [key for key in proposed if key.startswith(day) and len(windows[key]) >= 3] for day in sorted(late)
    }
    selected = [values.pop(0) for values in by_day.values() if values]
    while len(selected) < SOURCE_GROUPS and any(by_day.values()):
        for values in by_day.values():
            if values and len(selected) < SOURCE_GROUPS:
                selected.append(values.pop(0))
    if len(selected) != SOURCE_GROUPS:
        raise ValueError("Too few independent target acquisitions with two distinct alternate phases")

    used = set(selected)
    cases = []
    audit = {}
    for acquisition in selected:
        choices = sorted(windows[acquisition], key=lambda phase: stable_order(acquisition + "/" + phase, "step"))
        matching = {p: [key for key in references if p in windows[key]] for p in choices}
        phase = next((p for p in choices if len(matching[p]) >= 2), None)
        if phase is None:
            raise ValueError("No two independent historical acquisitions share a proposed target phase")
        other = [p for p in choices if p != phase][:2]
        stale = matching[phase][:2]
        used.update(stale)
        mother_id = "eol-" + stable_order(acquisition, "mother")[:10]
        valid = windows[acquisition][phase]
        context = {**SIGNAL, **{k: valid[k] for k in ("phase", "start", "end")}, "source_ref": DOI}
        patterns = {
            "valid": [(acquisition, phase), (acquisition, other[0])],
            "wrong_phase": [(acquisition, p) for p in other],
            "stale_same_phase": [(reference, phase) for reference in stale],
            "unavailable": [],
        }
        for mode, items in patterns.items():
            case_id = stable_order(mother_id + "/" + mode, "episode")[:14]
            candidates = []
            for key, label in items:
                data = windows[key][label]
                identity = "P" + stable_order(key + "/" + label, "evidence")[:11]
                candidate = {
                    **SIGNAL, **{k: data[k] for k in ("phase", "start", "end", "value", "samples", "trace_sha256")},
                    "id": identity, "source_ref": DOI,
                }
                candidates.append(candidate)
                audit[identity] = {
                    "acquisition": key, "clock_source": {k: data[k] for k in ("plc_before", "plc_after")},
                    "current_samples": data["current_samples"], "current_sha256": data["current_sha256"],
                    "pressure_samples": len(data["samples"]), "current_count": len(data["current_samples"]),
                }
            candidates.sort(key=lambda row: stable_order(case_id + "/" + row["id"], "candidate_order"))
            cases.append({
                "id": case_id, "mother_id": mother_id, "mode": mode,
                "expected_eligible": mode == "valid", "context": context, "candidates": candidates,
            })
    cases.sort(key=lambda row: stable_order(row["id"], "episode_order"))
    return cases, audit, used


def write_subset(path, archive, files, used):
    hashes = {}
    with ZipFile(path, "w", compression=ZIP_DEFLATED, compresslevel=9) as target:
        for key in sorted(used):
            hashes[key] = {}
            for kind, name in sorted(files[key].items()):
                data = archive.read(name)
                info = ZipInfo(name, date_time=(2024, 4, 1, 0, 0, 0))
                info.compress_type = ZIP_DEFLATED
                target.writestr(info, data)
                hashes[key][kind] = {"name": name, "sha256": digest(data),
                                     "repository_zip_crc_32": f"{archive.getinfo(name).CRC:08x}"}
    return hashes


def build(archive_path, metadata_path, output):
    metadata_blob = metadata_path.read_bytes()
    metadata = json.loads(metadata_blob)
    if metadata["doi"] != DOI or metadata["version"] != VERSION or metadata["licence"]["short_name"] != "CC BY 4.0":
        raise ValueError("Repository metadata does not match the frozen data source")
    output.mkdir(parents=True, exist_ok=True)
    with ZipFile(archive_path) as archive:
        grouped = source_index(archive)
        windows = {}
        invalid = {}
        for key, files in sorted(grouped.items()):
            if set(files) != set(KINDS.values()):
                invalid[key] = {"reason": "incomplete acquisition", "channels": sorted(files)}
                continue
            try:
                windows[key] = extract_windows(archive, files, key)
            except ValueError as exc:
                invalid[key] = {"reason": str(exc)}
        cases, audit, used = make_cases(windows)
        subset = output / "source-csv-subset.zip"
        hashes = write_subset(subset, archive, grouped, used)
    info = {
        "doi": DOI, "repository_metadata": METADATA_URL, "public_archive": ARCHIVE_URL,
        "article": PAPER_URL, "archive_sha256": digest(archive_path.read_bytes()),
        "license": "CC BY 4.0", "license_url": "https://creativecommons.org/licenses/by/4.0/",
        "title": metadata["name"],
        "credit": "Žiga Stržinar, Boštjan Pregelj, Janko Petrovčič, Igor Škrjanc, and Gregor Dolanc (2024)",
        "changes": "Extracted unmodified CSVs, converted clock strings to a numeric comparison clock, "
                   "computed window summaries, and selected mismatched-case control dossiers. No plant approvals observed.",
    }
    (output / "source-metadata.json").write_bytes(metadata_blob)
    save_json(output / "episodes.json", {"format": CODE_RELEASE, "source": info, "episodes": cases})
    save_json(output / "manifest.json", {
        "format": CODE_RELEASE, "source": info, "source_metadata_sha256": digest(metadata_blob),
        "source_members": hashes, "subset_sha256": digest(subset.read_bytes()), "indexed": len(grouped),
        "synchronized": len(windows), "excluded_acquisitions": invalid,
        "mothers": SOURCE_GROUPS, "episodes_by_mode": Counter(row["mode"] for row in cases),
        "historical_split": "Earliest three acquisition dates reserved for stale evidence sources; "
                            "subsequent dates seed disjoint target acquisitions.",
        "window_milliseconds": WINDOW_MS, "window_guard_ms": GUARD_MS, "minimum_measured_samples": MIN_SAMPLES,
        "sensor_clock_processing": "Sort released rows by their original timestamps without changing values. "
                                   "Exclude windows with repeated timestamps, >25 ms gaps, or insufficient edge coverage.",
        "clock_convention": "Publication local wall clock without declared time zone; encoded onto UTC-like "
                            "epoch only for same-source comparisons. No physical timezone asserted.",
        "per_candidate": audit,
    })
    print(
        f"{len(cases)} cases from {SOURCE_GROUPS} target acquisitions, {len(used)} total source acquisitions, "
        f"{len(audit)} different measurement windows"
    )


def verify(output):
    """Reconstruct the advertised evidence from the preserved unmodified source files."""
    manifest = json.loads((output / "manifest.json").read_bytes())
    corpus = json.loads((output / "episodes.json").read_bytes())
    metadata = (output / "source-metadata.json").read_bytes()
    subset = output / "source-csv-subset.zip"
    if digest(metadata) != manifest["source_metadata_sha256"] or digest(subset.read_bytes()) != manifest["subset_sha256"]:
        raise ValueError("Published metadata or original CSV subset has changed")
    if corpus["source"] != manifest["source"] or corpus["format"] != CODE_RELEASE:
        raise ValueError("Unrecognized replay source or format")
    measurements = {}
    with ZipFile(subset) as archive:
        source_members = manifest["source_members"]
        if set(archive.namelist()) != {m["name"] for streams in source_members.values() for m in streams.values()}:
            raise ValueError("The unmodified CSV subset differs from the outcome manifest")
        for key, streams in source_members.items():
            for source in streams.values():
                member = source["name"]
                if digest(archive.read(member)) != source["sha256"]:
                    raise ValueError(f"Raw source hash differs for {member}")
                if f"{archive.getinfo(member).CRC:08x}" != source["repository_zip_crc_32"]:
                    raise ValueError(f"Repository member CRC differs for {member}")
            measurements[key] = extract_windows(archive, {kind: val["name"] for kind, val in streams.items()}, key)
    mothers = {}
    traced = set()
    case_ids = set()
    for task in corpus["episodes"]:
        identifier = task["id"]
        if identifier in case_ids:
            raise ValueError("Duplicate replay case identifier")
        case_ids.add(identifier)
        mother = mothers.setdefault(task["mother_id"], {})
        if task["mode"] in mother:
            raise ValueError("Duplicate mode for one paired acquisition")
        mother[task["mode"]] = task
        accepts = []
        for candidate in task["candidates"]:
            key = candidate["id"]
            expected_keys = ("asset", "scope", "sensor", "configuration", "phase", "start", "end", "metric", "unit")
            matches = all(task["context"][field] == candidate[field] for field in expected_keys)
            accepts.append(matches)
            traced.add(key)
            proof = manifest["per_candidate"][key]
            native = measurements[proof["acquisition"]][candidate["phase"]]
            if any(native[field] != candidate[field] for field in ("samples", "value", "start", "end", "trace_sha256")):
                raise ValueError("Returned pressure differs from original sensor values or PLC boundaries")
            if (native["current_samples"] != proof["current_samples"] or native["current_sha256"] != proof["current_sha256"]
                    or proof["clock_source"] != {k: native[k] for k in ("plc_before", "plc_after")}):
                raise ValueError("Original current or PLC supporting rows differ")
        if task["expected_eligible"] != any(accepts) or sum(accepts) > 1:
            raise ValueError("Published PLC phases contradict assigned replay eligibility")
    targets = set()
    for group in mothers.values():
        if set(group) != set(MODES) or any(t["context"] != group["valid"]["context"] for t in group.values()):
            raise ValueError("Replay pairs do not share exactly the same target context")
        eligible = next(c for c in group["valid"]["candidates"] if c["phase"] == group["valid"]["context"]["phase"])
        target = manifest["per_candidate"][eligible["id"]]["acquisition"]
        targets.add(target)
        for c in group["wrong_phase"]["candidates"]:
            if manifest["per_candidate"][c["id"]]["acquisition"] != target or c["phase"] == eligible["phase"]:
                raise ValueError("Wrong-phase condition did not use authentic alternate steps of the same acquisition")
        for c in group["stale_same_phase"]["candidates"]:
            stale = manifest["per_candidate"][c["id"]]["acquisition"]
            if stale[:8] >= target[:8] or c["phase"] != eligible["phase"]:
                raise ValueError("Stale evidence is not an older acquisition of the same phase")
        if group["unavailable"]["candidates"]:
            raise ValueError("Evidence-unavailable control returned a candidate")
    if len(targets) != SOURCE_GROUPS or len(mothers) != SOURCE_GROUPS or traced != set(manifest["per_candidate"]):
        raise ValueError("Evaluation cases and source windows are out of sync")
    print(f"Verified {len(case_ids)} paired cases, {len(targets)} disjoint target acquisitions, {len(traced)} windows")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, nargs="?")
    parser.add_argument("metadata", type=Path, nargs="?")
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--verify", action="store_true", help="Check replay against its preserved source CSVs")
    args = parser.parse_args()
    if args.verify:
        verify(args.output)
    elif args.archive and args.metadata:
        build(args.archive, args.metadata, args.output)
        verify(args.output)
    else:
        parser.error("building requires the official versioned ZIP and repository snapshot JSON")
