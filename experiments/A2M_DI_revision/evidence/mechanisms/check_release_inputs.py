"""Trace all original-study file reads and compare their bytes to each distributed ZIP."""
import argparse
import os
import sys
import tempfile
from pathlib import Path
from zipfile import ZipFile

import audit_mechanisms as audit


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--original", type=Path, default=audit.HERE.parents[2]/"A2M_DI")
    p.add_argument("--out", type=Path, default=audit.HERE)
    p.add_argument("--replay", action="store_true", help="Extract each ZIP's input subset in isolation and compare all four outputs.")
    args = p.parse_args()
    root = args.original.resolve()
    out = args.out.resolve()
    if out == root or root in out.parents:
        p.error("Output must be outside the original study.")
    out.mkdir(parents=True, exist_ok=True)
    reads = set()
    # All study input I/O in audit_mechanisms uses pathlib, which supplies absolute paths here.
    def hook(event, values):
        if event == "open" and isinstance(values[0],str) and values[0].startswith(str(root)+os.sep):
            reads.add(Path(values[0]).relative_to(root).as_posix())
    sys.addaudithook(hook)
    with tempfile.TemporaryDirectory() as tmp:
        capture = Path(tmp)
        audit.write_table(capture/"mechanism_map.csv",audit.mechanism_rows(root))
        audit.write_table(capture/"mechanism_effects.csv",audit.effects(root))
        audit.judges(root,capture)
        output_hashes = {p.name:audit.filehash(p) for p in capture.iterdir()}
    sources = sorted(reads)
    assert len(sources) >= 3000
    hashes = {name: audit.filehash(root/name) for name in sources}
    rows = []
    report = {"scope":"All unique original-study file reads made by the three audit routines in a successful run.",
              "input_count":len(hashes), "archives": {}}
    for path in sorted((root/"analysis/release").glob("A2M_DI_*.zip")):
        status = {}
        with ZipFile(path) as archive:
            members = set(archive.namelist())
            for name, expected in hashes.items():
                member = "A2M_DI/"+name
                status[name] = ("missing" if member not in members else
                                "identical" if audit.digest(archive.read(member))==expected else "different")
        missing = [n for n,s in status.items() if s == "missing"]
        different = [n for n,s in status.items() if s == "different"]
        report["archives"][path.name] = {"present_identical":len(status)-len(missing)-len(different),
                                          "missing":missing,"different":different}
        if args.replay:
            if missing or different:
                raise RuntimeError(f"Incomplete copy in {path.name}")
            with tempfile.TemporaryDirectory() as tmp, ZipFile(path) as archive:
                temp = Path(tmp)
                for name in sources:
                    archive.extract("A2M_DI/"+name,temp)
                isolated = temp/"A2M_DI"
                audit.write_table(temp/"mechanism_map.csv",audit.mechanism_rows(isolated))
                audit.write_table(temp/"mechanism_effects.csv",audit.effects(isolated))
                audit.judges(isolated,temp)
                replay_hashes = {n:audit.filehash(temp/n) for n in output_hashes}
                assert output_hashes == replay_hashes
            report["archives"][path.name]["isolated_replay_sha256"] = replay_hashes
        rows.append(status)
    assert len(rows) == 2
    audit.write_table(out/"release_inputs.csv", [
        {"source_path":n,"sha256":hashes[n],"benchmark_zip":rows[0][n],"reproduction_zip":rows[1][n]} for n in sources])
    audit.save(out/"release_inputs.json",report)
    print("Inputs",len(sources))
    for name, counts in report["archives"].items():
        print(name,counts["present_identical"],"identical,",len(counts["missing"]),"missing,",len(counts["different"]),"different")


if __name__=="__main__":
    main()
