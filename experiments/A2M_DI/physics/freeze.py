"""Immutable source fingerprints for the physical acquisition before holdout worlds are built."""
from datetime import datetime,timezone
from hashlib import sha256
from pathlib import Path
import json

ROOT=Path(__file__).resolve().parent


def hashes():
    names=("config.py","isaac_capture.py","hydraulic_capture.py","verify_physics.py","independent_audit.py","dispatch.py","broker.py")
    extra=("../registry/tasks.jsonl","../registry/bases.jsonl","../finite/native_contract.py",
           "audits/independent_dev_0.json","audits/independent_pilot_0.json","audits/independent_pilot_1.json")
    return {n:sha256((ROOT/n).read_bytes()).hexdigest() for n in names+extra}


if __name__=="__main__":
    frozen=ROOT/"audits/physical_protocol_freeze.json"
    expected={"sha256":hashes(),"sampling_hz":100,"solver_hz":240,"frozen_tolerances":{
        "return_displacement_mm":.03,"return_velocity_mm_s":.2,"return_contact_force_n":.15,"flow_lpm":.003,
        "max_predecision_halfsecond_range_flow_lpm":.025,"max_predecision_halfsecond_range_f3_mm":.03},
        "ood":{"F1":"add third physical branch with sensor and spare re-routed",
               "F2":"nested header with split target A1/A2 plus outer B",
               "F3":"Y-axis two physical narrow edge-contact locators replacing single full-face X-axis locator"},
        "encoder":"F1/F2 0.01 L/min digitization anchored at commissioning nominal; separate bounded paired noise",
        "public_model_source":"development data only; fixed before native pilot/main",
        "planned_physical_prefixes":[0,1],"on_demand_core_prefixes":list(range(2,9))}
    if frozen.exists():
        saved=json.loads(frozen.read_bytes())
        if any(saved[k]!=v for k,v in expected.items()):raise ValueError("Frozen physical contract changed")
    else:
        expected["frozen_utc"]=datetime.now(timezone.utc).isoformat()
        frozen.write_text(json.dumps(expected,indent=2),encoding="utf8")
    print("physical protocol",sha256(frozen.read_bytes()).hexdigest())
