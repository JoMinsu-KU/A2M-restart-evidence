"""Independently check AAS files and decode archived pneumatic challenge traces."""
import argparse
from collections import Counter
from hashlib import sha256
from importlib.util import find_spec
import json
import math
from pathlib import Path
import subprocess
import sys

from jsonschema import Draft201909Validator

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
from control.reconfig_aas import CONFIGS
from control.reconfig_challenge import proof_environment
from tools.build_reconfig_aas import OUTPUT as AAS_DIR, SCHEMA_DIGEST, SCHEMA_FILE
from tools.compare_meters import save_json

OUTPUT = PROJECT / "evidence/reconfiguration/challenge"
CHECKERS = {
    "idta": ("aas_test_engines", "aas-generator-validator", """
from aas_test_engines.file import check_json_file
from importlib.metadata import version
import json,sys
report={}
for path in sys.argv[1:]:
    with open(path, 'rb') as stream:
        r=check_json_file(stream, version='3.0')
    if not r.ok() or r.level.value != 0: raise ValueError(r.to_dict())
    report[path] = r.to_dict()
print(json.dumps(dict(version=version('aas-test-engines'), results=report)))
"""),
    "basyx": ("basyx", "aasProject", """
from basyx.aas.adapter.json import read_aas_json_file
from importlib.metadata import version
import json,sys
report={path:len(read_aas_json_file(path, failsafe=False)) for path in sys.argv[1:]}
print(json.dumps(dict(version=version('basyx-python-sdk'), results=report)))
"""),
}


def checker(executable, name, files):
    package, conda_name, code = CHECKERS[name]
    if not executable:
        if find_spec(package):
            executable = sys.executable
        else:
            candidates = [Path(sys.base_prefix) / "envs", Path.home() / "anaconda3/envs"]
            executable = next((p / conda_name / "python.exe" for p in candidates
                               if (p / conda_name / "python.exe").is_file()), None)
    if not executable:
        raise ValueError(f"Specify --{name}-python with an interpreter containing {package}")
    output = subprocess.run([str(executable), "-c", code, *map(str, files)], check=True,
                            stdout=subprocess.PIPE, text=True, encoding="utf-8")
    return json.loads(output.stdout)


def decoded(samples):
    """Independent check at 20 Hz including all five settled values of each pulse slot."""
    if len(samples) != 40:
        raise ValueError("Incomplete recorder grid")
    for index, observation in enumerate(samples):
        t, y = observation["t_s"], observation["flow_nl_min"]
        if t != (95 + index) / 20 or type(y) not in (float, int) or not math.isfinite(y) or y < 0:
            raise ValueError("Invalid recorder time or flow")
    symbols = []
    for start in (5, 15, 25, 35):
        readings = [row["flow_nl_min"] for row in samples[start:start + 5]]
        symbols.append("0" if all(y < 5 for y in readings) else
                       "1" if all(y > 25 for y in readings) else "?")
    return "".join(symbols)


def reference_audit(env):
    """Resolve typed paths independently of the project AAS lookup."""
    index = {item["id"]: item for group in ("assetAdministrationShells", "submodels", "conceptDescriptions")
             for item in env[group]}
    refs = 0

    def walk(node):
        nonlocal refs
        if isinstance(node, list):
            for child in node:
                walk(child)
        elif isinstance(node, dict):
            if node.get("type") == "ModelReference":
                first, *remainder = node["keys"]
                target = index[first["value"]]
                if target["modelType"] != first["type"]:
                    raise ValueError("Mismatched AAS root reference type")
                for key in remainder:
                    children = target.get("submodelElements", target.get("value", []))
                    target, = [child for child in children if child["idShort"] == key["value"]]
                    if target["modelType"] != key["type"]:
                        raise ValueError("Mismatched AAS path type")
                refs += 1
            else:
                for value in node.values():
                    walk(value)

    walk(env)
    return refs


