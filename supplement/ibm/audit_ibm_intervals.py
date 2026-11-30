"""Audit full-history sensor intervals in the numbered demos shipped by IBM."""
from __future__ import annotations
import argparse
import csv
from datetime import datetime
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import zipfile

PIN = "075bd1aed039cdc54ae99091cc0b551e42b294a8"
ROOT = "src/couchdb/scenarios_data"
HERE = Path(__file__).resolve().parent


def read_evidence(checkout):
    with zipfile.ZipFile(HERE / "ibm_demo_inputs.zip") as archive:
        rows = json.loads(archive.read("upstream_index.json"))
        files = {path: archive.read(path) for path in rows["included_sha256"]}
    for path, content in files.items():
        if hashlib.sha256(content).hexdigest() != rows["included_sha256"][path]:
            raise ValueError(f"Archived file failed digest check: {path}")
    if checkout:
        def git(*args):
            return subprocess.check_output(["git", "-C", str(checkout), *args])
        if git("rev-parse", f"{PIN}^{{commit}}").decode().strip() != rows["commit"]:
            raise ValueError("The audit requires the pinned IBM release.")
        tracked = git("ls-tree", "-r", "--name-only", PIN, ROOT).decode().splitlines()
        if sorted(tracked) != rows["tracked_scenario_tree"]:
            raise ValueError("The tracked fixture inventory differs.")
        for path, content in files.items():
            if git("show", f"{PIN}:{path}") != content:
                raise ValueError(f"Archived file differs from Git blob: {path}")
    return rows, files


def clean(value):
    return "".join(ch for ch in value.lower() if ch.isalnum())


def exactly_one(values):
    selected = list(values)
    if len(selected) != 1:
        raise ValueError(f"Expected one match, found {len(selected)}")
    return selected[0]


def check_interval(files, folder, reference, trial):
    manifest = json.loads(files[f"{folder}/manifest.json"])
    orders = csv.DictReader(io.StringIO(files[f"{ROOT}/{manifest['workorder']}"].decode("utf-8-sig")))
    order = exactly_one(row for row in orders if row["siteid"] == "MAIN" and row["status"] == "WAPPR" and "anomaly" in row["description"].lower())
    registry = json.loads(files[f"{ROOT}/{manifest['asset']}"])
    asset = exactly_one(row["assetnum"] for row in registry if row["siteid"] == order["siteid"] and clean(row["assetnum"]) == clean(order["assetnum"]))
    observations = []
    for source in manifest["iot"]:
        for index, row in enumerate(json.loads(files[f"{ROOT}/{source}"])):
            if row.get("asset_id") == asset:
                observations.append((source, index, row))
    columns = {key for _, _, row in observations for key in row} - {"asset_id", "timestamp"}
    channel = exactly_one(key for key in columns if clean(key) in clean(order["description"]))
    measured = [(datetime.fromisoformat(row["timestamp"]), path, idx) for path, idx, row in observations if row.get(channel) is not None]
    start, earliest_file, earliest_row = min(measured)
    end, latest_file, latest_row = max(measured)
    low, high = (datetime.fromisoformat(reference[key]) for key in ("start", "end"))
    at_reference_end = [{"source": path, "zero_based_row": idx, "fields": sorted(row)} for path, idx, row in observations if datetime.fromisoformat(row["timestamp"]) == high]
    computed = {"work_order": order["wonum"], "asset": asset, "sensor": channel, "observations": len(measured), "start": start.isoformat(), "end": end.isoformat()}
    answer = json.loads(trial["answer"])
    if any(answer.get(key) != value for key, value in computed.items()):
        raise ValueError("Stored procedural answer differs from recomputed fields")
    changed = [key for key, val in reference.items() if val != answer[key]]
    native = trial["score"]
    rejected = [r["key"] for r in native["details"]["details"] if not r["accepted"]]
    if rejected != ["answer." + k for k in changed]:
        raise ValueError("Mismatch between the native scorer log and field differences")
    return {
        "computed": computed, "reference_start": reference["start"], "reference_end": reference["end"],
        "asset_rows": len(observations), "distinct_channel_timestamps": len({v[0] for v in measured}),
        "observations_before_reference_start": sum(t < low for t, _, _ in measured),
        "observations_after_reference_end": sum(t > high for t, _, _ in measured),
        "source_rows_at_reference_end": at_reference_end, "last_stored_asset_row_time": observations[-1][2]["timestamp"],
        "first_channel_record": [earliest_file, earliest_row], "last_channel_record": [latest_file, latest_row],
        "differs_from_full_observed_interval": (low, high) != (start, end),
        "native_recorded_scorer": native["scorer"], "native_recorded_pass": native["passed"],
        "native_recorded_score": native["score"], "accepted_fields": native["details"]["accepted_value_matches"],
        "fields": len(reference), "rejected_fields": rejected,
    }


def audit(checkout):
    index, files = read_evidence(checkout)
    scored = json.loads((HERE / "recorded_native_score.json").read_text(encoding="utf8"))
    prefix = re.compile(re.escape(ROOT) + r"/(scenario_[0-9]+)/question\.txt$")
    folders = sorted(match.group(1) for path in index["tracked_scenario_tree"] if (match := prefix.fullmatch(path)))
    inventory = []
    intervals = []
    for name in folders:
        folder = f"{ROOT}/{name}"
        ground = f"{folder}/groundtruth.txt"
        if ground not in files:
            raise ValueError(f"No reference for numbered demo {name}")
        reference = json.loads(files[ground])
        if isinstance(reference, int):
            inventory.append({"scenario": name, "reference_type": "scalar count", "reference": reference})
        elif isinstance(reference, dict) and {"asset", "sensor", "start", "end"} <= reference.keys():
            # All eligible items at this pinned revision have the same full-history work-order template.
            if name != "scenario_3" or scored["scenario_id"] != "3":
                raise ValueError(f"Review the task semantics before adding a new interval template: {name}")
            inventory.append({"scenario": name, "reference_type": "full-history interval"})
            intervals.append({"scenario": name, **check_interval(files, folder, reference, scored)})
        else:
            raise ValueError(f"Unclassified reference: {name}")
    return {"commit": PIN, "collection": ROOT, "numbered_demos_screened": len(inventory), "inventory": inventory,
            "unscored_default_has_reference": f"{ROOT}/default/groundtruth.txt" in index["tracked_scenario_tree"],
            "eligible_full_history_intervals": len(intervals), "discrepancies": sum(r["differs_from_full_observed_interval"] for r in intervals),
            "intervals": intervals}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkout", type=Path, help="Also compare every file against the immutable Git objects in an IBM checkout.")
    args = parser.parse_args()
    print(json.dumps(audit(args.checkout), indent=2))
