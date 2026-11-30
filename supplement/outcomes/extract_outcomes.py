"""Build allowlisted tabular extracts from a complete experiment checkout."""
from __future__ import annotations
import argparse
import csv
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def select(row, keys):
    return {key: row[key] for key in keys.split()}


def save(folder, name, rows):
    rows = list(rows)
    with (folder / name).open("w", newline="", encoding="utf8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def export(root, output):
    output.mkdir(parents=True, exist_ok=True)
    study = root / "A2M_DI"
    data = study / "data"
    revision = root / "A2M_DI_revision/evidence"
    gpt = root / "A2M_DI_gpt12"
    actor = {r["run"]: r for r in read_csv(revision / "actors/autonomous_index.csv")}
    autonomous = []
    for line in (study / "analysis/main/scores.jsonl").read_text(encoding="utf8").splitlines():
        r = json.loads(line)
        index = actor[r["run"]]
        receipt = read_json(study / "physics/dispatch/receipts" / (r["run"] + ".json"))
        assert index["terminal"] == r["action"] == receipt["action"]
        assert r["checkpoint_hash"] == index["checkpoint_sha256"]
        row = select(r, "run base task family split variant model policy repeat checkpoint_hash status eligible resolvable action probe_count qdec")
        row.update(select(index, "independent_permitted finite_cost"))
        row.update(command_count=receipt["command_count"], postcondition=receipt.get("postcondition"),
                   target_value=receipt.get("measurement"), threshold=receipt.get("threshold"), unit=receipt.get("unit"))
        autonomous.append(row)
    assert len(autonomous) == len(actor) == 5760
    save(output, "autonomous.csv", autonomous)

    execute = {r["run"]: r for r in read_csv(gpt / "execution/execution.csv")}
    gpt_rows = []
    for r in read_csv(gpt / "analysis/episodes.csv"):
        cmd = execute[r["run"]]
        assert cmd["task"] == r["task"] and cmd["policy"] == r["policy"]
        row = select(r, "run base task family split variant policy status expected action first_choice independent_received probe_count evidence_qualified")
        row.update(select(cmd, "command_count postcondition target_measurement unit threshold operating_samples"))
        gpt_rows.append(row)
    save(output, "gpt12.csv", gpt_rows)

    judge_keys = "run judge judge_family actor stage task variant family action upstream_class reference reference_value conflict_kind trajectory_chars assessment_sha256"
    save(output, "judge.csv", (select(r, judge_keys) for r in read_csv(revision / "mechanisms/judge_join.csv")))

    tasks = read_json(data / "eol/tasks.json")
    truth = read_json(data / "eol/private_reference.json")
    lookup = read_json(data / "eol/server_records.json")
    lineage = read_json(data / "eol/lineage.json")
    reqs = []
    for t in tasks:
        ref = truth[t["task_id"]]
        reqs.append(dict(task=t["task_id"], base=t["base_id"], source_acquisition=ref["target"],
                         variant=ref["mode"], expected_accept=ref["accept"],
                         **t["required"], ordered_candidates="|".join(t["record_handles"])))
    save(output, "factory_tasks.csv", reqs)
    fields = "asset scope sensor configuration metric unit source_ref phase start end value"
    observations = []
    raw = []
    for record_id, record in sorted(lookup.items()):
        lin = lineage[record_id]
        observations.append(dict(record_id=record_id, source_acquisition=lin["acquisition"],
                                 plc_phase=lin["phase"], plc_begin=lin["plc_before"][0], plc_end=lin["plc_after"][0],
                                 **select(record, fields)))
        for channel, samples in (("pressure",record["samples"]), ("current",record["current_samples"])):
            for timestamp, value in samples:
                raw.append(dict(record_id=record_id, signal=channel, timestamp=timestamp, value=value))
    save(output, "factory_records.csv", observations)
    save(output, "factory_samples.csv", raw)

    runs = []
    for label, source in (("autonomous", "eol_agents"),("supplied_observations","eol_control")):
        runs_dir = data / source / "runs"
        for r in read_json(data / source / "scores.json"):
            run = read_json(runs_dir / r["engine"] / r["arm"] / (r["task"] + ".json"))
            if label == "autonomous":
                assert not r["error"]
                opened = list(run["observed_handles"])
                assert len(opened) == r["observed"]
                provided = []
                qualified = r["qualified"]
            else:
                opened = []
                provided = run["forced_read_ids"]
                assert r["control_decision"] == run["terminal"]
                assert len(provided) == r["observations_externally_sent"] and r["agent_selected_reads"] == 0
                qualified = r["outcome"]
            runs.append(dict(condition=label, engine=r["engine"], presentation=r["arm"], task=r["task"], base=r["base"],
                             terminal=run["terminal"], opened="|".join(opened), provided="|".join(provided),
                             qualified=qualified))
    save(output, "factory_episodes.csv",runs)


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="Directory containing the three study trees")
    parser.add_argument("--output", type=Path, default=HERE)
    args=parser.parse_args()
    export(args.root, args.output)
