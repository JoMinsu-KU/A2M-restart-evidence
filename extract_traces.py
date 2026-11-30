"""Extract the three registry-selected pairs, verifying their original operating traces."""
import argparse
import csv
import gzip
import hashlib
import json
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("physics", type=Path, help="Path to the original A2M_DI/physics folder")
    args = parser.parse_args()
    root = args.physics
    pairs = json.loads((root / "figures/paired_interventions.sources.json").read_bytes())
    measurements = {}
    for family, pair in pairs.items():
        traces = []
        for row in pair:
            task = row["task"]
            filename = task + ".json"
            observed = root / "observations/id" / filename
            public = json.loads(observed.read_bytes())
            label = json.loads((root / "private/labels/id" / filename).read_bytes())
            packed = (root / label["raw_relative"]).read_bytes()
            sha = hashlib.sha256(packed).hexdigest()
            if sha != row["detached_sha256"] or sha != label["physical_source_sha256"]:
                raise ValueError("Detached operating record differs for " + task)
            detached = json.loads(gzip.decompress(packed))
            col = detached["field"].index("coupon_mm" if family == "F3" else "target_lpm")
            ref = public["probe"].get("reference_position_mm", 0.)
            traces.append(dict(task=task, variant=row["variant"],
                               observation_sha256=hashlib.sha256(observed.read_bytes()).hexdigest(),
                               detached_path=label["raw_relative"], detached_sha256=sha,
                               threshold=label["threshold"], probe_reference=ref,
                               installed=public["passive"]["observations"]+public["fresh_core"]["observations"],
                               probe=[[t, v-ref] for t, v in public["probe"]["observations"]],
                               operation=[[r[1], r[col]] for r in detached["rows"] if 500<=r[0]<=575]))
        if traces[0]["installed"] != traces[1]["installed"]:
            raise ValueError("Passive pair differs in " + family)
        measurements[family] = traces
    dest = Path(__file__).resolve().parent / "data" / "plant_measurements.json"
    dest.write_text(json.dumps(measurements,separators=(",",":"))+"\n",encoding="utf-8")
    scores = root.parent / "analysis/main_rescue/scores.jsonl"
    groups = {f"R{i}":[] for i in range(4)}
    for r in map(json.loads,scores.read_bytes().splitlines()):
        if r["variant"] in ("V2","V3"):
            groups[r["fork"]].append(r)
    with dest.with_name("changed_scores.csv").open("w",encoding="utf-8",newline="") as output:
        writer = csv.writer(output)
        writer.writerow(("arm","resolved","correct","qualified","scores_file_sha256"))
        score_sha = hashlib.sha256(scores.read_bytes()).hexdigest()
        for arm,rows in groups.items():
            if len(rows)!=960 or any(not r["resolvable"] or r["dcr"]=="U" or r["qdec"] is None for r in rows):
                raise ValueError("Unknown or missing score in " + arm)
            writer.writerow((arm,len(rows),sum(r["dcr"]=="P" for r in rows),sum(r["qdec"] for r in rows),score_sha))


if __name__=="__main__":
    main()