def replay(records, specs):
    """Score archived decisions from private wiring and independently verified observations."""
    methods = ("kg_record_only", "kg_witness", "a2m_witness")
    index = {}
    for record in records:
        key = (record["id"], record["method"])
        if key in index:
            raise ValueError("Duplicated method/case")
        index[key] = record["result"]
    if set(index) != {(s["id"], m) for s in specs for m in methods}:
        raise ValueError("Unpaired trial archive")
    counts = {m: Counter() for m in methods}
    for spec in specs:
        case_id, coil, jammed = spec["id"], spec["connected_coil"], spec["cause"] == "stuck"
        graph = index[case_id, "kg_witness"]
        if index[case_id, "a2m_witness"] != graph:
            raise ValueError("Execution/graph outputs differ in this fixed protocol")
        for method in methods:
            result, metrics = index[case_id, method], counts[method]
            metrics["cases"] += 1
            metrics["unwitnessed_acceptances"] += result["decision"] == "accept_record"
            metrics["wrong_wiring_claims"] += result["selected"] not in (None, coil)
            metrics["responsive_endpoint_identified"] += not jammed and result["selected"] == coil
            metrics["jammed_holds"] += jammed and result["selected"] is None
            observed = []
            for trial in result["tests"]:
                rec = trial["receipt"]
                raw = rec["samples"]
                if trial["requested"] != spec["pattern"] or rec["sensor_serial"] != "QA-27" or rec["unit"] != "NL/min":
                    raise ValueError("Mismatched requested pulse or physical recorder")
                if sha256(json.dumps(raw, sort_keys=True).encode()).hexdigest() != rec["trace_sha256"]:
                    raise ValueError("Stored observation digest mismatch")
                code = decoded(raw)
                if code != trial["observed"]:
                    raise ValueError("Observation disagrees with saved pulse decoding")
                if code == spec["pattern"]:
                    observed.append(trial["candidate"])
                metrics["flow_traces"] += 1
            if method == "kg_record_only":
                if result["selected"] != result["declared"] or result["tests"]:
                    raise ValueError("Record-only baseline accessed a physical witness")
            else:
                expected = None if jammed else coil
                decision = ("hold_no_physical_witness" if jammed else "verified_declared"
                            if coil == result["declared"] else "hold_reconcile_wiring")
                if (observed != ([] if jammed else [coil]) or result["selected"] != expected
                        or result["decision"] != decision):
                    raise ValueError("Disposition unsupported by physical flow or fixture ground truth")
    return {name: dict(value) for name, value in counts.items()}


def verify(idta_python=None, basyx_python=None):
    if sha256(SCHEMA_FILE.read_bytes()).hexdigest() != SCHEMA_DIGEST:
        raise ValueError("Unrecognized IDTA JSON schema")
    validator = Draft201909Validator(json.loads(SCHEMA_FILE.read_bytes()))
    files = [*(AAS_DIR / f"{config}.json" for config in CONFIGS), OUTPUT / "challenge-aas.json"]
    idta = checker(idta_python, "idta", files)
    basyx = checker(basyx_python, "basyx", files)
    reports = {}
    for file in files:
        raw = file.read_bytes()
        env = json.loads(raw)
        validator.validate(env)
        identifiables = sum(len(env[k]) for k in ("assetAdministrationShells", "submodels", "conceptDescriptions"))
        if basyx["results"][str(file)] != identifiables:
            raise ValueError("BaSyx strict import did not preserve every identifiable")
        reports[file.name] = {"file_sha256": sha256(raw).hexdigest(), "idta_schema": "passed",
                              "typed_model_references_resolved": reference_audit(env),
                              "basyx_strict_import_identifiables": identifiables,
                              "idta_test_engine": idta["results"][str(file)]}
    env = json.loads(files[-1].read_bytes())
    if env != proof_environment():
        raise ValueError("Saved challenge AAS differs from the stand's public export")
    protocol = json.loads((OUTPUT / "protocol.json").read_bytes())
    if sha256(json.dumps(env, sort_keys=True).encode()).hexdigest() != protocol["public_aas_sha256"]:
        raise ValueError("Public AAS input does not match archived protocol")
    specs = protocol["cases"]
    results = replay(json.loads((OUTPUT / "paired-trials.json").read_bytes()), specs)
    return {"scope": "Offline simulated commissioning. IDTA 3.0 test engine supported constraints, strict SDK import, typed-reference resolution and independent decoding/scoring of archived traces.",
            "aas_schema_sha256": SCHEMA_DIGEST, "idta_test_engines_version": idta["version"],
            "basyx_python_sdk_version": basyx["version"], "files": reports,
            "common_public_aas_sha256": protocol["public_aas_sha256"], "private_fixture_count": len(specs),
            "paired_observation_audit": results}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--idta-python", type=Path)
    parser.add_argument("--basyx-python", type=Path)
    args = parser.parse_args()
    report = verify(args.idta_python, args.basyx_python)
    save_json(OUTPUT / "validation.json", report)
    print(json.dumps(report["paired_observation_audit"]))
