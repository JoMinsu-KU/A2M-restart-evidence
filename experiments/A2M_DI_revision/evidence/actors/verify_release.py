"""Verify every compressed source member against the actor-audit manifest in one or more release ZIPs."""
import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path
import zipfile

HERE = Path(__file__).resolve().parent


def check(archive, manifest):
    with manifest.open(encoding="utf-8") as stream:
        expected = list(csv.DictReader(stream, delimiter="\t"))
    missing, mismatched = [], []
    with zipfile.ZipFile(archive) as bundle:
        names = set(bundle.namelist())
        for row in expected:
            member = "A2M_DI/" + row["path_relative_to_A2M_DI"]
            if member not in names:
                missing.append(member)
            elif sha256(bundle.read(member)).hexdigest() != row["sha256"]:
                mismatched.append(member)
    with archive.open("rb") as stream:
        raw_digest = sha256()
        for block in iter(lambda: stream.read(2**20), b""):
            raw_digest.update(block)
    return {"archive": archive.name, "archive_sha256":raw_digest.hexdigest(),
            "expected_members":len(expected),"byte_identical_members":len(expected)-len(missing)-len(mismatched),
            "missing_members":missing,"mismatched_members":mismatched}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archives", nargs="+", type=Path)
    parser.add_argument("--manifest", default=HERE/"source_sha256.tsv", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    checks = [check(path, args.manifest) for path in args.archives]
    logged = json.dumps(checks, indent=2)+"\n"
    if args.out:
        args.out.write_text(logged, encoding="utf-8")
    print(logged)
    if any(r["missing_members"] or r["mismatched_members"] for r in checks):
        raise SystemExit(1)
