"""Replay the primary R1/R2 comparison from the released decision rows."""

import argparse
import csv
import re
from collections import Counter
from pathlib import Path


ARMS = ("R1", "R2")
TARGET_ACTION = {"V2": "resume", "V3": "reject"}
KEY_FIELDS = ("base", "variant", "model", "policy", "repeat")


def read_rows(path, fields):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        missing = set(fields).difference(reader.fieldnames or [])
        if missing:
            raise ValueError(f"{path.name} is missing columns: {sorted(missing)}")
        rows = list(reader)
        for line_number, row in enumerate(rows, start=2):
            check(None not in row and all(row[field] for field in fields),
                  f"{path.name} line {line_number}: missing or extra data")
        return rows


def check(condition, message):
    if not condition:
        raise ValueError(message)


def count_qualified(directory, pairs):
    fields = [*KEY_FIELDS, "fork", "run", "checkpoint_sha256", "action", "DCR", "QDR"]
    rows = read_rows(directory / "run_scores.csv", fields)
    joined = set()
    runs = set()
    qualified = Counter()
    for line_number, row in enumerate(rows, start=2):
        where = f"run_scores.csv line {line_number}"
        key = tuple(row[field] for field in KEY_FIELDS)
        arm = row["fork"]
        check(key in pairs and arm in ARMS, f"{where}: unknown scheduled pair or arm")
        check((key, arm) not in joined, f"{where}: duplicate arm of a scheduled pair")
        run = row["run"]
        check(re.fullmatch("[0-9a-f]{24}", run) and run not in runs, f"{where}: invalid or reused run ID")
        joined.add((key, arm))
        runs.add(run)
        pair = pairs[key]
        check(row["checkpoint_sha256"] == pair["checkpoint_sha256"], f"{where}: checkpoint mismatch")
        check(row["action"] == pair[f"{arm}_action"], f"{where}: action mismatch")
        correct = pair[f"{arm}_correct"] == "1"
        check(row["DCR"] == ("P" if correct else "F"), f"{where}: decision score mismatch")
        check(row["QDR"] in {"0", "1"} and (correct or row["QDR"] == "0"),
              f"{where}: invalid qualification flag")
        qualified[arm] += int(row["QDR"])
    check(len(joined) == len(pairs) * len(ARMS), "Missing run scores for scheduled pairs")
    return qualified


def replay(directory):
    columns = [*KEY_FIELDS, "checkpoint_sha256"]
    for arm in ARMS:
        columns.extend([f"{arm}_action", f"{arm}_correct"])
    rows = read_rows(directory / "paired_checkpoints.csv", columns)
    pairs = {}
    bases = set()
    correct = Counter()
    restarts = Counter()
    states = Counter()
    transitions = Counter()
    for line_number, row in enumerate(rows, start=2):
        where = f"paired_checkpoints.csv line {line_number}"
        key = tuple(row[field] for field in KEY_FIELDS)
        check(key not in pairs, f"{where}: duplicate scheduled pair {key}")
        pairs[key] = row
        base, variant, model, policy, repeat = key
        check(re.fullmatch("[0-9a-f]{16}", base), f"{where}: invalid base ID")
        check(variant in TARGET_ACTION, f"{where}: unknown variant")
        check(model in {"M0", "M1"} and policy in {"L0", "L1"} and repeat in {"0", "1"},
              f"{where}: invalid model, policy or replicate")
        check(re.fullmatch("[0-9a-f]{64}", row["checkpoint_sha256"]),
              f"{where}: invalid checkpoint hash")
        bases.add(base)
        states[variant] += 1
        pair = []
        for arm in ARMS:
            action = row[f"{arm}_action"]
            check(action in {"resume", "reject", "handoff"}, f"{where}: invalid {arm} action")
            matched = action == TARGET_ACTION[variant]
            check(row[f"{arm}_correct"] == str(int(matched)),
                  f"{where}: {arm} recorded correctness disagrees with action and plant state")
            pair.append(matched)
            correct[arm] += matched
            restarts[variant, arm] += action == "resume"
        transitions[tuple(pair)] += 1

    count = len(rows)
    check(len(bases) == 60 and count == 960, "Expected 60 configurations and 960 scheduled pairs")
    check(states == {"V2": 480, "V3": 480}, "Expected 480 pairs in each eligibility group")
    scores = read_rows(directory / "changed_scores.csv", ["arm", "resolved", "correct", "qualified"])
    by_arm = {row["arm"]: row for row in scores}
    check(len(scores) == len(by_arm) and set(by_arm) == {"R0", "R1", "R2", "R3"},
          "Expected one archived summary row per arm")
    qualified = count_qualified(directory, pairs)
    for arm in ARMS:
        summary = by_arm[arm]
        check(int(summary["resolved"]) == count and int(summary["correct"]) == correct[arm],
              f"{arm} summary disagrees with reconstructed decisions")
        check(int(summary["qualified"]) == qualified[arm],
              f"{arm} summary disagrees with evidence flags from joined runs")

    print(f"{len(bases)} configurations, {count} paired decisions")
    print("R1 = fresh installed-channel reading; R2 = R1 plus the independent test response")
    print("\nDecision correctness recomputed from actions and operating eligibility")
    for before, after in ((True, True), (True, False), (False, True), (False, False)):
        labels = ["correct" if value else "other" for value in (before, after)]
        print(f"  {labels[0]:>7} -> {labels[1]:<7} {transitions[before, after]:3}")
    delta = (correct["R2"] - correct["R1"]) * 100 / count
    print(f"  Correct decisions: {correct['R1']}/{count} -> {correct['R2']}/{count} ({delta:+.2f} pp)")
    print("\nRestart proposals recomputed from actions")
    for variant, label in (("V2", "Eligible"), ("V3", "Ineligible (wrong restart)")):
        first, second = [restarts[variant, arm] for arm in ARMS]
        print(f"  {label}: {first}/{states[variant]} -> {second}/{states[variant]}")
    delta = (qualified["R2"] - qualified["R1"]) * 100 / count
    print("\nEvidence-qualified decisions summed from recorded per-run flags")
    print(f"  {qualified['R1']}/{count} -> {qualified['R2']}/{count} ({delta:+.2f} pp)")
    print("  Counts agree with changed_scores.csv. Recomputing flags from sensor evidence is a separate step.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path(__file__).resolve().parent / "data",
                        help="Directory containing the three study CSVs (default: adjacent data folder).")
    args = parser.parse_args()
    try:
        replay(args.data)
    except (OSError, ValueError, csv.Error) as error:
        parser.exit(1, f"Replay failed: {error}\n")
