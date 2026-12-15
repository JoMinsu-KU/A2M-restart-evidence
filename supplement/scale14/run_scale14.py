"""Run the post-review 14B extension on an existing A2M_DI simulation archive.

The native study supplies the MCP interface and verified simulation packets.
All new files go to the directory specified by --out.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
import gzip
import hashlib
import json
import sys
import time

import requests


def canonical(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def save(path, value):
    payload = (canonical(value) + "\n").encode()
    if path.suffix == ".gz":
        payload = gzip.compress(payload, mtime=0)
    tmp = path.with_suffix(path.suffix + ".part")
    tmp.write_bytes(payload)
    tmp.replace(path)


def rows(path):
    return [json.loads(line) for line in path.read_bytes().splitlines() if line.strip()]


def inputs(root):
    original = {r["base"] for r in rows(root / "analysis/scale_control/jobs.jsonl")}
    tasks = [r for r in rows(root / "registry/tasks.jsonl")
             if r["split"] in ("id", "ood") and r["variant"] in ("V2", "V3")]
    assert len(tasks) == 120 and len(original) == 12
    assert original <= {t["base"] for t in tasks}
    samples = []
    for task in tasks:
        for policy in ("L0", "L1"):
            for repeat in (0, 1):
                suffix = [task["task"], policy, repeat, "scale-extension-20261215"]
                samples.append(dict(task, policy=policy, repeat=repeat, model="S14",
                                    original_subset=task["base"] in original,
                                    run=digest(canonical(suffix).encode())[:24]))
    assert len({r["run"] for r in samples}) == 480
    return sorted(samples, key=lambda j: j["run"])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--study", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument("--port", type=int, default=18514)
    parser.add_argument("--workers", type=int, default=2)
    args = parser.parse_args()
    root = args.study.resolve()
    out = args.out.resolve()
    raw = out / "private" / "responses"
    raw.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(root / "tools"))
    import model_run as actor
    import provider
    from scale_control import SHARDS

    server = f"http://127.0.0.1:{args.port}"
    assert requests.get(server + "/v1/models", timeout=6).json()["data"][0]["id"] == "qwen14-di"
    provider.ROUTES["S14"] = ("qwen14", args.port)
    jobs = inputs(root)
    manifest = {
        "purpose": "Exploratory scaling extension specified after peer review; separate from the original twelve-configuration results.",
        "sample": "All 60 original configurations x V2/V3 x L0/L1 x two new replicates. A new core and two independent continuations (R1/R2) per schedule.",
        "primary": "Restart requests separately for V2 and V3. Also report correctness and handoffs. Compare with matched Qwen 3B schedules by design cell, not by identical model generations.",
        "uncertainty": "Exploratory 95% percentile bootstrap, 10000 whole-configuration resamples within mechanism and split, seed 20261125.",
        "prior_exposure": "Count autonomous independent tests. For histories that contain a probe, withhold all post-initial turns (including the initial decision) in both forks. Flag these cases and report separately.",
        "seeds": "Original actor seed algorithm using repeat indices 2 and 3 instead of 0 and 1, paired across R1 and R2 and across L0/L1.",
        "failure_policy": "Retain model failures. Retry only transport failures with the same payload and seed. Reuse completed responses on resume.",
        "backend": "llama.cpp b12722 Vulkan, single RTX 4090, qwen14-di, -np 2 -c 8192 -ngl 99 --jinja --threads 4 -b 1024 -ub 256",
        "weights": SHARDS, "temperature": 0.35, "top_p": 0.95, "max_tokens": 256,
        "schedule_sha256": digest(canonical(jobs).encode()),
        "inputs": {k: digest((root / k).read_bytes()) for k in (
            "registry/tasks.jsonl", "analysis/scale_control/jobs.jsonl", "tools/model_run.py",
            "tools/provider.py", "tools/measurements.py", "physics/broker.py")},
    }
    protocol_path = out / "protocol.json"
    if protocol_path.exists():
        old = json.loads(protocol_path.read_bytes())
        old.pop("recorded_utc")
        assert canonical(old) == canonical(manifest)
    else:
        save(protocol_path, dict(manifest, recorded_utc=datetime.now(timezone.utc).isoformat()))
    save(out / "jobs.json", jobs)

    def recorded_query(row, messages, output_schema, rng, turn):
        path = raw / f"{row['run']}-{row.get('fork') or 'core'}-{turn}.json.gz"
        model_turn = "rescue" if turn == "fork" else turn
        seed = actor.seed(dict(row, repeat=row["repeat"] + 2), model_turn)
        identity = digest(canonical([messages, output_schema, seed]).encode())
        if path.is_file():
            archive = actor.load(path)
            assert archive["request_id"] == identity
            return archive["result"]
        result = provider.query("S14", messages, output_schema, seed, 256)
        if result["status"] == "infrastructure_failure":
            save(raw / f"{path.stem}.error-{time.time_ns()}.gz", result)
            raise RuntimeError("Transport error " + path.name)
        save(path, {"request_id": identity, "result": result})
        return result

    actor.recorded_query = recorded_query

    def run(row):
        destination = raw / (row["run"] + ".json.gz")
        if destination.exists():
            assert actor.load(destination)["schedule"] == row
            return
        core = actor.core(row)
        parent = core.copy()
        contaminated = core["physical_probes"] > 0
        if contaminated:
            parent.update(prefix=core["attempts"][0]["request"]["messages"], decision=None,
                          history=core["history"][:1], physical_probes=0)
            parent["checkpoint_hash"] = digest(canonical(parent["prefix"]).encode())
        response = {"schedule": row, "core": core, "pretest_reset": contaminated}
        for fork in ("R1", "R2"):
            response[fork] = actor.rescue(dict(row, fork=fork), parent)
        save(destination, response)

    print("Running", len(jobs), "schedules", flush=True)
    with ThreadPoolExecutor(args.workers) as pool:
        futures = {pool.submit(run, r): r for r in jobs}
        for number, task in enumerate(as_completed(futures), 1):
            task.result()
            if number % 5 == 0 or number == 1:
                print(datetime.now(timezone.utc).isoformat(), number, "completed", flush=True)


if __name__ == "__main__":
    main()
