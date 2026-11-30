"""Verify the supplied reviewer packet using a local raw ZIP and NumPy; no inference."""
import argparse
import csv
import gzip
import hashlib
import io
import json
import sys
import tempfile
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path
from zipfile import ZipFile

import numpy as np

HERE = Path(__file__).resolve().parent
RAW_HASH = "fd7e94bfd071ef030acf20445579844fd232e452aabce9d41c18ba241b55a56a"
STUDY = "A2M_DI/"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def canonical(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def file_hash(path):
    with path.open("rb") as src:
        return hashlib.file_digest(src, "sha256").hexdigest()


def verify_documents():
    index = HERE / "REVIEW_FILES.csv"
    with index.open(encoding="utf8", newline="") as inp:
        rows = list(csv.DictReader(inp))
    required = {"paper/manuscript.pdf", "evidence/provenance/run_index.csv", "verify_review.py",
                "evidence/actors/paired_checkpoints.csv", "evidence/mechanisms/judge_case.json"}
    names = {row["path"] for row in rows}
    require(required <= names and len(names)==len(rows), "Incomplete or duplicate review inventory")
    for row in rows:
        path = HERE / row["path"]
        require(path.is_file() and file_hash(path) == row["sha256"], f"Reviewer file mismatch: {path}")
    return len(rows)


def verify_attempts(z, registered):
    results = {}
    for stage, kind in (("main", "core"), ("main_rescue", "rescue")):
        planned = [r for r in registered if r["experiment"] == kind and r["split"] in ("id", "ood")]
        lock = json.loads(z.read(STUDY + f"protocols/{stage}.json"))
        lock_hash = digest(canonical(lock))
        require(digest(canonical(planned)) == lock["schedule"] and len(planned) == lock["jobs"], stage + " schedule")
        for rel, expected in lock["code_sha256"].items():
            require(digest(z.read(STUDY + rel)) == expected, stage + " frozen file " + rel)
        ledger = HERE / "evidence" / "provenance" / f"{stage}-attempts.jsonl"
        attempts = [json.loads(s) for s in ledger.read_bytes().splitlines()]
        require(all(a["protocol"] == lock_hash and a["finished"] >= a["started"] for a in attempts), stage + " attempt")
        by_id = defaultdict(list)
        for a in attempts:
            by_id[a["run"]].append(a)
        require({r["run"] for r in planned} == by_id.keys(), stage + " registered IDs")
        for r in planned:
            attempts_for_run = sorted(by_id[r["run"]], key=lambda a: a["finished"])
            statuses = [a["status"] for a in attempts_for_run]
            require(statuses.count("completed") == 1 and statuses[-1] == "completed", "Incomplete run " + r["run"])
            suffix = f"{r['split']}/{kind}/{r['policy']}/{r['model']}/{r['run']}.json.gz"
            z.getinfo(STUDY + "live/" + suffix)
            turn = "0" if kind == "core" else "fork"
            z.getinfo(STUDY + f"responses/{r['split']}/{r['run']}/{turn}.json.gz")
        results[stage] = dict(Counter(a["status"] for a in attempts))
    return results


def paired_estimates(rows):
    groups = defaultdict(dict)
    strata = defaultdict(set)
    for r in rows:
        if r["variant"] in ("V2", "V3"):
            key = (r["base"], r["task"], r["model"], r["policy"], r["repeat"])
            require(r["fork"] not in groups[key], "Duplicate arm")
            groups[key][r["fork"]] = r
            strata[r["family"], r["split"]].add(r["base"])
    require(len(groups) == 960 and len(strata) == 6, "Changed sample size")
    bybase = defaultdict(list)
    transitions = Counter()
    for key, arms in groups.items():
        require(set(arms) == {"R0","R1","R2","R3"}, "Missing continuation")
        vals = [arms[a]["dcr"] for a in ("R1","R2","R3")]
        require(set(vals) <= {"P","F"}, "Unknown primary outcome")
        x, y, t = [int(v=="P") for v in vals]
        require(arms["R1"]["qdec"] == 0 and arms["R2"]["qdec"] == y and arms["R3"]["qdec"] == t, "Qualification mismatch")
        bybase[key[0]].append([y-x, t-y]); transitions[x,y] += 1
    ordered = sorted(bybase)
    require(all(len(bybase[b])==16 for b in ordered), "Per-configuration denominator")
    means = np.array([np.sum(bybase[b], axis=0)/16 for b in ordered])
    gen = np.random.default_rng(20261125)
    draws = np.zeros((10000, 2))
    for cell, bases in sorted(strata.items()):
        indexes = [ordered.index(b) for b in sorted(bases)]
        require(len(indexes)==10, "Unbalanced stratum " + str(cell))
        sample = gen.choice(indexes, (10000,10))
        draws += means[sample].sum(axis=1)/60
    ci = np.percentile(draws, [1.25,98.75], axis=0)
    np.testing.assert_allclose(100*ci, [[2.291666666667,-1.770833333333],[7.708333333333,2.8125]], atol=1e-9)
    require([transitions[1,1],transitions[1,0],transitions[0,1],transitions[0,0]]==[278,188,236,258], "Transition counts")
    return {"configurations":len(bybase), "checkpoints":len(groups), "correct_correct":278,"correct_other":188,
            "other_correct":236,"other_other":258, "primary_pp":(100*means.mean(axis=0)).round(6).tolist(),
            "interval_97_5_pp_low_high":(100*ci).round(6).T.tolist()}


def verify_disclosures(z, registered, scratch):
    # The public witness function only accepts the actor's start packet and visible records.
    # Load the exact version from the supplied ZIP, independent of the working checkout.
    for name in ("native_contract.py", "policies.py"):
        (scratch / name).write_bytes(z.read(STUDY + "finite/" + name))
    sys.path.insert(0, str(scratch))
    from native_contract import limited_record, start_packet, witness

    def live(r):
        path = f"live/{r['split']}/{r['experiment']}/{r['policy']}/{r['model']}/{r['run']}.json.gz"
        return json.loads(gzip.decompress(z.read(STUDY + path)))

    @lru_cache(maxsize=480)
    def public(split, task):
        return json.loads(z.read(STUDY + f"physics/observations/{split}/{task}.json"))

    @lru_cache(maxsize=9)
    def restore_rows(split, family):
        audit = json.loads(z.read(STUDY + f"physics/audits/{split}_{family}_240_prefix0.json"))
        return {r["task"]:r["results"] for r in audit["traces"]}

    groups = defaultdict(dict)
    parents = {}
    for r in registered:
        if r["split"] not in ("id","ood") or r["variant"] not in ("V0","V1","V2","V3") or r["repeat"] not in (0,1):
            continue
        key = (r["task"],r["model"],r["policy"],r["repeat"])
        if r["experiment"] == "core":
            parents[key]=r
        elif r["experiment"] == "rescue":
            groups[key][r["fork"]] = r
    require(len(groups)==1920 and parents.keys()==groups.keys(), "Parent coverage")
    hashes = {}
    for key, arms in groups.items():
        parent = live(parents[key])
        require(parent["physical_probes"]==0, "Unexpected diagnostic history")
        common = parent["checkpoint_hash"]
        expected_hash = digest(canonical([parent["prefix"],parent["decision"],parent["history"],0]))
        require(expected_hash==common, "Checkpoint hash")
        require(set(arms)=={"R0","R1","R2","R3"}, "Branch count")
        previous = []
        for i, arm in enumerate(("R0","R1","R2","R3")):
            r = arms[arm]; row = live(r); split, task, family = r["split"],r["task"],r["family"]
            p = row["packet"]; report=p["report"]; obs=public(split,task)
            start = start_packet(obs, family)
            require(canonical(start)==canonical(parent["start"]) and row["checkpoint_hash"]==common, "Public prefix or parent mismatch")
            require(p["report_time"]==3.5 and report[:max(0,i-1)]==previous and len(report)==i, "Nested records")
            require(row["physical_probes"]==1 and digest(canonical(p))==row["visibility_hash"], "Physical or visibility hash")
            expected = []
            if i>=1: expected.append({"kind":"settled_channel","record":limited_record(obs["fork_fresh"]),"tool":"fresh_read"})
            if i>=2: expected.append({"kind":"independent_response","record":limited_record(obs["probe"]),"tool":start["allowed_tests"][0]})
            if i==3:
                visible = list(parent["history"])+[(v["tool"],v["record"]) for v in expected]
                expected.append({"kind":"public_interpretation","witness":witness(start,visible)})
            require(report==expected, "Packet differs from public reconstruction on "+r["run"])
            previous=report
            rest = restore_rows(split,family)[task][arm]
            require(row["restore"]==rest, "Restoration record mismatch")
            profile = "fit" if r["variant"] in ("V0","V2") else "miss"
            if family=="F3":
                loc=f"physics/private/{family}/{split}/hz240/{r['base']}/{profile}/{arm}.json.gz"
            else:
                loc=f"physics/private/{family}/{split}/{r['base']}/hz240/{r['variant'].lower()}/{arm}.json.gz"
            if loc not in hashes: hashes[loc]=digest(z.read(STUDY+loc))
            require(hashes[loc]==rest["raw_sha256"], "Physical trace mismatch")
    require(len(hashes)==800, "Distinct physical record count")
    return {"checkpoints":len(groups),"packets":4*len(groups),"public_witness_recomputations":len(groups),
            "physical_files_verified":len(hashes)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=HERE.parent/"A2M_DI_benchmark.zip")
    parser.add_argument("--all-files", action="store_true", help="Hash all indexed raw members as well.")
    args = parser.parse_args()
    require(file_hash(args.archive)==RAW_HASH, "Raw archive SHA-256 mismatch")
    results={"review_files_verified":verify_documents(),"raw_zip_sha256":RAW_HASH}
    with ZipFile(args.archive) as z, tempfile.TemporaryDirectory(prefix="a2m-check-") as tmp:
        registry = [json.loads(x) for x in z.read(STUDY+"registry/planned.jsonl").splitlines()]
        results["attempts"]=verify_attempts(z, registry)
        scores=[json.loads(x) for x in z.read(STUDY+"analysis/main_rescue/scores.jsonl").splitlines()]
        results["contrasts"]=paired_estimates(scores)
        results["disclosure_checks"]=verify_disclosures(z, registry, Path(tmp))
        if args.all_files:
            manifest = list(csv.DictReader(io.StringIO(z.read("RELEASE_FILES.csv").decode())))
            for f in manifest:
                require(digest(z.read(f["relative_path"]))==f["sha256"], "Raw checksum "+f["relative_path"])
            results["raw_indexed_files_hashed"]=len(manifest)
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
