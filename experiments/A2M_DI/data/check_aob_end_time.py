"""Independent, channel-specific verification against the native question, data, and reference."""
import argparse
from collections import Counter
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import subprocess

from aob_preflight import OUT, PIN, read, write


def audit(checkout):
    assert subprocess.check_output(["git", "-C", str(checkout), "rev-parse", "HEAD"], text=True).strip() == PIN
    src = checkout / "src/couchdb/scenarios_data"
    example = src / "scenario_3"
    manifest = read(example / "manifest.json")
    gold = read(example / "groundtruth.txt")
    reported = read(OUT / "native_examples/summary.json")["independent_answers"]["3"]
    time_of = datetime.fromisoformat
    allowed = [src / f for f in manifest["iot"]]
    records = [(f.relative_to(src).as_posix(), i, item) for f in allowed for i, item in enumerate(read(f))
               if item.get("asset_id") == gold["asset"]]
    channel = gold["sensor"]
    known = [(file, i, time_of(item["timestamp"]), item[channel]) for file, i, item in records if item.get(channel) is not None]
    references = [{"file": file, "zero_based_row": i, "observed_field_names": list(item)}
                  for file, i, item in records if time_of(item["timestamp"]) == time_of(gold["end"])]
    maximum = max(known, key=lambda u: u[2])
    boundary = time_of(gold["end"])
    fetched = [item["timestamp"] for _, _, item in records]
    future = [t for _, _, t, _ in known if t > boundary]
    mismatch = {name: {"reference": gold[name], "independent_answer": val}
                for name, val in reported.items() if val != gold[name]}
    judge = next(r for r in read(OUT / "native_examples/report/_aggregate.json")["results"] if r["scenario_id"] == "3")
    assert len(known) == gold["observations"] == reported["observations"] and len(mismatch) == 1 and "end" in mismatch
    assert maximum[2].isoformat() == reported["end"] and len(references)==1 and all(channel not in x["observed_field_names"] for x in references)
    assert sum(t == boundary for _, _, t, _ in known) == 0
    assert not judge["score"]["passed"] and [r["key"] for r in judge["score"]["details"]["details"] if not r["accepted"]] == ["answer.end"]
    audit = {"commit": PIN, "question_sha256": sha256((example / "question.txt").read_bytes()).hexdigest(),
             "native_question": "scenario_3", "public_channel": channel, "source_rows_for_asset": len(records),
             "rows_with_named_measurement": len(known), "unique_measured_timestamps": len({t for _, _, t, _ in known}),
             "nonmonotone_steps_in_source": sum(time_of(b) < time_of(a) for a,b in zip(fetched,fetched[1:])),
             "published_reference_end": gold["end"], "source_rows_at_reference_end": references,
             "reference_equals_last_raw_asset_row_timestamp": gold["end"] == records[-1][2]["timestamp"],
             "named_channel_present_at_reference_end": False, "channel_records_after_reference_end":len(future),
             "maximum_named_channel_sample": {"file": maximum[0], "zero_based_row": maximum[1], "timestamp": maximum[2].isoformat(), "value": maximum[3]},
             "unequal_output_fields":mismatch, "upstream_static_score":judge["score"]["score"],
             "upstream_accepted_fields":judge["score"]["details"]["accepted_value_matches"], "upstream_strict_pass":judge["score"]["passed"],
             "source_urls":{"question":f"https://github.com/IBM/AssetOpsBench/blob/{PIN}/src/couchdb/scenarios_data/scenario_3/question.txt",
                          "reference":f"https://github.com/IBM/AssetOpsBench/blob/{PIN}/src/couchdb/scenarios_data/scenario_3/groundtruth.txt",
                          "telemetry":f"https://github.com/IBM/AssetOpsBench/blob/{PIN}/src/couchdb/scenarios_data/shared/iot/chiller_6.json"},
             "scope":"one public demo under a fixed release; timestamp reference disagreement conditional on the question's named-channel condition; no benchmark-wide prevalence estimate"}
    write(OUT / "native_examples/time_reference_audit.json", audit)
    print({k:audit[k] for k in ("source_rows_for_asset","rows_with_named_measurement","channel_records_after_reference_end","upstream_accepted_fields")})


if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("checkout",type=Path);audit(p.parse_args().checkout)
