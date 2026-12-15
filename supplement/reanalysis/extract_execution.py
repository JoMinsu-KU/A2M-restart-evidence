"""Extract only the V2/V3 operating receipts missing from the original public files."""
import argparse
import csv
import gzip
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent


def validate_receipt(root, score):
    run = score["run"]
    dispatch = root / "physics" / "dispatch"
    receipt = json.loads((dispatch / "receipts" / f"{run}.json").read_bytes())
    assert receipt["intent_id"] == run and receipt["action"] == score["action"]
    if score["action"] == "resume":
        assert receipt["status"] == "executed" and receipt["command_count"] == 1
        raw = (dispatch / "raw" / f"{run}.json.gz").read_bytes()
        assert hashlib.sha256(raw).hexdigest() == receipt["raw_sha256"]
        trace = json.loads(gzip.decompress(raw))
        fixture = score["family"] == "F3"
        channel = trace["field"].index("coupon_mm" if fixture else "target_lpm")
        window = [row[channel] for row in trace["rows"] if 525 < row[0] <= 575]
        assert len(window) == 50
        value = max(window) if fixture else min(window)
        assert abs(value - receipt["measurement"]) < 1e-6
        passed = value <= receipt["threshold"] if fixture else value >= receipt["threshold"]
        assert receipt["postcondition"] == passed == score["eligible"]
    else:
        assert score["action"] in ("reject", "handoff")
        assert receipt["status"] == "no_drive" and receipt["command_count"] == 0
        assert receipt["postcondition"] is None
        passed = True
    assert score["executed"] == passed
    if score["resolvable"]:
        assert score["qexec"] == int(score["qdec"] and passed)
    else:
        assert score["qdec"] is None and score["qexec"] is None
    return receipt


def extract(root, output):
    rows = []
    checked = {}
    for stage in ("main", "main_rescue"):
        source = root / "analysis" / stage / "scores.jsonl"
        total = 0
        for line in source.read_text(encoding="utf8").splitlines():
            score = json.loads(line)
            if stage == "main_rescue" and score["variant"] not in ("V2", "V3"):
                continue
            receipt = validate_receipt(root, score)
            total += 1
            if stage == "main":
                # All autonomous measurements and no-drive counts ship in outcomes/autonomous.csv.
                continue
            record = {k: score[k] for k in ("base", "variant", "model", "policy", "repeat", "fork")}
            record.update({k: receipt.get(k) for k in ("command_count", "measurement", "threshold", "unit")})
            record["qexec"] = score["qexec"]
            rows.append(record)
        checked[stage] = total
    assert checked == {"main": 5760, "main_rescue": 3840}
    rows.sort(key=lambda row: tuple(row.values())[:6])
    with output.open("w", encoding="utf8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    print("Verified against the raw simulator logs:", checked)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("original_study", type=Path, help="Path to the original A2M_DI directory")
    parser.add_argument("--output", type=Path, default=HERE / "fork_execution.csv")
    args = parser.parse_args()
    extract(args.original_study, args.output)
