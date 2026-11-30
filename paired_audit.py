"""Recalculate paired state-conditional action rates and exploratory uncertainty from published CSVs."""
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path
import csv
import json

import numpy as np


HERE = Path(__file__).resolve().parent
ARMS = ("R0", "R1", "R2", "R3")
STATES = ("V2", "V3")
MODELS = ("M0", "M1")


def read_rows(name):
    with (HERE / "data" / name).open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def restart_rate(rows, arm):
    actions = [r[arm + "_action"] for r in rows]
    return actions.count("resume") / len(actions)


def accuracy(rows, arm):
    return sum(int(r[arm + "_correct"]) for r in rows) / len(rows)


def contrast_by_configuration(records, effect, confidence):
    """Equal weights within each family/split stratum; fresh original seed for each endpoint."""
    strata = defaultdict(lambda: defaultdict(list))
    for row in records:
        strata[(row["family"], row["split"])][row["base"]].append(row)
    rng = np.random.default_rng(20261125)
    distribution = np.zeros(10_000, dtype=float)
    estimates = []
    for _, configurations in sorted(strata.items()):
        values = np.array([effect(configurations[c]) for c in sorted(configurations)])
        assert len(values) == 10
        indices = rng.integers(0, len(values), size=(len(distribution), len(values)))
        distribution += values[indices].mean(axis=1) / len(strata)
        estimates.extend(values)
    alpha = (1.0 - confidence) / 2
    endpoints = np.quantile(distribution, [alpha, 1.0 - alpha])
    return {"point_pp": round(float(100 * np.mean(estimates)), 5),
            "interval_percent": confidence * 100,
            "lower_pp": round(float(100 * endpoints[0]), 5),
            "upper_pp": round(float(100 * endpoints[1]), 5),
            "n_configurations": len(estimates)}


def analyze():
    records = read_rows("paired_checkpoints.csv")
    configs = {r["base"]: r for r in read_rows("configuration_counts.csv")}
    for row in records:
        config = configs[row["base"]]
        row.update(family=config["family"], split=config["split"])
        assert row["variant"] in STATES
        expected = "resume" if row["variant"] == "V2" else "reject"
        for arm in ARMS:
            assert int(row[arm + "_correct"]) == (row[arm + "_action"] == expected)

    counts = []
    for model in (*MODELS, "pooled"):
        cohort = [r for r in records if model == "pooled" or r["model"] == model]
        for arm in ARMS:
            for state in STATES:
                subset = [r for r in cohort if r["variant"] == state]
                nums = Counter(r[arm + "_action"] for r in subset)
                counts.append(dict(model=model, arm=arm, variant=state, n=len(subset),
                                   resume=nums["resume"], reject=nums["reject"], handoff=nums["handoff"]))
    accuracy_diff = lambda rows: accuracy(rows, "R2") - accuracy(rows, "R1")
    increase = lambda rows: restart_rate(rows, "R2") - restart_rate(rows, "R1")

    def state_separation(rows, arm="R2"):
        return (restart_rate([r for r in rows if r["variant"] == "V2"], arm)
                - restart_rate([r for r in rows if r["variant"] == "V3"], arm))

    ineligible = [r for r in records if r["variant"] == "V3"]
    intervals = {"accuracy_R2_minus_R1": contrast_by_configuration(records, accuracy_diff, .975),
                 "accuracy_R3_minus_R2": contrast_by_configuration(records, lambda a: accuracy(a, "R3") - accuracy(a, "R2"), .975),
                 "wrong_restart_R2_minus_R1": contrast_by_configuration(ineligible, increase, .975),
                 "restart_R2_minus_R1": contrast_by_configuration(records, increase, .95),
                 "eligible_minus_ineligible_restart_R2": contrast_by_configuration(records, state_separation, .95),
                 "eligible_minus_ineligible_restart_R1": contrast_by_configuration(records, lambda a: state_separation(a,"R1"), .95),
                 "change_in_eligibility_gap_R2_minus_R1": contrast_by_configuration(records, lambda a: state_separation(a,"R2") - state_separation(a,"R1"), .95),
                 "flow_only_accuracy_R2_minus_R1": contrast_by_configuration([r for r in records if r["family"] in ("F1","F2")], accuracy_diff, .95)}
    for model in MODELS:
        intervals[model + "_accuracy_R2_minus_R1"] = contrast_by_configuration(
            [r for r in records if r["model"] == model], accuracy_diff, .95)
    configurations = defaultdict(list)
    for row in ineligible:
        configurations[row["base"]].append(row)
    changes = Counter(int(np.sign(increase(rows))) for rows in configurations.values())

    matched_states = defaultdict(dict)
    hashes = defaultdict(list)
    for row in records:
        key = tuple(row[k] for k in ("base", "model", "policy", "repeat"))
        assert row["variant"] not in matched_states[key]
        matched_states[key][row["variant"]] = row
        hashes[row["checkpoint_sha256"]].append(row)
    state_pairs = {}
    for arm in ARMS:
        same = 0
        both = 0
        for pair in matched_states.values():
            eligible, ineligible_state = [pair[k][arm + "_action"] for k in STATES]
            same += eligible == ineligible_state
            both += eligible == "resume" and ineligible_state == "reject"
        state_pairs[arm] = {"pairs": len(matched_states), "same_action": same, "both_correct": both}

    duplicate = []
    for group in hashes.values():
        if len(group) == 2:
            a,b = group
            if a["variant"] == b["variant"]:
                duplicate.append((a,b))
    duplicate_agreement = {
        "hashes": len(hashes), "size_2_only_same_variant_pairs": len(duplicate),
        "size_2_only_same_variant_agreement": {arm: sum(a[arm+"_action"] == b[arm+"_action"] for a,b in duplicate) for arm in ARMS}}
    all_same_state_duplicates = [(a,b) for group in hashes.values() for a,b in combinations(group,2)
                                 if a["variant"] == b["variant"]]
    duplicate_agreement["all_same_variant_pairs"] = len(all_same_state_duplicates)
    duplicate_agreement["all_same_variant_R1_agreement"] = sum(a["R1_action"] == b["R1_action"] for a,b in all_same_state_duplicates)
    discordance = {f"{left}_{right}": sum(r[left + "_correct"] != r[right + "_correct"] for r in records)
                   for left,right in [("R1","R2"),("R2","R3")]}
    return {"state_actions":counts, "configuration_bootstraps":intervals,
            "wrong_restart_by_configuration":{"increased":changes[1], "same":changes[0], "decreased":changes[-1]},
            "matched_opposite_states":state_pairs, "duplicate_checkpoint_screen":duplicate_agreement,
            "correctness_discordance_of_960":discordance}


if __name__ == "__main__":
    print(json.dumps(analyze(), indent=2))


