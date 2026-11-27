"""Create a portable crosswalk from each planned run to its recorded decision and sources."""
import argparse
import csv
import json
from collections import Counter
from pathlib import Path
from zipfile import ZipFile


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("archive", type=Path)
    args.add_argument("output", type=Path)
    opts = args.parse_args()
    here = Path(__file__).resolve().parent
    with ZipFile(opts.archive) as z, opts.output.open("w", encoding="utf8", newline="") as out:
        def rows(member):
            return [json.loads(s) for s in z.read("A2M_DI/"+member).splitlines()]
        registry = {r["run"]:r for r in rows("registry/planned.jsonl")}
        writer = None
        for stage, kind in (("main","core"),("main_rescue","rescue")):
            attempts = Counter(json.loads(s)["run"] for s in (here/f"{stage}-attempts.jsonl").read_bytes().splitlines())
            filename = f"analysis/{stage}/scores.jsonl"
            for score in rows(filename):
                rid = score["run"]
                r = registry[rid]
                turn = "0" if kind=="core" else "fork"
                def path(s):
                    p = "A2M_DI/"+s
                    z.getinfo(p)
                    return p
                entry = {k:r[k] for k in ("run","order","base","task","family","split","variant","model","policy","repeat","fork")}
                entry.update(stage=stage,attempts=attempts[rid],status=score["status"],action=score["action"],
                             DCR=score["dcr"],QDR=score["qdec"],QER=score["qexec"],
                             checkpoint_sha256=score["checkpoint_hash"],
                             raw_model=path(f"responses/{r['split']}/{rid}/{turn}.json.gz"),
                             live=path(f"live/{r['split']}/{kind}/{r['policy']}/{r['model']}/{rid}.json.gz"),
                             observation=path(f"physics/observations/{r['split']}/{r['task']}.json"),
                             operating_label=path(f"physics/private/labels/{r['split']}/{r['task']}.json"),
                             command_receipt=path(f"physics/dispatch/receipts/{rid}.json"),
                             score_jsonl=path(filename))
                if writer is None:
                    writer = csv.DictWriter(out, fieldnames=list(entry))
                    writer.writeheader()
                writer.writerow(entry)


if __name__ == "__main__":
    main()
