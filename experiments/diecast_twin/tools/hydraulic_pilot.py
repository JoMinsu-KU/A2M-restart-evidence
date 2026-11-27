"""Build blinded multi-component condition-identification trials from the IBM/UCI hydraulic rig."""
import argparse
from collections import defaultdict
from hashlib import sha256
from io import BytesIO
from itertools import combinations, groupby, product
import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np


ROOT = Path(__file__).resolve().parents[1]
PARTS = ("cooler", "valve", "pump", "accumulator")
NOMINAL = (100, 100, 0, 130)
PANELS = {
    "pressure": ["PS1", "PS2", "PS3", "PS4", "PS5", "PS6"],
    "flow": ["FS1", "FS2"],
    "temperature": ["TS1", "TS2", "TS3", "TS4"],
    "drive": ["P1", "VS1"],
}
UNITS = {"PS": "bar", "FS": "L/min", "TS": "degC", "P1": "W", "VS": "mm/s"}
SEED = "hydraulic-component-holdout-v1"
IBM_URL = ("https://raw.githubusercontent.com/IBM/AssetOpsBench/"
           "0d044061ab3ffd4b213ddf6a0868c360d7e9667c/"
           "src/couchdb/scenarios_data/shared/iot/hydraulic_pump_1.json")
UCI_URL = "https://archive.ics.uci.edu/static/public/447/condition+monitoring+of+hydraulic+systems.zip"


def fingerprint(data):
    return sha256(data).hexdigest()


def ordering(tag, key):
    return fingerprint((SEED + "/" + tag + "/" + str(key)).encode())


def fault_set(profile):
    return tuple(name for name, state, nominal in zip(PARTS, profile, NOMINAL) if state != nominal)


def group_ids(profiles):
    groups = defaultdict(list)
    for index, row in enumerate(profiles):
        if row[4] == 0:
            groups[tuple(int(v) for v in row[:4])].append(index)
    return groups


def blocks(indices):
    return [[index for _, index in rows]
            for _, rows in groupby(enumerate(indices), key=lambda pair: pair[1] - pair[0])]


def join_sources(ibm_bytes, uci_bytes):
    rows = json.loads(ibm_bytes)
    with ZipFile(BytesIO(uci_bytes)) as archive:
        files = {Path(n).name: n for n in archive.namelist()}
        profiles = np.loadtxt(archive.open(files["profile.txt"]), dtype=int, ndmin=2)
        if profiles.shape != (len(rows), 5) or len(rows) != 2205:
            raise ValueError("Unexpected rig profile size")
        if [r["cycle"] for r in rows] != list(range(1, len(rows)+1)) or any(r["asset_id"] != "hyd_1" for r in rows):
            raise ValueError("IBM cycle keys are not the expected 1..2205 series")
        names = [key for key in rows[0] if key not in ("asset_id", "cycle", "timestamp")]
        if len(names) != 17:
            raise ValueError("Expected exactly 17 matched streams")
        errors, values = {}, {}
        for name in names:
            sensor = name.partition("_")[0]
            original = "EPS1" if sensor == "P1" else sensor
            reported = np.array([r[name] for r in rows], dtype=float)
            with archive.open(files[original+".txt"]) as raw:
                means = np.array([np.fromstring(line, sep=" ").mean() for line in raw])
            if means.shape != reported.shape or not np.isfinite(means).all():
                raise ValueError(f"{original}: missing or mismatched UCI cycles")
            error = np.abs(means - reported)
            # A failed join throws before any labels are admitted.
            if not np.isfinite(error).all() or error.max() > 1e-7:
                raise ValueError(f"{original}: IBM cycle mean differs from UCI (max {error.max()})")
            errors[sensor] = float(error.max())
            values[sensor] = reported
    return profiles, values, errors


def select(profiles):
    groups = group_ids(profiles)
    reference_ids, held_out = [], []
    qualifying = {p: ids for p, ids in groups.items() if len(ids) >= 3}
    normal_blocks = [b for b in blocks(groups[NOMINAL]) if len(b) >= 3]
    if not normal_blocks:
        raise ValueError("No stable nominal calibration block")
    # Healthy has only one possible four-component setting. Permit a nominal test
    # only in a distinct stable run separated by at least 3 intervening cycles.
    calibration = max(normal_blocks, key=lambda b: (len(b), -b[0]))
    others = [b for b in normal_blocks if b != calibration and
              (b[-1] < calibration[0]-3 or b[0] > calibration[-1]+3)]
    if others:
        normal_test = max(others, key=lambda b: (len(b), -b[0]))
        held_out.append((NOMINAL, normal_test))
    strata = [(part,) for part in PARTS] + list(combinations(PARTS, 2))
    for mask in strata:
        candidates = [p for p in qualifying if fault_set(p) == mask]
        if not candidates:
            continue
        # In a single-component stratum retain at least one independent reference.
        if len(mask) == 1 and len(candidates) == 1:
            continue
        profile = min(candidates, key=lambda p: ordering("holdout", p))
        held_out.append((profile, groups[profile]))
    testing = {p for p, _ in held_out}
    for part in PARTS:
        pure = [p for p in qualifying if fault_set(p) == (part,) and p not in testing]
        reference_ids.extend(sorted(pure, key=lambda p: ordering("reference", p))[:2])
    return calibration, [(p, groups[p]) for p in reference_ids], held_out


def measurements(values, indices):
    return {panel: {channel: round(float(np.median(values[channel][indices])), 6)
                    for channel in channels} for panel, channels in PANELS.items()}


def vector(panels, requested):
    return np.array([panels[p][feature] for p in requested for feature in PANELS[p]])


