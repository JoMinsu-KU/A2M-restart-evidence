"""Verify and summarize the paired report, counterfactual value and seed checks."""
import argparse
from collections import Counter, defaultdict
import csv
import gzip
import hashlib
import json
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ARMS = ("R1", "R2", "swap")
MODELS = ("M0", "M1", "pooled")
DRAWS = (0, 1)


def sha_file(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def independent(payload):
    message = payload["messages"][-1]["content"]
    report, _ = json.JSONDecoder().raw_decode(message)
    return report["report"][1]["record"]


def verify_inputs(inputs):
    assert len(inputs) == 960
    assert len({s for row in inputs.values() for s in row["seeds"]}) == 1920
    assert len({row["base"] for row in inputs.values()}) == 60
    for row in inputs.values():
        donor = inputs[row["donor_id"]]
        assert donor["donor_id"] == row["id"]
        assert {row["variant"], donor["variant"]} == {"V2", "V3"}
        for field in ("base", "family", "split", "model", "policy", "repeat"):
            assert row[field] == donor[field]
        for arm, payload in row["payloads"].items():
            assert hashlib.sha256(canonical(payload).encode()).hexdigest() == row["hashes"][arm]
            assert payload["messages"][:-1] == row["payloads"]["R1"]["messages"][:-1]
        # Reconstruct the swapped message independently from the recipient and donor.
        r2 = row["payloads"]["R2"]
        swap = row["payloads"]["swap"]
        msg = r2["messages"][-1]["content"]
        doc, pos = json.JSONDecoder().raw_decode(msg)
        recipient = doc["report"][1]["record"]
        source = independent(donor["payloads"]["R2"])
        assert recipient["feature"] != source["feature"]
        assert [x[0] for x in recipient["observations"]] == [x[0] for x in source["observations"]]
        for k in ("feature", "observations", "reference_position_mm"):
            if k in source:
                recipient[k] = source[k]
        assert swap["messages"][-1]["content"] == canonical(doc) + msg[pos:]
        assert {k:v for k,v in swap.items() if k!="messages"} == {k:v for k,v in r2.items() if k!="messages"}


def load(directory, compact):
    protocol = json.loads((directory/"protocol.json").read_bytes())
    assert sha_file(directory/"inputs.jsonl.gz") == protocol["input_sha256"]
    with gzip.open(directory/"inputs.jsonl.gz") as f:
        inputs = {row["id"]:row for row in map(json.loads, f)}
    verify_inputs(inputs)
    if compact:
        with (directory/"actions.csv").open(encoding="utf8", newline="") as stream:
            rows = list(csv.DictReader(stream))
    else:
        with (directory/"completions.jsonl").open(encoding="utf8") as stream:
            rows = [json.loads(line) for line in stream]
    assert len(rows) == protocol["draws"] == 5760
    assert len({r["provider_id"] for r in rows}) == len(rows)
    observed = {}
    for row in rows:
        job = inputs[row["id"]]
        arm = row["arm"]
        draw = int(row["draw"])
        assert int(row["seed"]) == job["seeds"][draw]
        assert row["input_sha256"] == job["hashes"][arm]
        for field in ("base", "variant", "policy", "repeat", "family", "split", "model"):
            assert str(row[field]) == str(job[field])
        if compact:
            action = row["action"]
        else:
            action = row["decision"]["choice"] if row["valid"] else "invalid"
        assert action in ("resume", "reject", "handoff", "invalid")
        key = row["id"], arm, draw
        assert key not in observed
        observed[key] = action
        row["action"] = action
    assert set(observed) == {(key,arm,draw) for key in inputs for arm in ARMS for draw in DRAWS}
    return inputs, rows, observed


def compact_actions(rows):
    fields = ("id","model","base","family","split","variant","policy","repeat","arm","draw","seed",
              "input_sha256","action","provider_id","utc")
    rows = sorted(rows, key=lambda r:(r["id"],r["arm"],r["draw"]))
    return [{field:r[field] for field in fields} for r in rows]


def summarize(inputs, observed):
    # Component rates and pair differences share the same cluster bootstrap.
    rates, effects, details = [], [], []
    for model in MODELS:
        choice_counts = defaultdict(Counter)
        by_estimate = defaultdict(lambda: defaultdict(list))
        strata = defaultdict(set)
        for run_id, row in inputs.items():
            if model != "pooled" and row["model"] != model:
                continue
            base, variant = row["base"], row["variant"]
            strata[row["family"],row["split"]].add(base)
            eligible = variant == "V2"
            correct_action = "resume" if eligible else "reject"
            for arm in ARMS:
                a, b = (observed[run_id,arm,d] for d in DRAWS)
                by_estimate[f"seed_{arm}_discordance"][base].append(int(a!=b))
                if arm in ("R1", "R2"):
                    # Secondary diagnostic for comparison with the archived 424/960.
                    flip = int((a==correct_action) != (b==correct_action))
                    by_estimate[f"seed_{arm}_correctness_discordance"][base].append(flip)
                choice_counts[arm,variant].update([a,b])
            for draw in DRAWS:
                r1, r2, swap = [observed[run_id,arm,draw] for arm in ARMS]
                good, bad = (r2,swap) if eligible else (swap,r2)
                response_gain = int(r2=="resume")-int(r1=="resume")
                value_gain = int(good=="resume")-int(bad=="resume")
                measurements = {
                    "value_permissive_minus_adverse": value_gain,
                    "value_contrast_minus_report_contrast": value_gain - response_gain,
                    "permissive_restart": int(good=="resume"),
                    "adverse_restart": int(bad=="resume"),
                    "permissive_restart_only": int(good=="resume" and bad!="resume"),
                    "adverse_restart_only": int(bad=="resume" and good!="resume"),
                    "R2_minus_R1": response_gain,
                    f"R2_minus_R1_{variant}": response_gain,
                    "report_discordance": int(r1!=r2),
                    "report_correctness_discordance": int((r1==correct_action) != (r2==correct_action)),
                    "swap_discordance": int(swap!=r2),
                    "R2_minus_R1_correct": int(r2==correct_action)-int(r1==correct_action),
                }
                for metric, value in measurements.items():
                    by_estimate[metric][base].append(value)
        assert len(strata)==6 and all(len(v)==10 for v in strata.values())
        for (arm,variant), counts in sorted(choice_counts.items()):
            rates.append({"model":model,"arm":arm,"original_state":variant,
                          "displayed_state":("none" if arm=="R1" else variant if arm=="R2" else ("V3" if variant=="V2" else "V2")),
                          "n":sum(counts.values()), **{k:counts[k] for k in ("resume","reject","handoff","invalid")}})
        for metric, grouped in by_estimate.items():
            assert len(grouped)==60 and len({len(v) for v in grouped.values()})==1
            rng = np.random.default_rng(20261125)
            sample = np.zeros(10000)
            all_values = []
            for stratum, region in sorted(strata.items()):
                means = []
                for key in sorted(region):
                    values = grouped[key]
                    all_values.extend(values)
                    means.append(np.mean(values))
                    details.append({"model":model,"base":key,"family":stratum[0],"split":stratum[1],
                                    "measure":metric,"n":len(values),"numerator":sum(values)})
                idx = rng.integers(0, len(means), size=(10000,len(means)))
                sample += np.array(means)[idx].mean(axis=1) / len(strata)
            low, high = np.quantile(sample, [.025,.975])
            effects.append({"model":model,"measure":metric,"n":len(all_values),"numerator":sum(all_values),
                            "percent_or_pp":round(100*np.mean(all_values),5),
                            "lower95":round(100*low,5),"upper95":round(100*high,5)})
    return rates, effects, details


def write_csv(path, rows):
    with path.open("w",encoding="utf8",newline="") as stream:
        writer = csv.DictWriter(stream,fieldnames=list(rows[0]),lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main():
    args=argparse.ArgumentParser()
    args.add_argument("--directory",type=Path,default=HERE)
    args.add_argument("--compact",action="store_true",help="Use actions.csv instead of the complete response log.")
    args.add_argument("--write",action="store_true",help="Write the derived CSV files.")
    options=args.parse_args()
    base=options.directory
    inputs,rows,observed=load(base,options.compact)
    rates,effects,details=summarize(inputs,observed)
    print("Terminal choices:",dict(Counter(observed.values())))
    for row in effects:
        print(row["model"],row["measure"],row["numerator"],row["n"],row["percent_or_pp"],row["lower95"],row["upper95"])
    if options.write:
        if not options.compact:
            write_csv(base/"actions.csv",compact_actions(rows))
        write_csv(base/"rates.csv",rates)
        write_csv(base/"effects.csv",effects)
        write_csv(base/"by_configuration.csv",details)


if __name__=="__main__":
    main()
