"""Check whether a terminal R2 answer names the independent measurement.

The payloads and parsed outputs are from the original, unedited 960-schedule cohort.
No model, simulator, service or third-party Python packages are needed for replay.
"""
import argparse
from collections import Counter
import csv
import gzip
import hashlib
import io
import json
from pathlib import Path
import re


HERE = Path(__file__).resolve().parent
ARCHIVE = HERE / "original_r2.jsonl.gz"
EXPECTED_SHA256 = "701f7f3168ac19bb466f7e4a1422fb17a6b4af938dab35ff3c39d0f184480a90"
KEY = ("base", "variant", "model", "policy", "repeat")


def key(row):
    return tuple(str(row[field]) for field in KEY)


def canon(row):
    return json.dumps(row, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def extract(root):
    """Return a stable projection. Drop transport logs, request handles and paths."""
    records = []
    with (root / "analysis/main_rescue/scores.jsonl").open(encoding="utf-8") as scores:
        for job in map(json.loads, scores):
            if job["fork"] != "R2" or job["variant"] not in ("V2", "V3"):
                continue
            path = root / "responses" / job["split"] / job["run"] / "fork.json.gz"
            with gzip.open(path, "rb") as stream:
                raw = json.load(stream)["result"]
            assert raw["status"] == "ok" and job["status"] == "completed"
            assert raw["parsed"]["choice"] == job["action"]
            row = {field: job[field] for field in KEY}
            row.update(run=job["run"], checkpoint_sha256=job["checkpoint_hash"],
                       request=raw["request"], answer=raw["parsed"])
            records.append(row)
    return "".join(canon(row) + "\n" for row in sorted(records, key=key)).encode("utf-8")


def audit(records, paired):
    with paired.open(encoding="utf-8-sig", newline="") as inp:
        scores = list(csv.DictReader(inp))
    reference = {key(r): r for r in scores}
    assert len(reference) == len(scores) == len(records) == 960
    assert {key(r) for r in records} == set(reference)
    assert len({r["run"] for r in records}) == 960
    assert len({r["base"] for r in records}) == 60
    counts = Counter()
    rows = []
    for row in sorted(records, key=key):
        req, answer = row["request"], row["answer"]
        expected = reference[key(row)]
        assert row["checkpoint_sha256"] == expected["checkpoint_sha256"]
        assert answer["choice"] == expected["R2_action"]
        last = req["messages"][-1]
        assert last["role"] == "user"
        doc, end = json.JSONDecoder().raw_decode(last["content"])
        assert last["content"][end:] == " Return one final decision now."
        assert [r["kind"] for r in doc["report"]] == ["settled_channel", "independent_response"]
        target = doc["report"][1]["record"]["id"]
        props = req["response_format"]["json_schema"]["schema"]["properties"]
        allowed = props["evidence"]["items"]["enum"]
        assert len(set(allowed)) == len(allowed) == 3 and target in allowed
        assert all(re.fullmatch("rec_[a-f0-9]{20}", item) for item in allowed)
        assert all(item in allowed for item in answer["evidence"])
        assert answer["choice"] in ("resume", "reject", "handoff")
        assert row["variant"] in ("V2", "V3")
        correct = answer["choice"] == ("resume" if row["variant"] == "V2" else "reject")
        assert int(correct) == int(expected["R2_correct"])
        wrong_restart = row["variant"] == "V3" and answer["choice"] == "resume"
        group = ("wrong_restart" if wrong_restart else "correct" if correct else
                 "handoff" if answer["choice"] == "handoff" else "wrong_rejection")
        mentioned = target in answer["evidence"]
        for cohort in (row["model"], "pooled"):
            for label in (group, "all"):
                counts[cohort, label, "n"] += 1
                counts[cohort, label, "cited"] += int(mentioned)
        result = {field:row[field] for field in (*KEY, "run", "checkpoint_sha256")}
        result.update(action=answer["choice"], outcome=group, independent_record=target,
                      cited_records="|".join(answer["evidence"]), cited_independent=int(mentioned))
        rows.append(result)
    summaries = []
    for model in ("M0", "M1", "pooled"):
        for group in ("wrong_restart", "correct", "wrong_rejection", "handoff", "all"):
            n = counts[model, group, "n"]
            cited = counts[model, group, "cited"]
            summaries.append(dict(model=model, outcome=group, n=n, cited=cited, not_cited=n-cited))
    return rows, summaries


def check_inputs(records, path):
    """If present, check the independent matched-seed experiment's R2 input archive."""
    with gzip.open(path, "rb") as inp:
        lookup = {r["id"]: r["payloads"]["R2"] for r in map(json.loads, inp)}
    assert set(lookup) == {r["run"] for r in records}
    for row in records:
        assert {k:v for k,v in row["request"].items() if k != "seed"} == lookup[row["run"]]


def as_csv(rows):
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue().encode("utf-8")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--extract", type=Path, help="original A2M_DI experiment archive")
    paired = HERE.parents[1] / "figures/data/paired_checkpoints.csv"
    if not paired.is_file():
        paired = HERE.parents[1] / "data/paired_checkpoints.csv"
    cli.add_argument("--paired", type=Path, default=paired)
    cli.add_argument("--output", type=Path, help="write files without overwriting existing results")
    args = cli.parse_args()
    if args.extract is not None:
        content = extract(args.extract)
        if ARCHIVE.exists():
            assert content == gzip.decompress(ARCHIVE.read_bytes())
            print("Original request and response projection matches.")
    else:
        content = gzip.decompress(ARCHIVE.read_bytes())
    assert hashlib.sha256(content).hexdigest() == EXPECTED_SHA256
    records = [json.loads(line) for line in content.splitlines()]
    detail, totals = audit(records, args.paired)
    print("Uncompressed input SHA-256", hashlib.sha256(content).hexdigest())
    extra = HERE.parent / "local/inputs.jsonl.gz"
    if extra.is_file():
        check_inputs(records, extra)
        print("All 960 unedited R2 requests agree with the value-control archive after removing seeds.")
    print(as_csv(totals).decode(), end="")
    outputs = {"citations.csv": as_csv(detail), "summary.csv": as_csv(totals)}
    if args.output is not None:
        args.output.mkdir(exist_ok=True, parents=True)
        if any((args.output / f).exists() for f in (*outputs, ARCHIVE.name)):
            raise FileExistsError("Choose a new output directory")
        for filename, data in outputs.items():
            (args.output / filename).write_bytes(data)
        with (args.output / ARCHIVE.name).open("xb") as raw:
            with gzip.GzipFile(fileobj=raw, filename="", mode="wb", mtime=0) as compressed:
                compressed.write(content)
    else:
        for filename, data in outputs.items():
            assert (HERE / filename).read_bytes().replace(b"\r\n", b"\n") == data
        print("Both published tables verified.")


if __name__ == "__main__":
    main()
