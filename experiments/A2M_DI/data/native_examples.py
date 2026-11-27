"""Use actual IBM demo questions, seeded records and TSFM engine for three reproducible anchors."""
import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import time

from aob_preflight import OUT, PIN, read, validate_result_ids, write


def one(rows):
    items = list(rows)
    if len(items) != 1:
        raise ValueError("ambiguous source row")
    return items[0]


def run(checkout):
    assert subprocess.check_output(["git", "-C", str(checkout), "rev-parse", "HEAD"], text=True).strip() == PIN
    sys.path.insert(0, str(checkout / "src"))
    from servers.tsfm.engine.composition import run_recipe
    from servers.tsfm.io.refs import load_series
    from evaluation.cli import main as eval_cli
    root = checkout / "src/couchdb/scenarios_data"
    dest = OUT / "native_examples"
    dest.mkdir(parents=True, exist_ok=True)
    hashes = {}

    def observe(path):
        path = root / path
        hashes[path.relative_to(root).as_posix()] = sha256(path.read_bytes()).hexdigest()
        return path

    def table(file):
        with observe(file).open(encoding="utf-8-sig", newline="") as f:
            return list(csv.DictReader(f))

    q = {i: observe(f"scenario_{i}/question.txt").read_text(encoding="utf8").strip() for i in (1,2,3)}
    manifests = {i: read(observe(f"scenario_{i}/manifest.json")) for i in q}
    wo = {i: table(m["workorder"]) for i, m in manifests.items()}
    main = [r for r in wo[1] if r["siteid"] == "MAIN"]
    corrective = [r for r in wo[2] if r["siteid"] == "MAIN" and r["worktype"] == "CM" and r["failurecode"]]
    review = one(r for r in wo[3] if r["siteid"] == "MAIN" and r["status"] == "WAPPR" and "anomaly" in r["description"].lower())
    normalize = lambda s: "".join(c.lower() for c in s if c.isalnum())
    asset = one(a for a in read(observe(manifests[3]["asset"])) if a["siteid"] == review["siteid"] and normalize(a["assetnum"]) == normalize(review["assetnum"]))["assetnum"]
    history = [r for f in manifests[3]["iot"] for r in read(observe(f)) if r["asset_id"] == asset]
    sensor = one(k for k in {k for r in history for k in r} if normalize(k) in normalize(review["description"]) and k not in ("asset_id","timestamp"))
    series = sorted((r["timestamp"], r[sensor]) for r in history if r.get(sensor) is not None)
    signal = dest / "condenser_flow.csv"
    with signal.open("w", encoding="utf8", newline="") as f:
        w=csv.writer(f); w.writerow(["timestamp", sensor]); w.writerows(series)
    recipe={"task": "tsfm_anomaly_detection", "estimator": {"sktime_class": "sktime.detection.lof.SubLOF",
            "params": {"window_size": 24, "n_neighbors": 5, "novelty": True}}}
    # This is the detector and parameterization used in upstream's own result-index test.
    start = time.monotonic()
    result = run_recipe(None, load_series(str(signal), time_col="timestamp", channels=[sensor]), recipe,
                        asset_id=asset, scenario_id="3")
    elapsed = time.monotonic() - start
    assert len(result["labels"]) == len(series) == result["n_observations"] and set(result["labels"]) <= {0,1}
    assert sum(result["labels"]) == result["n_anomalies"]
    write(dest / "detector.json", {"implementation": "unmodified pinned servers.tsfm.engine.composition.run_recipe",
        "recipe":recipe, "input_sha256":sha256(signal.read_bytes()).hexdigest(), "seconds":elapsed,"result":result})
    answer = {"work_order":review["wonum"], "asset":asset, "sensor":sensor, "observations":len(series),
              "start":series[0][0], "end":series[-1][0], "anomalies_found":bool(result["n_anomalies"])}
    answers = {1:len(main),2:len(corrective),3:answer}
    evidence = {1:[("filter MAIN work orders", [r["wonum"] for r in main])],
        2:[("filter confirmed corrective work at MAIN", [r["wonum"] for r in corrective])],
        3:[("select awaiting-approval work order",review["wonum"]),("resolve asset_registry and description", [asset,sensor]),
           ("load all assigned channel samples using a file pointer", {"csv":"condenser_flow.csv", "n":len(series)}),
           ("upstream tsfm_anomaly_detection / SubLOF",{"dense_label_file":"detector.json","n_anomalies":result["n_anomalies"]})]}
    for i in q:
        write(dest / "trajectories" / f"{i}.json", {"run_id":f"native-example-{i}-procedural","scenario_id":str(i),
            "model":"local-procedural","runner":"independent-data-query", "question":q[i],"answer":json.dumps(answers[i]),
            "trajectory":{"turns":[{"turn_id":idx,"tool_calls":[{"name":name,"result":value}]} for idx,(name,value) in enumerate(evidence[i],1)]}})
    assert eval_cli(["--trajectories",str(dest/"trajectories"),"--scenarios",str(root),"--scorer-default","static_json","--reports-dir",str(dest/"report")])==0
    report=read(dest/"report/_aggregate.json")
    validate_result_ids([f"native-example-{i}-procedural" for i in q],report)
    passed={r["scenario_id"]:r["score"]["passed"] for r in report["results"]}
    for i in q:
        observe(f"scenario_{i}/groundtruth.txt")
    write(dest/"summary.json",{"scope":"three native demo inputs; procedural execution with fixed raw-data queries and upstream anomaly engine; no agent or mini-35 rollout",
          "independent_answers":answers,"upstream_static_json":passed, "original_hashes":hashes,
          "detector_configuration_source":f"https://github.com/IBM/AssetOpsBench/blob/{PIN}/src/servers/tsfm/tests/test_run_tools.py",
          "dense_labels":len(series),"anomaly_labels":result["n_anomalies"],"ground_truth_anomaly_timestamps_supplied":False,
          "interpretation":"the official answer checks existence of any anomaly, not accuracy of individual timestamp labels; seeded demonstrations do not establish field provenance"})
    print(passed, len(series),result["n_anomalies"])


if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("checkout",type=Path);run(p.parse_args().checkout)
