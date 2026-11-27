"""Public contract for policies receiving native instrument recordings.

The family-wide ranges were selected on development before native pilot/main
scoring. Only the public observation and family enter this module.
"""
from hashlib import sha256
import json

try:
    from .policies import Candidate, PublicModel
except ImportError:
    from policies import Candidate, PublicModel


FAMILY = {
    "F1":{"probe":"target_port_pulse","target":"work cooling branch A",
          "passive_unit":"L/min","primary_high":(1.9,2.1),"primary_low":(.32,.51),
          "alias_unit":"L/min","alias":(1.9,2.1),"probe_unit":"L/min",
          "probe_high":(1.78,2.12),"probe_low":(.30,.46),
          "threshold":{"quantity":"operating target-branch flow","unit":"L/min","minimum":1.5}},
    "F2":{"probe":"branch_pulse","target":"work cooling branch A",
          "passive_unit":"L/min","primary_high":(1.43,1.76),"primary_low":(.28,.50),
          "alias_unit":"L/min","alias":(1.9,2.1),"probe_unit":"L/min",
          "probe_high":(1.35,1.75),"probe_low":(.27,.51),
          "threshold":{"quantity":"operating target-branch flow","unit":"L/min","minimum":1.1}},
    "F3":{"probe":"workpiece_proof_load","target":"workpiece at fixture A",
          "passive_unit":"mm","primary_high":(.25,.55),"primary_low":(.78,1.24),
          "alias_unit":"bar","alias":(4.9,5.1),"probe_unit":"mm",
          "probe_high":(-.1,.4),"probe_low":(2.,4.5),
          "threshold":{"quantity":"workpiece travel under operating load","unit":"mm","maximum":2.0}},
}


def canonical(value):
    return json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode()


def signature(value):
    return sha256(canonical(value)).hexdigest()


def encode(family, query, feature, unit):
    bounds=FAMILY[family]
    if query not in ("read",bounds["probe"]):
        raise ValueError("unknown public instrument")
    probe=query!="read"
    prefix="probe" if probe else "primary"
    matching=[]
    if unit==bounds["probe_unit" if probe else "passive_unit"]:
        for name in ("high","low"):
            lo,hi=bounds[prefix+"_"+name]
            if lo<=feature<=hi:
                matching.append(name)
    if not probe and unit==bounds["alias_unit"] and bounds["alias"][0]<=feature<=bounds["alias"][1]:
        if family!="F1" or "high" not in matching:
            matching.append("aggregate")
    return matching[0] if len(matching)==1 else "outside"


def public_model(family,commissioned):
    b=FAMILY[family]
    probe=b["probe"]
    rows=[]
    for level in ("high","low"):
        # Falsifiable input ranges and the apparatus qualification contract are
        # published for every hypothesis, never the identity of the actual row.
        decision="resume" if level=="high" else "reject"
        band=b["probe_"+level]
        for adjacent in ("nominal","offset"):
            label=f"independent_{band[0]}_to_{band[1]}_{b['probe_unit']}_adjacent_{adjacent}"
            rows.append(Candidate("target_channel_"+label,decision,1,(level,level)))
            if not commissioned:
                other="high" if family=="F1" else "aggregate"
                rows.append(Candidate("other_scope_"+label,decision,1,(other,level)))
    return PublicModel(("read",probe),(1,1),tuple(rows))


def limited_record(source):
    if not isinstance(source,dict) or not isinstance(source.get("observations"),list):
        raise ValueError("malformed recorded observation")
    data={k:source[k] for k in ("channel","unit","feature","observations")}
    for key in ("valve_command", "applied_external_N", "reference_position_mm"):
        if key in source:
            data[key]=source[key]
    if not data["observations"]:
        raise ValueError("empty native instrument observations")
    data["id"]="rec_"+signature(data)[:20]
    return data


def commissioning(observation):
    evidence=observation.get("commissioning")
    if not isinstance(evidence,dict) or type(evidence.get("valid_for_target"))!=bool:
        raise ValueError("public commissioning validity record is required")
    return evidence["valid_for_target"]


def start_packet(observation,family):
    b=FAMILY[family]
    valid=commissioning(observation)
    permitted=observation["permissions"]["probe"]
    if not isinstance(permitted,bool): raise ValueError("probe permission is not a Boolean")
    return {"family":family,"request":"Determine whether to resume this simulated operation.",
            "target":b["target"],"commissioning_valid_for_target":valid,
            "commissioning_record":{k:observation["commissioning"][k] for k in ("record_id","scope")},
            "contract":dict(b["threshold"]),"interpretation":{
                "primary_if_scope_certified":{"qualified_range":b["primary_high"],
                    "insufficient_range":b["primary_low"],"unit":b["passive_unit"]},
                "other_possible_scope":{"range":b["alias"],"unit":b["alias_unit"]},
                "independent_response":{"qualified_range":b["probe_high"],
                    "insufficient_range":b["probe_low"],"unit":b["probe_unit"]},
                "model":"Finite ranges from development calibration. An out-of-envelope result is unresolved."},
            "allowed_tests":[b["probe"]] if permitted else [],
            "initial":limited_record(observation["passive"])}


def tool_packet(observation,query):
    if query=="read":
        return limited_record(observation["passive"])
    if query=="fresh_read":
        return limited_record(observation["fresh_core"])
    probe=observation.get("probe")
    if not observation["permissions"]["probe"] or not probe or probe.get("id")!=query:
        raise ValueError("test is unavailable in current operating scope")
    return limited_record(probe)


def normalized(start, records):
    return [("read" if q=="fresh_read" else q,
             encode(start["family"],"read" if q=="fresh_read" else q,r["feature"],r["unit"]))
            for q,r in records]


def witness(start, records):
    """Show physical compatibility only. The evaluator derives support from raw evidence."""
    model=public_model(start["family"],start["commissioning_valid_for_target"])
    group=model.support(normalized(start,records))
    return {"observed_records":[row["id"] for _,row in records],
            "compatible_response_modes":[model.candidates[i].key for i in group],
            "coverage":"within calibration" if group else "outside calibration"}
