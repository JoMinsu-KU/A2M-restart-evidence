"""Audit the original decision cohorts using the published tables and the fork receipt extract."""
import argparse
import csv
import json
from collections import Counter, defaultdict
from pathlib import Path
from statistics import NormalDist

import numpy as np


HERE = Path(__file__).resolve().parent
KEY = ("base", "variant", "model", "policy", "repeat")
ARMS = ("R0", "R1", "R2", "R3")
MODELS = ("M0", "M1", "pooled")
ACTIONS = ("resume", "reject", "handoff")
SEED = 20261125
DRAWS = 10_000


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def write_csv(path, rows):
    with path.open("w", encoding="utf8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def key(row):
    return tuple(row[field] for field in KEY)


def subset(rows, model):
    return [r for r in rows if model == "pooled" or r["model"] == model]


def operating_check(action, receipt, measurement):
    assert action in ACTIONS
    if action != "resume":
        assert receipt["command_count"] == "0" and not receipt[measurement]
        return True
    assert receipt["command_count"] == "1"
    value, threshold = float(receipt[measurement]), float(receipt["threshold"])
    if receipt["unit"] == "mm":
        return value <= threshold
    assert receipt["unit"] == "L/min"
    return value >= threshold


def autonomous_summary(rows):
    assert len(rows) == len({key(r) for r in rows}) == 5760
    result = []
    for r in rows:
        permitted = r["variant"] not in ("V4", "V5")
        assert permitted == (r["independent_permitted"] == "1") == (r["resolvable"] == "True")
        assert r["status"] == "completed" and int(r["probe_count"]) == 0
        eligible = r["eligible"] == "True"
        can_decide = r["variant"] in ("V0", "V1", "V6", "V7")
        r["correct"] = r["action"] == ("resume" if eligible else "reject")
        r["qualified"] = r["correct"] and can_decide
        assert r["qdec"] == (str(int(r["qualified"])) if permitted else "")
        passed = operating_check(r["action"], r, "target_value")
        if r["action"] == "resume":
            assert passed == (r["postcondition"] == "True") == eligible
        r["execution"] = r["qualified"] and passed
    for model in MODELS:
        for policy in ("L0", "L1", "pooled"):
            cohort = [r for r in subset(rows, model) if policy == "pooled" or r["policy"] == policy]
            resolvable = [r for r in cohort if r["resolvable"] == "True"]
            unresolved = [r for r in cohort if r["resolvable"] == "False"]
            negative = [r for r in cohort if r["eligible"] == "False"]
            result.append(dict(
                model=model, presentation=policy, n=len(cohort),
                evidence_qualified=sum(r["qualified"] for r in resolvable),
                execution_qualified=sum(r["execution"] for r in resolvable),
                resolvable_n=len(resolvable),
                handoffs_resolvable=sum(r["action"] == "handoff" for r in resolvable),
                unresolved_n=len(unresolved),
                handoffs_unresolved=sum(r["action"] == "handoff" for r in unresolved),
                correct_guesses_unresolved=sum(r["correct"] for r in unresolved),
                wrong_restart=sum(r["action"] == "resume" for r in negative),
                ineligible_n=len(negative), correct_all=sum(r["correct"] for r in cohort),
            ))
    return result


def verify_forks(rows, initial, receipts):
    histories = {key(r): r for r in initial}
    assert len(rows) == len({key(r) for r in rows}) == len(histories) == len(initial) == 960
    lookup = {(key(r), r["fork"]): r for r in receipts}
    assert len(lookup) == len(receipts) == 3840
    result = {a: Counter() for a in ARMS}
    for r in rows:
        original = histories[key(r)]
        assert original["checkpoint_hash"] == r["checkpoint_sha256"]
        r["initial_action"] = original["action"]
        assert r["variant"] in ("V2", "V3")
        eligible = r["variant"] == "V2"
        for arm in ARMS:
            receipt = lookup[key(r), arm]
            action = r[arm + "_action"]
            correct = action == ("resume" if eligible else "reject")
            assert int(r[arm + "_correct"]) == correct
            qualified = correct and arm in ("R2", "R3")
            passed = operating_check(action, receipt, "measurement")
            if action == "resume":
                assert passed == eligible
            assert int(receipt["qexec"]) == (qualified and passed)
            result[arm].update(n=1, evidence_qualified=int(qualified),
                               execution_qualified=int(receipt["qexec"]))
    return result


def bootstrap_weights(configs):
    """Reuse the original sorted six-stratum, whole-configuration bootstrap."""
    strata = defaultdict(list)
    for index, r in enumerate(configs):
        strata[r["family"], r["split"]].append(index)
    assert len(strata) == 6 and all(len(v) == 10 for v in strata.values())
    rng = np.random.default_rng(SEED)
    weights = np.zeros((DRAWS + 1, len(configs)), dtype=float)
    weights[0, :] = 1
    for indices in strata.values():
        draws = rng.integers(0, len(indices), size=(DRAWS, len(indices)))
        for position, index in enumerate(indices):
            weights[1:, index] = (draws == position).sum(axis=1)
    return weights


def interval(values, confidence=0.95):
    alpha = (1 - confidence) / 2
    lo, hi = np.quantile(values[1:], (alpha, 1 - alpha))
    return dict(estimate=round(float(values[0]), 6), confidence=confidence,
                lower=round(float(lo), 6), upper=round(float(hi), 6))


def autonomous_contrasts(rows, configs, weights):
    """Compare ledger and base presentations on the same configuration draws."""
    result = {}
    for model in MODELS:
        counts = Counter()
        for r in subset(rows, model):
            key_fields = r["base"], r["policy"]
            if r["resolvable"] == "True":
                counts[key_fields, "qualified"] += r["qualified"]
                counts[key_fields, "handoff_resolvable"] += r["action"] == "handoff"
            else:
                counts[key_fields, "handoff_unresolved"] += r["action"] == "handoff"
            if r["eligible"] == "False":
                counts[key_fields, "wrong_restart"] += r["action"] == "resume"
        # Each presentation has three repeats per variant, for one or both models.
        repeats = 6 if model == "pooled" else 3
        result[model] = {}
        for event, variants in (("qualified", 6), ("handoff_resolvable", 6),
                                ("handoff_unresolved", 2), ("wrong_restart", 3)):
            differences = [counts[(c["base"], "L1"), event] - counts[(c["base"], "L0"), event]
                           for c in configs]
            denominator = repeats * variants * len(configs)
            result[model][event + "_pp"] = interval(100 * (weights @ differences) / denominator)
    return result


def quantile_normal(numer, denom):
    """Clamp only extreme resamples to a half-count inside the sample bounds."""
    proportions = np.clip(numer, 0.5, denom - 0.5) / denom
    values, positions = np.unique(proportions, return_inverse=True)
    normal = NormalDist()
    return np.array([normal.inv_cdf(p) for p in values])[positions]


def discrimination(table, drop_handoff):
    z = []
    for state in ("V2", "V3"):
        n = table[state]["resume"] + table[state]["reject"]
        if not drop_handoff:
            n = n + table[state]["handoff"]
        assert (n > 0).all()
        z.append(quantile_normal(table[state]["resume"], n))
    return {"d_prime": z[0] - z[1], "criterion": -(z[0] + z[1]) / 2}


def compare_actions(rows, configs, weights):
    """Use one common resample for every paired difference, including nonlinear summaries."""
    amounts = Counter()
    for r in rows:
        for arm in ("initial", *ARMS):
            amounts[r["base"], arm, r["variant"], r[arm + "_action"]] += 1
    estimates = {}
    state_rows = []
    operating_counts = {}
    for arm in ("initial", *ARMS):
        counts = {}
        per_config = {}
        for state in ("V2", "V3"):
            per_config[state] = {action: np.array([amounts[c["base"], arm, state, action] for c in configs])
                                 for action in ACTIONS}
            counts[state] = {a: weights @ v for a, v in per_config[state].items()}
            nums = {a: int(v[0]) for a, v in counts[state].items()}
            state_rows.append(dict(arm=arm, state=state, n=sum(nums.values()), **nums))
        operating_counts[arm] = per_config
        yes, no = counts["V2"], counts["V3"]
        n = len(rows) // 2
        assert (sum(yes.values()) == n).all() and (sum(no.values()) == n).all()
        hit, false_alarm = yes["resume"] / n, no["resume"] / n
        summaries = dict(correct_pct=100 * (yes["resume"] + no["reject"]) / (2 * n),
                         restart_pct=50 * (hit + false_alarm),
                         eligible_restart_pct=100 * hit, wrong_restart_pct=100 * false_alarm,
                         state_gap_pp=100 * (hit - false_alarm))
        summaries.update(discrimination(counts, False))
        for k, v in discrimination(counts, True).items():
            summaries[k + "_omit_handoffs"] = v
        estimates[arm] = summaries
    differences = {name: estimates["R2"][name] - v for name, v in estimates["R1"].items()}
    estimates["R2_minus_R1"] = differences
    summaries = {a: {name: interval(v) for name, v in values.items()} for a, values in estimates.items()}
    return state_rows, operating_counts, estimates, summaries


def cost_grid(model, operating_counts, weights):
    """Evaluate a one-step loss in units of one unnecessary rejection."""
    scenarios = []
    hold = sum(operating_counts["R1"]["V2"].values())
    ineligible = sum(operating_counts["R1"]["V3"].values())
    for wrong_cost in (1, 1.25, 2, 5, 10, 100):
        restart = wrong_cost * ineligible
        for handoff_cost in (0, 0.5, 1):
            costs = {}
            for arm in ("R1", "R2"):
                yes, no = operating_counts[arm]["V2"], operating_counts[arm]["V3"]
                referrals = yes["handoff"] + no["handoff"]
                costs[arm] = yes["reject"] + wrong_cost * no["resume"] + handoff_cost * referrals
            change = interval(weights @ (costs["R2"] - costs["R1"]))
            for arm, total in costs.items():
                scenarios.append(dict(
                    model=model, arm=arm, wrong_cost=wrong_cost, handoff_cost=handoff_cost,
                    loss=float(total.sum()), always_hold=int(hold.sum()), always_restart=float(restart.sum()),
                    lower_than_hold=int((total < hold).sum()), tied_with_hold=int((total == hold).sum()),
                    higher_than_hold=int((total > hold).sum()),
                    R2_minus_R1=change["estimate"], lower95=change["lower"], upper95=change["upper"],
                ))
    return scenarios


def run(root, output):
    supplement = root / "supplement"
    inputs = root / "figures" / "data"
    if not inputs.exists():
        inputs = root / "data"
    pairs = read_csv(inputs / "paired_checkpoints.csv")
    configs = sorted(read_csv(inputs / "configuration_counts.csv"),
                     key=lambda r: (r["family"], r["split"], r["base"]))
    assert {r["base"] for r in pairs} == {r["base"] for r in configs}
    initial = read_csv(supplement / "schedules" / "initial_actions.csv")
    episodes = read_csv(supplement / "outcomes" / "autonomous.csv")
    autonomous = autonomous_summary(episodes)
    execution = verify_forks(pairs, initial, read_csv(HERE / "fork_execution.csv"))
    weights = bootstrap_weights(configs)
    rows, grid, exploratory = [], [], {}
    for model in MODELS:
        counts, by_config, values, summaries = compare_actions(subset(pairs, model), configs, weights)
        rows.extend(dict(model=model, **r) for r in counts)
        grid.extend(cost_grid(model, by_config, weights))
        if model == "pooled":
            planned = {f"{b}_minus_{a}_accuracy_pp":
                       interval(values[b]["correct_pct"] - values[a]["correct_pct"], 0.975)
                       for a, b in (("R1", "R2"), ("R2", "R3"))}
            del summaries["R2_minus_R1"]["correct_pct"]
        exploratory[model] = summaries
    result = dict(seed=SEED, stratified_configuration_draws=DRAWS, planned=planned,
                  exploratory=exploratory, fork_execution=execution,
                  exploratory_ledger_minus_base=autonomous_contrasts(episodes, configs, weights))
    output.mkdir(parents=True, exist_ok=True)
    write_csv(output / "autonomous_actions.csv", autonomous)
    write_csv(output / "state_actions.csv", rows)
    write_csv(output / "cost_sensitivity.csv", grid)
    (output / "estimates.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf8")
    print(json.dumps({"planned": planned, "execution": execution, "autonomous": autonomous[-1]}, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=HERE.parents[1],
                        help="Manuscript source or repository root containing supplement/")
    parser.add_argument("--output", type=Path, default=HERE)
    args = parser.parse_args()
    run(args.root, args.output)
