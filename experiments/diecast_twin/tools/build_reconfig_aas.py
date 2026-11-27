"""Build the four public snapshots, verify them offline, and record actual MCP calls."""
import hashlib
import json
from pathlib import Path
import sys

from jsonschema import Draft201909Validator

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
from control.reconfig_aas import CONFIGS, PROCESS, discover, environment
from control.reconfig_mcp import ReconfigTransport, digest
from process.reconfig_physics import simulate

OUTPUT = PROJECT / "evidence" / "reconfiguration" / "aas"
SCHEMA_FILE = OUTPUT / "idta-aas-schema.json"
SCHEMA_RELEASE = "IDTA-01001-3-0-1_schemasV3.0.9"
SCHEMA_URL = f"https://raw.githubusercontent.com/admin-shell-io/aas-specs-metamodel/{SCHEMA_RELEASE}/schemas/json/aas.json"
SCHEMA_DIGEST = "eb566d47316c99093805bf03545ca4d5439ec4568c218742b7640e39b1548349"


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + "\n", encoding="utf-8")


def build():
    schema_raw = SCHEMA_FILE.read_bytes()
    if hashlib.sha256(schema_raw).hexdigest() != SCHEMA_DIGEST:
        raise ValueError("Vendored official AAS 3.0 schema digest mismatch")
    schema = json.loads(schema_raw)
    validator = Draft201909Validator(schema)
    reports = {}
    for config in CONFIGS:
        env = environment(config)
        validator.validate(env)
        discovered = discover(env)
        file = OUTPUT / (config + ".json")
        write(file, env)
        # The smoke case deliberately keeps the retired, electrically live device closed.
        with ReconfigTransport(file, config, simulate("stuck", spare_phase=0)) as mcp:
            process = mcp.call("check_available_processes")["available"][0]["aas_name"]
            discovery = mcp.call("get_submodels", {"process_name": process})
            if process != PROCESS or discovery["environment"] != env or discovery["discovery"] != discovered:
                raise ValueError("Wire discovery does not reproduce the public snapshot")
            catalog = {entry["name"]: entry["inputSchema"] for entry in mcp.catalog}
            results = []
            for name, op in discovered["operations"].items():
                if catalog[name] != op["input_schema"]:
                    raise ValueError("Registered tool signature does not match native operation")
                results.append(mcp.call(name, {"start_s": 5., "end_s": 6.}))
            traces = list(mcp.receipts)
        reports[config] = {"snapshot_sha256": digest(env), "shells": len(env["assetAdministrationShells"]),
            "submodels": len(env["submodels"]), "asset_scoped_operations": len(results),
            "eligible_asset": discovered["eligible_asset"], "measurement_tools": discovered["measurement_tools"],
            "calls": traces, "observed": results}
    write(OUTPUT / "validation.json", {"official_schema": SCHEMA_URL, "pinned_release": SCHEMA_RELEASE,
        "sha256": SCHEMA_DIGEST, "validator": "jsonschema.Draft201909Validator",
        "schema_attribution": "Original, unmodified schema by the Industrial Digital Twin Association (IDTA) and its contributors.",
        "schema_license": "https://creativecommons.org/licenses/by/4.0/",
        "scope": "Schema, model references, local role/unit/provenance rules and MCP stdio operation receipts for a deterministic simulated fault.",
        "cases": reports})
    print(f"Validated {len(reports)} public AAS environments and {sum(r['asset_scoped_operations'] for r in reports.values())} real MCP observation calls.")


if __name__ == "__main__":
    build()
