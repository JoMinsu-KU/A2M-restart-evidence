"""Rebuild the small offline replay from immutable IBM AssetOpsBench inputs."""

import argparse
import csv
from hashlib import sha256
from io import StringIO
import json
import math
from pathlib import Path
import tempfile
from urllib.request import urlopen


DEST = Path(__file__).resolve().parents[1] / "assets" / "aob"
GIT = "0d044061ab3ffd4b213ddf6a0868c360d7e9667c"
HF = "5e25bb7f2cd37fb68b9a9e1f99d170ca5be7ce17"
GH_ROOT = f"https://raw.githubusercontent.com/IBM/AssetOpsBench/{GIT}/"
SEEDS = GH_ROOT + "src/couchdb/scenarios_data/shared/"
HF_DATA = f"https://huggingface.co/datasets/ibm-research/AssetOpsBench/resolve/{HF}/data/"
SOURCES = {
    "mp_1": (SEEDS + "iot/metro_pump_1.json", "363d6daf873c614fcb4a798d4e86aa648d60ae2b6c735ce5d8388b0d4b3c2fdf"),
    "chiller_6": (SEEDS + "iot/chiller_6.json", "8073af23ea71fc401aee97fd40b47678a80ad0549eb4153b1eb0ab8dc9b246e2"),
    "profiles": (SEEDS + "iot/asset_profile_sample.json", "59affb7ff4e3f23592da059aa33f2da533b0d928b2e37796f9cfa8f3d4f813eb"),
    "work_orders": (SEEDS + "work_order/workorders.csv", "86ea1dd775361fa42e3a568479b7303525fcec9db21f8237d93cc1cef881c4c1"),
    "scenarios": (HF_DATA + "scenarios/all_utterance.jsonl", "1e015de054b6e4f493bbceca2d5ebd7b464c91b7271cb3804679e2d40b56770a"),
    "compressor_scenarios": (HF_DATA + "asset/compressor_utterance.jsonl", "3858e35ba9cbd08687ccbd8c7cf04766db30df8c6f9420729d43b72689f54407"),
    "license": (GH_ROOT + "LICENSE", "c71d239df91726fc519c6eb72d318ec65820627232b2f796219e87dcf35d0ab4"),
}
REPLAYS = {
    "mp_1": ("mp_1", "2020-04-10", "2020-04-27", 3600, [
        "Compressor_Pressure_bar", "Pneumatic_Panel_Pressure_bar", "Reservoir_Pressure_bar",
        "Motor_Current_A", "Oil_Temperature_C", "Low_Pressure_Switch_Status",
    ]),
    "chiller_6": ("Chiller 6", "2020-06-01", "2020-07-01", 900, [
        "Chiller 6 Condenser Water Flow", "Chiller 6 Supply Temperature", "Chiller 6 Return Temperature",
    ]),
}


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()


def measured(value):
    # IBM uses empty strings in otherwise regularly timestamped compressor rows.
    return type(value) in (float, int) and math.isfinite(value)


def build():
    raw = {}
    for name, (url, digest) in SOURCES.items():
        with urlopen(url, timeout=45) as response:
            data = response.read()
        if sha256(data).hexdigest() != digest:
            raise ValueError(f"Source digest mismatch: {name}")
        raw[name] = data

    products = {"LICENSE-Apache-2.0.txt": raw["license"]}
    assets = {}
    profiles = {row["assetnum"]: row for row in json.loads(raw["profiles"])}
    for key, (asset, start, end, period, channels) in REPLAYS.items():
        rows = sorted(json.loads(raw[key]), key=lambda row: row["timestamp"])
        if {row["asset_id"] for row in rows} != {asset} or len({r["timestamp"] for r in rows}) != len(rows):
            raise ValueError(f"Unexpected asset identity or duplicate timestamp: {key}")
        window = [row for row in rows if start <= row["timestamp"] < end]
        selected = [row for row in window if any(measured(row.get(ch)) for ch in channels)]
        out = StringIO(newline="")
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(["timestamp", *channels])
        for row in selected:
            writer.writerow([row["timestamp"], *(row[ch] if measured(row.get(ch)) else None for ch in channels)])
        products[f"{key}.csv"] = out.getvalue().encode()
        profile = profiles[asset]
        assets[key] = {
            "asset_id": asset, "siteid": profile["siteid"], "location": profile["location"],
            "assettype": profile["assettype"], "channels": channels, "period_s": period,
            "source_rows": len(rows), "source_first": rows[0]["timestamp"],
            "source_last": rows[-1]["timestamp"], "source_timestamps_in_window": len(window),
            "retained_rows": len(selected),
            "retained_start_inclusive": start, "retained_end_exclusive": end,
            "retained_observations": {ch: sum(measured(r.get(ch)) for r in selected) for ch in channels},
        }

    scenarios = {}
    for key, wanted in [("scenarios", {109, 411, 509}), ("compressor_scenarios", {1003})]:
        for line, data in enumerate(raw[key].splitlines(), start=1):
            case = json.loads(data)
            if case["id"] in wanted:
                scenarios[case["id"]] = {
                    "id": case["id"], "text": case["text"], "type": case["type"],
                    "source_id": key, "source_line": line,
                }
    # Use only the fields needed for matching, reporting status, and time gating.
    fields = ("wonum", "siteid", "assetnum", "location", "description", "worktype", "status",
              "reportdate", "targstartdate", "targcompdate", "schedstart", "schedfinish", "actfinish")
    work = [{key: row[key] or None for key in fields}
            for row in csv.DictReader(StringIO(raw["work_orders"].decode()))]
    products["catalog.json"] = json_bytes({"assets": assets, "scenarios": scenarios, "work_orders": work})
    products["manifest.json"] = json_bytes({
        "github_revision": GIT, "huggingface_revision": HF,
        "sources": {k: {"url": u, "sha256": d} for k, (u, d) in SOURCES.items()},
        "products_sha256": {name: sha256(value).hexdigest() for name, value in products.items()},
    })
    return products


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="rebuild in memory and compare local byte hashes")
    args = parser.parse_args()
    products = build()
    if args.check:
        for name, data in products.items():
            if (DEST / name).read_bytes() != data:
                raise SystemExit(f"Local replay differs: {name}")
    else:
        DEST.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=DEST) as staging:
            for name, data in products.items():
                (Path(staging) / name).write_bytes(data)
            for name in products:  # Manifest is replaced last; readers validate each local input.
                (Path(staging) / name).replace(DEST / name)
    print(f"Verified {len(SOURCES)} pinned inputs and {len(products)} replay files.")


if __name__ == "__main__":
    main()
