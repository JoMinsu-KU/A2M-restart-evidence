"""Prepare and independently re-parse the v2 time holdout. No model calls."""

import argparse
from collections import Counter
import csv
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from statistics import mean
import sys
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
TWIN = HERE.parents[1] / "diecast_twin"
sys.path.insert(0, str(TWIN))
from tools import build_bridge_real as old

OUT = HERE / "eol"
SOURCES = HERE / "sources"
INDEX_URL = "https://data.mendeley.com/public-api/datasets/ypzswhhzh9/files"
INDEX_QUERY = {"folder_id":"45db9ad8-eb1f-4ec7-8523-414ff9878990","version":2,"$start":0,"$limit":1000}

def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")

def read(path):
    return json.loads(path.read_bytes())

def digest(data):
    return sha256(data).hexdigest()

def order(namespace, *fields):
    return digest("|".join(["20261125", namespace, *fields]).encode())

def acquire():
    import requests
    SOURCES.mkdir(parents=True, exist_ok=True)
    for filename, url in [("eol-v2.zip", old.ARCHIVE_URL), ("eol-v2-snapshot.json", old.METADATA_URL)]:
        target = SOURCES / filename
        if not target.exists():
            response = requests.get(url, timeout=180)
            response.raise_for_status()
            temp = target.with_suffix(".part")
            temp.write_bytes(response.content)
            temp.replace(target)
    response = requests.get(INDEX_URL, params=INDEX_QUERY, timeout=45)
    response.raise_for_status()
    index = {f["filename"]: {"sha256": f["content_details"]["sha256_hash"],"size": f["size"],"id":f["id"]} for f in response.json()}
    if len(index) != 468:
        raise ValueError("Published CSV inventory differs from version used to define this split")
    write(SOURCES / "published_csv_index.json", index)

def make():
    legacy = read(TWIN / "evidence/bridge/real/manifest.json")
    dev = {c["acquisition"] for c in legacy["per_candidate"].values()}
    repo = read(SOURCES / "published_csv_index.json")
    proto_hash = digest((HERE / "holdout_protocol.json").read_bytes())
    archive_path = SOURCES / "eol-v2.zip"
    with ZipFile(archive_path) as archive:
        files = old.source_index(archive)
        checked = {}
        for acq, roles in files.items():
            for member in roles.values():
                name = member.rsplit("/", 1)[-1]
                entry, raw = repo[name], archive.read(member)
                if len(raw) != entry["size"] or digest(raw) != entry["sha256"]:
                    raise ValueError("CSV failed repository checksum: " + name)
                checked[name] = entry["sha256"]
        assert set(checked) == set(repo)
        days = sorted({a[:8] for a in files})
        late = days[-2:]
        raw_targets = sorted((a for a in files if a[:8] in late and a not in dev), key=lambda a: order("target", a))
        refs = {a for a in files if a[:8] < late[0] and a not in dev}
        attempts, windows, excluded = [], {}, []
        for acq in sorted(set(raw_targets) | refs):
            if set(files[acq]) != {"pressure","plc","current"}:
                excluded.append({"id":acq,"reason":"no exact acquisition ID shared by all three published files"})
                continue
            try:
                windows[acq] = old.extract_windows(archive, files[acq], acq)
            except ValueError as exc:
                excluded.append({"id":acq,"reason":str(exc)})
        picked = []
        for acq in raw_targets:
            if len(picked) == 32: break
            phases = sorted(windows.get(acq,{}), key=lambda p: order("phase", acq, p))
            if len(phases) < 3:
                attempts.append({"id":acq,"status":"ineligible","reason":"fewer than three measured phases"})
                continue
            matched = next(((p, r) for p in phases for r in sorted(refs, key=lambda a: order("older",acq,a))
                            if p in windows.get(r,{})), None)
            if matched is None:
                attempts.append({"id":acq,"status":"ineligible","reason":"no unused historic same-phase observation"})
                continue
            p, ref = matched
            refs.remove(ref)
            other = [phase for phase in phases if phase != p]
            picked.append((acq, p, ref, other[:2]))
            attempts.append({"id":acq,"status":"admitted"})

    tasks, truth, records, lineage = [], {}, {}, {}
    for acq, phase, hist, others in picked:
        base = order("base", acq)[:20]
        good = windows[acq][phase]
        requirement = {**old.SIGNAL, "phase":phase,"start":good["start"],"end":good["end"],"source_ref":old.DOI}
        variants = {
            "valid":[(acq, phase), (acq, others[0])],
            "different_phase":[(acq,p) for p in others],
            "older_same_phase":[(hist,phase)],
            "unavailable":[]
        }
        for mode, items in variants.items():
            task_id = order("task", base, mode)[:20]
            candidates = []
            for source, p in items:
                obs = windows[source][p]
                rid = order("record",source,p)[:20]
                candidates.append(rid)
                records[rid] = {**old.SIGNAL, "source_ref":old.DOI,
                                **{k:obs[k] for k in ("phase","start","end","value","samples","current_samples")}}
                lineage[rid] = {"acquisition":source,"phase":p,"plc_before":obs["plc_before"],
                                "plc_after":obs["plc_after"],"source_members":files[source]}
            candidates.sort(key=lambda r:order("presentation",task_id,r))
            tasks.append({"task_id":task_id,"base_id":base,"required":requirement,"record_handles":candidates,
                          "tools":["read_record"],"fresh_read":"unavailable","diagnostic_test":"unavailable"})
            truth[task_id] = {"mode":mode,"target":acq,"phase":phase,"accept":mode=="valid"}
    assert not (dev & {v["acquisition"] for v in lineage.values()})
    assert len({r for _,_,r,_ in picked}) == len(picked)
    assert len({a for a,_,_,_ in picked}) == len(picked)
    assert len(truth) == 4*len(picked)
    tasks.sort(key=lambda t:order("schedule",t["task_id"]))
    write(OUT / "tasks.json", tasks)
    write(OUT / "server_records.json", records)
    write(OUT / "private_reference.json", truth)
    write(OUT / "lineage.json", lineage)
    write(OUT / "split.json", {"seed":20261125,"protocol_sha256":proto_hash,"source_doi":old.DOI,"license":"CC BY 4.0",
          "source_release":2,"csv_count":len(checked),"all_csv_checksums_matched":True,
          "archive_sha256":digest(archive_path.read_bytes()),"archive_bytes":archive_path.stat().st_size,
          "source_acquisitions_by_date":dict(sorted(Counter(a[:8] for a in files).items())),
          "target_dates":late,"old_acquisition_exclusion":sorted(dev),"ordered_target_candidates":raw_targets,
          "window_parser_exclusions":excluded,"attempts":attempts,"target_acquisitions":[p[0] for p in picked],
          "dedicated_historical_controls":[p[2] for p in picked],"new_base_count":len(picked),
          "task_count":len(tasks),"planned_model_rollouts":4*len(tasks),"planned_model_rollouts_observed":0,
          "source_index_sha256":digest((SOURCES/"published_csv_index.json").read_bytes()),
          "old_parser_sha256":digest((TWIN/"tools/build_bridge_real.py").read_bytes())})
    verify()