def conventional(public, requested):
    """Predict unseen combinations using additive independently measured single-fault shifts."""
    normal = vector(public["normal_calibration"]["measurements"], requested)
    variants = {part: [np.zeros_like(normal)] for part in PARTS}
    for ref in public["references"]:
        parts = ref["components"]
        if len(parts) == 1:
            variants[parts[0]].append(vector(ref["measurements"], requested) - normal)
    if any(len(v) < 2 for v in variants.values()):
        raise ValueError("Component lacked an independent single-condition reference")
    shifts = np.array([v for vv in variants.values() for v in vv[1:]])
    # Equalize feature scales from the calibration library only. Each panel is
    # averaged internally so that six pressure probes cannot outvote flow by count.
    scales = np.maximum(np.max(np.abs(shifts), axis=0), 1e-6)
    weights = np.array([1.0/len(PANELS[p]) for p in requested for _ in PANELS[p]])
    hypotheses = []
    for levels in product(*(range(len(variants[p])) for p in PARTS)):
        active = tuple(p for p, level in zip(PARTS, levels) if level)
        prediction = normal + sum((variants[p][v] for p,v in zip(PARTS, levels)), np.zeros_like(normal))
        hypotheses.append((active, prediction))
    predictions = {}
    for query in public["candidates"]:
        x = vector(query["measurements"], requested)
        best = min(hypotheses, key=lambda pair: (np.average(((x-pair[1])/scales)**2, weights=weights),
                                                   len(pair[0]), pair[0]))
        predictions[query["id"]] = list(best[0])
    return predictions


def generate(ibm_file, archive_file):
    ibm, uci = ibm_file.read_bytes(), archive_file.read_bytes()
    profiles, values, error = join_sources(ibm, uci)
    normal, references, test = select(profiles)
    if not references or len(test) < 6:
        raise ValueError(f"Insufficient independent stable profiles: {len(test)}")
    # Query cases use one actual measured cycle, chosen as the middle stable
    # cycle of the longest run in its profile, before any prediction is made.
    picked = [(p, max(blocks(indices), key=lambda b: (len(b), -b[0]))) for p, indices in test]
    picked.sort(key=lambda pair: ordering("blind-id", pair[0]))
    refs = sorted(references, key=lambda row: ordering("opaque-ref", row[0]))
    public = {
        "components": list(PARTS), "bundles": PANELS,
        "units": {c: UNITS["P1" if c=="P1" else c[:2]] for channels in PANELS.values() for c in channels},
        "normal_calibration": {"measurements": measurements(values, normal)},
        "references": [], "candidates": [],
    }
    private = {"gold_by_id": {}, "references": {}, "queries": {},
               "normal_calibration_cycles": [i+1 for i in normal]}
    for i,(p, indices) in enumerate(refs, 1):
        key = f"R{i:02d}"
        public["references"].append({"id": key, "components": list(fault_set(p)),
                                     "measurements": measurements(values, indices)})
        private["references"][key] = {"uci_profile": list(p), "cycles": [j+1 for j in indices]}
    for i,(p, run) in enumerate(picked, 1):
        key = f"Q{i:02d}"
        j = run[len(run)//2]
        public["candidates"].append({"id": key, "measurements": measurements(values, [j])})
        private["gold_by_id"][key] = list(fault_set(p))
        private["queries"][key] = {"uci_profile": list(p), "cycle": j+1, "stable_block": [run[0]+1,run[-1]+1]}
    protocol = {
        "version": SEED, "endpoint": "exact set of non-nominal rig components at one stable cycle",
        "stable_flag": 0, "nominal_profile_cooler_valve_pump_accumulator": list(NOMINAL),
        "split": "One preregistered hash-selected held-out full condition profile per eligible singleton and pair mask. "
                 "Each eligible singleton retains a different severity for reference. A nominal query is eligible only "
                 "from a separate contiguous stable run. Reference medians use each other single-component setting.",
        "excluded": ["timestamps", "cycle IDs", "efficiency-based channels CE, CP, SE", "published hints/answers"],
        "scope": "One experimental hydraulic test rig. IBM cycle averages with independently joined UCI equipment conditions.",
        "sources": {"ibm": {"url": IBM_URL, "sha256": fingerprint(ibm)},
                    "uci": {"url": UCI_URL, "sha256": fingerprint(uci)}},
        "join": {"cycles": len(profiles), "streams": len(error), "max_abs_errors": error},
        "frozen_public_hash": fingerprint(json.dumps(public,sort_keys=True).encode()),
    }
    baselines = {}
    for key, panels in (("three_panel_additive",["pressure","flow","temperature"]), ("all_panel_additive",list(PANELS))):
        pred = conventional(public, panels)
        baselines[key] = {"panels":panels, "predicted_components": pred, "exact":sum(set(v)==set(private["gold_by_id"][k]) for k,v in pred.items())}
    return {"protocol":protocol, "public":public, "private":private, "baselines":baselines}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ibm",type=Path,required=True)
    parser.add_argument("--uci",type=Path,required=True)
    parser.add_argument("--out",type=Path,default=ROOT/"evidence/hydraulic-pilot/input.json")
    args=parser.parse_args()
    obj=generate(args.ibm,args.uci)
    args.out.parent.mkdir(parents=True,exist_ok=True)
    args.out.write_text(json.dumps(obj,ensure_ascii=False,indent=2,allow_nan=False)+"\n", encoding="utf-8")
    print("verified",obj["protocol"]["join"]["cycles"],"cycles;",
          len(obj["public"]["candidates"]),"queries;",len(obj["public"]["references"]),"independent reference profiles")
    print({k:v["exact"] for k,v in obj["baselines"].items()})


if __name__ == "__main__":
    main()
