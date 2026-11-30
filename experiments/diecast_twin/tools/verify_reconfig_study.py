"""Offline release check linking registered AAS, PhysX evidence, archived API decisions and films."""
import json
from hashlib import sha256
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.compare_meters import save_json
from tools.validate_reconfig_challenge import replay

OUT = ROOT/"evidence/reconfiguration"


def load(path):
    return json.loads((OUT/path).read_bytes())


def check():
    aas = load("challenge/validation.json")
    for name,record in aas["files"].items():
        folder = "challenge" if name=="challenge-aas.json" else "aas"
        if sha256((OUT/folder/name).read_bytes()).hexdigest()!=record["file_sha256"]:
            raise ValueError("AAS model changed after semantic validation")

    wiring = OUT/"challenge/physx"
    spec = load("challenge/physx/protocol.json")
    runs = load("challenge/physx/paired-trials.json")
    if (wiring/"challenge-aas.json").read_bytes()!=(OUT/"challenge/challenge-aas.json").read_bytes():
        raise ValueError("Native challenge controllers used a different public AAS")
    summary = replay(runs,spec["cases"])
    checked = 0
    files = set()
    for r in runs:
        f = json.loads((wiring/"private"/(r["id"]+".json")).read_bytes())
        for test in r["result"]["tests"]:
            target = "active" if f["connected_coil"]==test["candidate"] else "spare"
            descriptor = f["native_recordings"][test["requested"]][target]
            binary = (OUT/"physics"/descriptor["file"]).read_bytes()
            if sha256(binary).hexdigest()!=descriptor["sha256"]:
                raise ValueError("Changed native physical input")
            raw = json.loads(binary)["samples"]
            values = [{"t_s":x["t_s"],"flow_nl_min":x["aux_nl_min"]} for x in raw if 4.75<=x["t_s"]<6.75]
            if values!=test["receipt"]["samples"]:
                raise ValueError("MCP returned a trace different from the independently selected recorded branch")
            files.add(descriptor["file"])
            checked+=1
    native_trials = load("benchmark/physx-replay.json")
    for file,digest in native_trials["artifact_sha256"].items():
        if sha256((OUT/"physics"/file).read_bytes()).hexdigest()!=digest:
            raise ValueError("Changed recorded diagnostic trajectory")
    films = load("physics/videos/manifest.json")
    for name,entry in films.items():
        video = OUT/"physics/videos"/entry["video"]
        source = OUT/"physics"/entry["source"]
        if sha256(video.read_bytes()).hexdigest()!=entry["sha256"] or sha256(source.read_bytes()).hexdigest()!=entry["source_sha256"]:
            raise ValueError("Film differs from its verified acquisition")
    agents = load("native-agents/latest.json")
    loc = OUT/"native-agents"/agents["directory"]
    if any(not (loc/(method+"-audit.json")).is_file() for method in ("gnn","gpt")):
        raise ValueError("Missing audited native agent run")
    return {"independently_decoded_native_challenges":summary,"verified_native_flow_receipts":checked,
            "distinct_native_files_cited_in_challenge_tests":len(files),"native_policy_runs":len(native_trials["runs"]),
            "aas_files":len(aas["files"]),"verified_videos":len(films),"native_agent_run":agents["directory"],
            "native_agent_summary":agents["summary"],"ibm_missingness":load("assetopsbench/summary.json")["policies"]}


if __name__=="__main__":
    result = check()
    save_json(OUT/"release-audit.json",result)
    print("Verified",result["verified_native_flow_receipts"],"native flow receipts,",
          result["native_policy_runs"],"diagnostic comparisons and",result["verified_videos"],"films.")
