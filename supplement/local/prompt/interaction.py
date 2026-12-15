"""Exploratory report-by-wording contrast computed after the wording run."""
import argparse
from collections import defaultdict
import csv
import json
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent


def summarize(original, edited, model):
    strata = defaultdict(lambda: defaultdict(dict))
    for row in edited:
        if model != "pooled" and model != row["model"]:
            continue
        key = row["id"], row["arm"]
        source = original[key]
        assert source["input_sha256"] == row["source_sha256"]
        assert int(source["seed"]) == row["seed"]
        assert row["valid"]
        values = [source["action"] == "resume", row["decision"]["choice"] == "resume"]
        pairs = strata[row["family"], row["split"]][row["base"]]
        assert key not in pairs
        pairs[key] = np.array(values, dtype=int)

    rng = np.random.default_rng(20261125)
    samples = np.zeros((10000, 3))
    estimates = []
    n = 0
    assert len(strata) == 6
    for _, group in sorted(strata.items()):
        assert len(group) == 2
        per_configuration = []
        for _, pairs in sorted(group.items()):
            gains = [v - pairs[identifier, "R1"] for (identifier, arm), v in pairs.items() if arm == "R2"]
            assert len(gains) == (8 if model == "pooled" else 4)
            n += len(gains)
            original_gain, edited_gain = np.mean(gains, axis=0)
            per_configuration.append([original_gain, edited_gain, edited_gain-original_gain])
        indices = rng.integers(0, len(group), size=(10000, len(group)))
        samples += np.asarray(per_configuration)[indices].sum(axis=1) / 12
        estimates.extend(per_configuration)
    means = 100*np.mean(estimates, axis=0)
    lower, upper = 100*np.quantile(samples, [.025, .975], axis=0)
    for j, name in enumerate(("original_R2_minus_R1", "edited_R2_minus_R1", "edited_minus_original_contrast")):
        yield {"model":model,"estimate":name,"n_histories":n,"numerator":round(means[j]*n/100),
               "pp":round(means[j],5),"lower95":round(lower[j],5),"upper95":round(upper[j],5)}


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true")
    args=parser.parse_args()
    with (HERE.parent/"actions.csv").open(encoding="utf8",newline="") as stream:
        original = {(r["id"],r["arm"]):r for r in csv.DictReader(stream) if r["draw"]=="0"}
    with (HERE/"completions.jsonl").open(encoding="utf8") as stream:
        edited=list(map(json.loads,stream))
    assert len(edited) == 192
    results=[r for m in ("M0","M1","pooled") for r in summarize(original,edited,m)]
    for row in results:
        print(row)
    if args.write:
        with (HERE/"interaction.csv").open("w",encoding="utf8",newline="") as stream:
            out=csv.DictWriter(stream,fieldnames=list(results[0]),lineterminator="\n")
            out.writeheader()
            out.writerows(results)


if __name__=="__main__":
    main()
