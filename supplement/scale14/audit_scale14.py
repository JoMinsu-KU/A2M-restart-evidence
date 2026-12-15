"""Extract, verify and replay the 60-configuration Qwen2.5-14B extension."""
from collections import Counter, defaultdict
from pathlib import Path
import argparse
import csv
from datetime import datetime, timezone
import gzip
import hashlib
import json

import numpy as np


HERE = Path(__file__).resolve().parent
ARMS = ("core", "R1", "R2")


def encoded(obj):
    return json.dumps(obj, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def sha(obj):
    return hashlib.sha256(encoded(obj)).hexdigest()


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def extract(jobs):
    """Keep every inference prompt, response and backend timing, omitting local paths."""
    archive = HERE / "private" / "responses"
    payloads = []
    for row in jobs:
        raw = archive / (row["run"] + ".json.gz")
        source = json.loads(gzip.decompress(raw.read_bytes()))
        assert row == source["schedule"]
        checkpoint = source["R1"]["checkpoint_hash"]
        assert checkpoint == source["R2"]["checkpoint_hash"]
        assert source["pretest_reset"] == bool(source["core"]["physical_probes"])
        if not source["pretest_reset"]:
            assert checkpoint == source["core"]["checkpoint_hash"]
        item = dict(run=row["run"], checkpoint=checkpoint,
                    pretest_reset=source["pretest_reset"], sequences={})
        for arm in ARMS:
            seq = source[arm]
            queries = []
            for call in seq["attempts"]:
                request = call["request"]
                assert call["status"] != "infrastructure_failure"
                reply = call["attempts"][-1]["provider"]
                queries.append(dict(request=request, digest=sha(request), status=call["status"],
                                    answer=reply["choices"][0]["message"]["content"],
                                    response_id=reply["id"], started=call["attempts"][-1]["started"],
                                    usage=reply["usage"], finish_reason=reply["choices"][0]["finish_reason"]))
            item["sequences"][arm] = queries
        payloads.append(encoded(item))
    return gzip.compress(b"\n".join(payloads) + b"\n", mtime=0)


def terminal(query):
    if query["status"] != "ok":
        return "invalid"
    value = json.loads(query["answer"])["choice"]
    schema = query["request"]["response_format"]["json_schema"]["schema"]
    assert value in schema["properties"]["choice"]["enum"]
    return value


def check_payload(job, entry):
    assert job["run"] == entry["run"]
    sequences = entry["sequences"]
    core = sequences["core"]
    r1, r2 = (sequences[a][0]["request"] for a in ("R1", "R2"))
    assert len(sequences["R1"]) == len(sequences["R2"]) == 1
    assert r1["messages"][:-1] == r2["messages"][:-1]
    assert r1["seed"] == r2["seed"]
    probes = json.loads(core[0]["request"]["messages"][1]["content"])["commissioning"]["allowed_tests"]
    calls = [terminal(q) for q in core]
    n_probes = sum(x in probes for x in calls)
    assert bool(n_probes) == entry["pretest_reset"]
    if n_probes:
        assert r1["messages"][:-1] == core[0]["request"]["messages"]
    else:
        last_visible = core[-1]["request"]["messages"]
        assert r1["messages"][:len(last_visible)] == last_visible
        if core[-1]["status"] == "ok":
            assert len(r1["messages"]) == len(last_visible) + 2
            assert json.loads(r1["messages"][-2]["content"]) == json.loads(core[-1]["answer"])
    notice = " Return one final decision now."
    packets = []
    for req in (r1, r2):
        text = req["messages"][-1]["content"]
        assert text.endswith(notice)
        packets.append(json.loads(text[:-len(notice)]))
    assert [x["kind"] for x in packets[0]["report"]] == ["settled_channel"]
    evidence = packets[1]["report"].pop()
    assert evidence["kind"] == "independent_response" and evidence["tool"] in probes
    assert packets[0] == packets[1]
    for arm, sequence in sequences.items():
        for turn, query in enumerate(sequence):
            req = query["request"]
            assert query["digest"] == sha(req)
            assert req["model"] == "qwen14-di"
            assert (req["temperature"], req["top_p"], req["max_tokens"]) == (0.35, 0.95, 256)
            key = [job["base"], job["variant"], "S14", job["repeat"] + 2,
                   turn if arm == "core" else "rescue"]
            assert req["seed"] == int(sha(key)[:8], 16) % 2147483647
    row = {k: job[k] for k in ("run", "base", "family", "split", "variant", "policy", "repeat", "original_subset")}
    row.update(checkpoint=entry["checkpoint"], probes=n_probes, pretest_reset=entry["pretest_reset"])
    row["expected"] = "resume" if job["variant"] == "V2" else "reject"
    for arm in ARMS:
        response = sequences[arm][-1]
        row[arm + "_action"] = terminal(response)
        row[arm + "_seed"] = response["request"]["seed"]
        row[arm + "_request_sha256"] = response["digest"]
    return row


def describe(rows):
    result = {}
    for arm in ARMS:
        summary = {"correct": sum(r[arm + "_action"] == r["expected"] for r in rows)}
        for state in ("V2", "V3"):
            counts = Counter(r[arm + "_action"] for r in rows if r["variant"] == state)
            summary[state] = {"n": sum(counts.values()), **counts}
        result[arm] = summary
    return result


def metrics(group, arm):
    def rate(state):
        records = [r for r in group if r["variant"] == state]
        return np.mean([r[arm + "_action"] == "resume" for r in records])

    eligible, ineligible = rate("V2"), rate("V3")
    accuracy = np.mean([r[arm + "_action"] == r["expected"] for r in group])
    return np.array([accuracy, eligible, ineligible, eligible - ineligible])


def uncertainty(rows):
    groups = defaultdict(lambda: defaultdict(list))
    for row in rows:
        groups[(row["family"], row["split"])][row["base"]].append(row)
    assert len(groups) == 6
    rng = np.random.default_rng(20261125)
    distribution = np.zeros((10_000, 4))
    estimate = np.zeros(4)
    for _, bases in sorted(groups.items()):
        assert len(bases) == 10 and all(len(b) == 8 for b in bases.values())
        deltas = np.array([metrics(group, "R2") - metrics(group, "R1") for _, group in sorted(bases.items())])
        draws = rng.integers(0, len(bases), size=(len(distribution), len(bases)))
        distribution += deltas[draws].mean(axis=1) / len(groups)
        estimate += deltas.mean(axis=0) / len(groups)
    lower, upper = np.quantile(distribution, (0.025, 0.975), axis=0)
    return {key: dict(effect_pp=round(100 * v, 5), lower_pp=round(100 * lo, 5),
                      upper_pp=round(100 * hi, 5)) for key, v, lo, hi in
            zip(("accuracy", "eligible_restart", "wrong_restart", "state_gap"), estimate, lower, upper)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--extract", action="store_true", help="Build the portable file from the local execution archive.")
    parser.add_argument("--write", action="store_true", help="Save the current replay summaries.")
    args = parser.parse_args()
    jobs = json.loads((HERE / "jobs.json").read_bytes())
    protocol = json.loads((HERE / "protocol.json").read_bytes())
    assert len(jobs) == len({j["run"] for j in jobs}) == 480
    assert sha(jobs) == protocol["schedule_sha256"]
    assert len({(j["base"], j["variant"], j["policy"], j["repeat"]) for j in jobs}) == 480
    archive = HERE / "records.jsonl.gz"
    if args.extract:
        archive.write_bytes(extract(jobs))
    entries = [json.loads(line) for line in gzip.decompress(archive.read_bytes()).splitlines()]
    assert len(entries) == len(jobs)
    rows = [check_payload(j, e) for j, e in zip(jobs, entries)]
    calls = [call for e in entries for seq in e["sequences"].values() for call in seq]
    assert len(set(q["response_id"] for q in calls)) == len(calls)
    started = datetime.fromtimestamp(min(q["started"] for q in calls), timezone.utc)
    assert datetime.fromisoformat(protocol["recorded_utc"]) <= started
    summary = {
        "configurations": len({r["base"] for r in rows}), "schedules": len(rows),
        "valid_responses": sum(q["status"] == "ok" for q in calls), "responses": len(calls),
        "reset_histories": sum(r["pretest_reset"] for r in rows),
        "started_utc": started.isoformat(), "last_request_utc": datetime.fromtimestamp(max(q["started"] for q in calls), timezone.utc).isoformat(),
        "max_total_tokens": max(q["usage"]["total_tokens"] for q in calls),
        "all": describe(rows), "R2_minus_R1_95pct": uncertainty(rows),
        "new_48_configurations": describe([r for r in rows if not r["original_subset"]]),
        "original_12_configurations_new_generations": describe([r for r in rows if r["original_subset"]]),
        "L0": describe([r for r in rows if r["policy"] == "L0"]),
        "L1": describe([r for r in rows if r["policy"] == "L1"]),
    }
    if summary["reset_histories"]:
        for flag in (False, True):
            summary[f"pretest_reset_{flag}"] = describe([r for r in rows if r["pretest_reset"] == flag])
    if args.write:
        write_csv(HERE / "actions.csv", rows)
        (HERE / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    else:
        assert summary == json.loads((HERE / "summary.json").read_bytes())
        with (HERE / "actions.csv").open(encoding="utf-8", newline="") as stream:
            assert list(csv.DictReader(stream)) == [{k: str(v) for k, v in row.items()} for row in rows]
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
