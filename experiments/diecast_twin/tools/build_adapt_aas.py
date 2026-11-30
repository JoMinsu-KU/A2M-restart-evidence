"""Validate and archive the actual common commissioning configuration and information changes."""
from hashlib import sha256
import json
from pathlib import Path
import sys

from jsonschema import Draft201909Validator

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from control.adapt_contract import CONFIGURATION, PROFILES, catalogue, endpoint, environment
from control.adapt_tools import EXPORT, WIRING
from tools.build_reconfig_aas import SCHEMA_DIGEST, SCHEMA_FILE, SCHEMA_URL
from tools.compare_meters import save_json
from tools.validate_reconfig_challenge import checker, reference_audit


def table(profile,variant):
    env = environment(profile,variant)
    # A deletion/addition counts as a single operation binding. Separately expose
    # individual attribute edits on a retained operation, such as a relocated meter.
    public = {r["name"]:{k:r[k] for k in ("serial","kind","role","scope","source","independent","unit","status","cost")}
              for r in catalogue(env)}
    private = {endpoint(k,variant):{"channel":WIRING[k]} for k in CONFIGURATION[profile]}
    return public,private


def patch(old,new):
    actions = []
    replay = {n:dict(row) for n,row in old.items()}
    for name in sorted(set(old)|set(new)):
        if name not in old:
            actions.append({"edit":"add","name":name,"row":new[name]})
            replay[name] = dict(new[name])
        elif name not in new:
            actions.append({"edit":"remove","name":name,"row":old[name]})
            del replay[name]
        else:
            for field in sorted(old[name]):
                if old[name][field]!=new[name][field]:
                    actions.append({"edit":"set","name":name,"field":field,"from":old[name][field],"to":new[name][field]})
                    replay[name][field]=new[name][field]
    if replay!=new:
        raise ValueError("Applying the recorded edits failed to reproduce the new stand")
    return {"edit_count":len(actions),"changed_endpoints":len({row["name"] for row in actions}),"edits":actions}


def main():
    EXPORT.mkdir(parents=True,exist_ok=True)
    schema = SCHEMA_FILE.read_bytes()
    if sha256(schema).hexdigest()!=SCHEMA_DIGEST:
        raise ValueError("Unexpected official AAS schema")
    validator = Draft201909Validator(json.loads(schema))
    files,stats,transition = [],{},{}
    for v in (0,1):
        for profile in PROFILES:
            env = environment(profile,v)
            validator.validate(env)
            rep = reference_audit(env)
            path = EXPORT/f"{profile}-v{v}.json"
            save_json(path,env)
            files.append(path)
            stats[path.name] = {"sha256":sha256(path.read_bytes()).hexdigest(),"typed_references":rep,
                                "equipment_operations":len(catalogue(env)),"json_schema":"pass"}
        for before,after in ([("position",p) for p in PROFILES]+[("branch","aggregate_trial"),("aggregate_trial","aggregate_locked")]):
            op_old,wire_old = table(before,v)
            op_new,wire_new = table(after,v)
            transition[f"{before}--{after}-v{v}"] = {"public_configuration":patch(op_old,op_new),
                                                     "private_device_registry":patch(wire_old,wire_new)}
    idta = checker(None,"idta",files)
    basyx = checker(None,"basyx",files)
    for file in files:
        stats[file.name].update(idta=idta["results"][str(file)],basyx_imported_objects=basyx["results"][str(file)])
    save_json(EXPORT/"validation.json",{"schema":SCHEMA_URL,"schema_sha256":SCHEMA_DIGEST,
        "idta_test_engines":idta["version"],"basyx":basyx["version"],"profiles":stats})
    save_json(EXPORT/"commissioning-changes.json",{
        "metric":"Minimal applied register patch; one new/deleted equipment operation is one entry, one changed field on a retained operation is one edit. Opaque instrument names unchanged if the same meter is moved.",
        "scope":"Shared commissioning changes for all planners. Native hardware fixture is simulated. Counts describe executed configuration deltas; no person or minutes were measured.",
        "typed_by_authors":"One nine-row device vocabulary, one four-layout commissioning configuration, one nine-row physical-channel binding table, generated addresses for two mock vendor registries.",
        "transitions":transition})
    print(f"{len(files)} AAS snapshots passed official schema, metadata/constraints and strict SDK import.")


if __name__=="__main__":
    main()