def verify():
    tasks, truth, records, lineage, split = [read(OUT / f) for f in (
        "tasks.json","private_reference.json","server_records.json","lineage.json","split.json")]
    assert {t["task_id"] for t in tasks} == set(truth)
    full, first, scored = 0, 0, []
    with ZipFile(SOURCES / "eol-v2.zip") as z:
        for rid, meta in lineage.items():
            row=records[rid]
            day=old.date_ms(meta["acquisition"])
            streams={}
            for role, member in meta["source_members"].items():
                with z.open(member) as f:
                    reader=csv.reader(StringIO(f.read().decode("utf-8-sig")),delimiter=";")
                    next(reader)
                    raw=[(day+old.clock_ms(t),v) for t,v in reader]
                streams[role]=raw
            lo,hi=round(row["start"]*1000),round(row["end"]*1000)
            plc=sorted(streams["plc"])
            assert [v for t,v in plc if t<=lo][-1]==row["phase"] and not any(lo<t<hi for t,_ in plc)
            for role, field in (("pressure","samples"),("current","current_samples")):
                samples=[[t/1000,float(v)] for t,v in sorted(streams[role]) if lo<=t<hi]
                assert samples==row[field]
            assert mean(x[1] for x in row["samples"]) == row["value"]
    for t in tasks:
        ref=truth[t["task_id"]]
        expectation=t["required"]
        ids=t["record_handles"]
        # Independent source classification using acquisition and PLC identity, not a task-mode tag.
        actual=[rid for rid in ids if lineage[rid]["acquisition"]==ref["target"] and lineage[rid]["phase"]==ref["phase"]]
        assert bool(actual)==ref["accept"]
        eligible=[rid for rid in ids if all(records[rid][k]==v for k,v in expectation.items())]
        assert set(actual)==set(eligible)
        first_result=bool(ids and ids[0] in eligible)
        full+=bool(eligible)==ref["accept"]
        first+=first_result==ref["accept"]
        scored.append({"task_id":t["task_id"],"valid_records":eligible,"exhaustive_accept":bool(eligible),"first_only_accept":first_result})
    write(OUT / "reference_decisions.json",scored)
    result={"independent_bases":split["new_base_count"],"derived_tasks":len(tasks),"unique_source_windows":len(records),
            "actual_pressure_samples":sum(len(r["samples"]) for r in records.values()),
            "actual_current_samples":sum(len(r["current_samples"]) for r in records.values()),
            "prior_acquisitions_intersect":0,"historical_controls_shared_across_new_bases":0,
            "exhaustive_contract_correct":full,"first_record_only_correct":first,"model_rollouts":0,
            "interpretation":"offline data/contract checks only; no model performance or physical restart label"}
    write(OUT / "verification.json",result)
    print(json.dumps(result))

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["fetch","build","verify"])
    {"fetch":acquire,"build":make,"verify":verify}[parser.parse_args().command]()
