"""Exploratory evidence-withholding replay on development records, independent of registered E4."""
from collections import Counter,defaultdict
import json
from pathlib import Path
from native_score import independently_supported,physical_truth,rows
from native_study import filehash,jsonfile

HERE=Path(__file__).resolve().parent;ROOT=HERE.parent

def main():
    cfg=json.loads((HERE/"native_records/protocol.json").read_bytes())["family_envelopes"]
    tasks=[r for r in rows(ROOT/"registry/tasks.jsonl") if r["split"]=="dev" and r["variant"] in ("V0","V1","V6","V7")]
    assert len(tasks)==96
    reports=[];by=defaultdict(Counter)
    for t in tasks:
        raw_path=ROOT/"physics/observations/dev"/(t["task"]+".json")
        o=json.loads(raw_path.read_bytes())
        assert o["commissioning"]["valid_for_target"] and o["permissions"]["probe"]
        family=t["family"];pub=cfg[family]
        initial=[{"query":"read","feature":o["passive"]["feature"],"unit":o["passive"]["unit"]}]
        after=initial+[{"query":pub["probe"],"feature":o["probe"]["feature"],"unit":o["probe"]["unit"]}]
        available=independently_supported(o,initial,pub)
        # Only the analysis scope relation changes. No fabricated receipt is sent
        # to the live service: without the attestation both possible scopes remain.
        absent={"commissioning":{"valid_for_target":False}}
        without=independently_supported(absent,initial,pub)
        with_test=independently_supported(absent,after,pub)
        label=json.loads((ROOT/"physics/private/labels/dev"/(t["task"]+".json")).read_bytes())
        expected="resume" if physical_truth(label,family) else "reject"
        assert available=={expected} and with_test=={expected} and available<=without
        lost=len(without)>1
        c=by[family];c.update({"conditions":1,"unique_with_attestation":1,"ambiguity_after_withholding":int(lost),
                                "retained_without":int(not lost),"reidentified_by_existing_probe_if_lost":int(lost)})
        reports.append(dict(t,public_raw_source_sha256=filehash(raw_path),verified_operating_action=expected,
                        with_attestation=sorted(available),without_attestation=sorted(without),
                        same_evidence_plus_archived_probe=sorted(with_test)))
    out={"status":"post hoc development-only public evidence ablation; added after E2 acquisition",
         "units":"24 independent development bases; 96 positively attested variants",
         "invariant":"unchanged previously acquired sensor waveforms, commands, action model, permissions and independent operating reference",
         "removed":"positive current commissioning scope attestation; absent means both documented possible source scopes remain",
         "scope":"Reference evidence sufficiency only; no model rollout, no fresh test, no induced physical reconfiguration or altered commit.",
         "frozen_e4_modified":False,"families":by,"case_rows":reports}
    jsonfile(HERE/"native_records/maintenance_attestation_ablation.json",out)
    print("Development-only attestation withdrawal",dict(by))

if __name__=="__main__":main()
