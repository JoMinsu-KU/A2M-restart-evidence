"""Validate the inspection shells generated from all registered public observations."""
import hashlib
import json
from collections import Counter
from pathlib import Path
from jsonschema import Draft201909Validator
from measurements import Repository
ROOT=Path(__file__).resolve().parents[1]
def main():
    original=ROOT.parent/"diecast_twin/evidence/reconfiguration/aas"
    source=json.loads((original/"validation.json").read_bytes())
    raw=(original/"idta-aas-schema.json").read_bytes()
    assert hashlib.sha256(raw).hexdigest()==source["sha256"]
    validator=Draft201909Validator(json.loads(raw))
    bysplit=Counter();seen={};issues=[]
    for line in (ROOT/"registry/tasks.jsonl").read_bytes().splitlines():
        task=json.loads(line)
        p=ROOT/"physics/observations"/task["split"]/(task["task"]+".json")
        rep=Repository(json.loads(p.read_bytes()),task["family"],p)
        env=rep.call("get_submodels",{"request_id":"aas-structure-validation"})["data"]["aas"]
        sig=hashlib.sha256(json.dumps(env,sort_keys=True,separators=(",",":")).encode()).hexdigest()
        if sig not in seen:
            problems=[f"{e.json_path}: {e.message}" for e in validator.iter_errors(env)]
            seen[sig]={"family":task["family"],"count":0,"structural_errors":problems}
            issues.extend(problems)
        seen[sig]["count"]+=1
        bysplit[task["split"]]+=1
    result={"schema_release":source["pinned_release"],"schema_download":source["official_schema"],"schema_sha256":source["sha256"],
            "schema_title":json.loads(raw)["title"],"validator":"Draft201909Validator","tasks":sum(bysplit.values()),
            "task_counts":dict(bysplit),"distinct_shells":seen,"distinct_json_schema_violations":len(issues),
            "scope":"JSON serialization structure for the study's public shells. No claim of installed sensor identity, full AAS service conformance, or expert approval."}
    out=ROOT/"protocols/aas_validation.json"
    out.write_text(json.dumps(result,indent=2)+"\n",encoding="utf8")
    print(result["tasks"],len(seen),len(issues))
if __name__=="__main__":main()
