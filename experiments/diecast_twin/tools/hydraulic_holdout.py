"""Freeze new compound hydraulic operating settings after excluding the full first pilot."""
import argparse
from copy import deepcopy
import json
from itertools import combinations
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.hydraulic_pilot import (NOMINAL, PANELS, PARTS, blocks, conventional, fault_set,
                                  fingerprint, group_ids, join_sources, measurements)

SEED = "hydraulic-external-combination-holdout-v1"


def rank(tag, profile):
    return fingerprint((SEED + "/" + tag + "/" + str(profile)).encode())


def make_holdout(pilot_file, ibm_file, archive_file):
    parent_bytes = pilot_file.read_bytes()
    pilot = json.loads(parent_bytes)
    ibm, archive = ibm_file.read_bytes(), archive_file.read_bytes()
    sources = pilot["protocol"]["sources"]
    if fingerprint(ibm) != sources["ibm"]["sha256"] or fingerprint(archive) != sources["uci"]["sha256"]:
        raise ValueError("Sources differ from the frozen pilot")
    profiles, values, errors = join_sources(ibm, archive)
    groups = group_ids(profiles)
    old = pilot["private"]
    first = {tuple(r["uci_profile"]) for r in old["queries"].values()}
    reference = {tuple(r["uci_profile"]) for r in old["references"].values()}
    excluded = first | reference | {NOMINAL}
    strata = list(combinations(PARTS, 2)) + list(combinations(PARTS, 3))
    selected = []
    for condition in strata:
        eligible = [profile for profile, indices in groups.items()
                    if profile not in excluded and len(indices) >= 3 and fault_set(profile) == condition]
        if not eligible:
            raise ValueError(f"No fresh stable group for {condition}")
        profile = min(eligible, key=lambda p: rank("group", p))
        stable = max(blocks(groups[profile]), key=lambda b: (len(b), -b[0]))
        selected.append((profile, stable))
    selected.sort(key=lambda item: rank("masked-order", item[0]))
    public = deepcopy(pilot["public"])
    public["candidates"] = []
    private = {"gold_by_id": {}, "queries": {}, "references": old["references"],
               "normal_calibration_cycles": old["normal_calibration_cycles"]}
    for i, (profile, stable) in enumerate(selected, 1):
        name = f"H{i:02d}"
        row = stable[len(stable)//2]
        public["candidates"].append({"id": name, "measurements": measurements(values, [row])})
        private["queries"][name] = {"uci_profile": list(profile), "cycle": row + 1,
                                    "stable_block": [stable[0]+1,stable[-1]+1]}
        private["gold_by_id"][name] = list(fault_set(profile))
    sets = {tuple(r["uci_profile"]) for r in private["queries"].values()}
    if len(sets) != len(strata) or sets & excluded:
        raise ValueError("New held-out profiles are not independent of pilot/calibration profiles")
    protocol = deepcopy(pilot["protocol"])
    protocol.update(version=SEED, parent_input_sha256=fingerprint(parent_bytes),
                    split="Exclude every full profile used for the first queries, six reference profiles and nominal calibration. "
                          "Within each of six pair and four triple condition sets, hash-select one different stable full profile. "
                          "Blind order by independent fixed hash; take center cycle of longest stable run, earliest run on ties.",
                    scope="Fresh condition profiles on the same hydraulic test rig; no independent-rig evaluation.",
                    selected_group_count=len(sets), first_pilot_group_overlap=len(sets & first),
                    reference_profile_overlap=len(sets & reference),
                    join={"cycles":len(profiles), "streams":len(errors), "max_abs_errors":errors},
                    frozen_public_hash=fingerprint(json.dumps(public,sort_keys=True).encode()))
    baselines = {}
    for k,panels in (("three_panel_additive",["pressure","flow","temperature"]),("all_panel_additive",list(PANELS))):
        predictions=conventional(public,panels)
        baselines[k]={"panels":panels,"predicted_components":predictions,
                      "exact":sum(set(v)==set(private["gold_by_id"][i]) for i,v in predictions.items())}
    return {"protocol":protocol,"public":public,"private":private,"baselines":baselines}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--pilot",type=Path,default=ROOT/"evidence/hydraulic-pilot/input.json")
    p.add_argument("--ibm",type=Path,required=True)
    p.add_argument("--uci",type=Path,required=True)
    p.add_argument("--out",type=Path,default=ROOT/"evidence/hydraulic-followup/input.json")
    args=p.parse_args()
    obj=make_holdout(args.pilot,args.ibm,args.uci)
    args.out.parent.mkdir(parents=True,exist_ok=True)
    args.out.write_text(json.dumps(obj,ensure_ascii=False,indent=2,allow_nan=False)+"\n",encoding="utf-8")
    print("Frozen",len(obj["public"]["candidates"]),"fresh setting groups; overlap",
          obj["protocol"]["first_pilot_group_overlap"],obj["protocol"]["reference_profile_overlap"])


if __name__=="__main__":
    main()
