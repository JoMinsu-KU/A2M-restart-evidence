"""Native, local IDTA AAS 3.0 instance snapshots for the air-valve experiment."""
from collections import defaultdict

from .aas import collection, instant, link, modelref, prop, resolve, shell, sm_ref, submodel, val


CONFIGS = ("original", "replaced_live_old", "replacement_without_position", "unsigned")
PROCESS = "AuxCommissioning"
SLOT = "AuxBlowSlot"
BASE = "urn:a2m:diecast:reconfig:"
TOPOLOGY = BASE + "sm:configuration"
AS_OF = "2026-11-24T08:00:00Z"
FIRST = "2026-11-20T08:00:00Z"
CHANGE = "2026-11-23T08:00:00Z"
WINDOW = (5., 6.)

# A public capability catalogue, separate from the commissioning stand's PLC wiring.
# Source categories distinguish command, actual travel, and PLC command readback.
CAPABILITIES = {
    "VA-17": (("read_c83a", "command", "1"), ("read_b62f", "position", "1")),
    "VA-41": (("read_d19e", "command", "1"), ("read_a940", "position", "%")),
    "QA-27": (("read_e36c", "flow", "NL/min"),),
    "PH-10": (("read_a527", "header_pressure", "bar(g)"),),
    "PG-24": (("read_b491", "grip_pressure", "bar(g)"),),
    "GF-24": (("read_d604", "grip_force", "N"),),
}
ECHO = ("read_c592", "command_echo", "1")
ROLES = {
    "command": ("PLC demand duty fraction", "controller_output", {"1"}),
    "position": ("Actual valve spool travel", "position_transducer", {"1", "%"}),
    "command_echo": ("PLC register readback of command, without position feedback", "command_register", {"1"}),
    "flow": ("Auxiliary branch normal volume flow", "branch_flowmeter", {"NL/min"}),
    "header_pressure": ("Common header gauge pressure", "pressure_transducer", {"bar(g)", "kPa(g)"}),
    "grip_pressure": ("Gripper manifold gauge pressure", "pressure_transducer", {"bar(g)", "kPa(g)"}),
    "grip_force": ("Gripper load-cell force", "load_cell", {"N"}),
}


def cd(key):
    return modelref(("ConceptDescription", BASE + "cd:" + key))


def identification(serial):
    return serial.replace("-", "")


def asset_ref(serial):
    return modelref(("AssetAdministrationShell", BASE + "aas:" + serial))


def ref_element(name, target):
    return {"modelType": "ReferenceElement", "idShort": name, "value": target}


def qualifier(name, value, typ="string"):
    return {"type": name, "valueType": "xs:" + typ, "value": str(value)}


def operation(name, role, unit):
    origin = ROLES[role][1]
    independent = role not in ("command", "command_echo")
    result = prop("SampleMean", None, "double")
    result["semanticId"] = cd(role)
    return {
        "modelType": "Operation", "idShort": name, "semanticId": cd("sample_mean"),
        "qualifiers": [qualifier("Tool", name), qualifier("Unit", unit),
                       qualifier("SignalOrigin", origin),
                       qualifier("Independent", str(independent).lower(), "boolean")],
        "inputVariables": [{"value": prop("StartSeconds", WINDOW[0], "double")},
                           {"value": prop("EndSeconds", WINDOW[1], "double")}],
        "outputVariables": [{"value": result}],
    }


def instance(serial, models):
    result = shell(identification(serial), serial, models)
    result["id"] = asset_ref(serial)["keys"][0]["value"]
    result["assetInformation"]["globalAssetId"] = BASE + "asset:" + serial
    return result


def install(name, serial, begin, until, status):
    return collection(name, [ref_element("AppliesToSlot", sm_ref(TOPOLOGY, SLOT)),
        ref_element("InstalledAsset", asset_ref(serial)), prop("ValidFrom", begin, "dateTime"),
        prop("ValidUntil", until, "dateTime"), prop("RecordedAt", begin, "dateTime"),
        prop("ReviewStatus", status)])


def environment(config):
    if config not in CONFIGS:
        raise ValueError("Unknown reconfiguration fixture")
    slot = sm_ref(TOPOLOGY, SLOT)
    elements = [prop("AsOf", AS_OF, "dateTime"), collection(SLOT, [prop("Station", "Line A auxiliary blow")]),
                collection("CommonHeader", [prop("Station", "Shared air")]),
                collection("GripStation", [prop("Station", "Line B gripper")])]
    elements.append(install("Install01", "VA-17", FIRST, None if config == "original" else CHANGE, "confirmed"))
    if config != "original":
        elements.append(install("Install02", "VA-41", CHANGE, None, "unsigned" if config == "unsigned" else "confirmed"))
    for name, sensor, target in (("MeasuresAuxFlow", "QA-27", slot),
        ("MeasuresHeader", "PH-10", sm_ref(TOPOLOGY, "CommonHeader")),
        ("MeasuresGripPressure", "PG-24", sm_ref(TOPOLOGY, "GripStation")),
        ("MeasuresGripForce", "GF-24", sm_ref(TOPOLOGY, "GripStation"))):
        elements.append({**link(name, asset_ref(sensor), target), "semanticId": cd("observes")})
    elements.extend([link("FeedsAuxiliary", sm_ref(TOPOLOGY, "CommonHeader"), slot),
                     link("FeedsGripper", sm_ref(TOPOLOGY, "CommonHeader"), sm_ref(TOPOLOGY, "GripStation"))])
    process = instance(PROCESS, [TOPOLOGY])
    models = [submodel(TOPOLOGY, "InstalledConfiguration", elements)]
    shells = [process]
    for serial, capabilities in CAPABILITIES.items():
        if config == "replacement_without_position" and serial == "VA-41":
            capabilities = (capabilities[0], ECHO)
        identifier = BASE + "sm:" + serial
        shells.append(instance(serial, [identifier]))
        models.append(submodel(identifier, "ReadCapabilities", [operation(*entry) for entry in capabilities]))
    definitions = {key: value[0] for key, value in ROLES.items()}
    definitions["sample_mean"] = "Read the arithmetic mean over the specified closed time interval in the sampled trace"
    definitions["observes"] = "The first asset measures a physical quantity at the second process location"
    concepts = [{"modelType": "ConceptDescription", "id": cd(name)["keys"][0]["value"],
                 "idShort": name, "description": [{"language": "en", "text": description}]}
                for name, description in definitions.items()]
    return {"assetAdministrationShells": shells, "submodels": models, "conceptDescriptions": concepts}


def _unpack_operation(op, serial, identifier):
    if op.get("semanticId") != cd("sample_mean"):
        raise ValueError("Observation operation has unknown semantics")
    q = {item["type"]: item["value"] for item in op["qualifiers"]}
    if len(q) != len(op["qualifiers"]) or set(q) != {"Tool", "Unit", "Independent", "SignalOrigin"}:
        raise ValueError("Invalid observation qualifiers")
    ins = [entry["value"] for entry in op["inputVariables"]]
    if [(p["idShort"], p["valueType"]) for p in ins] != [("StartSeconds", "xs:double"), ("EndSeconds", "xs:double")]:
        raise ValueError("Invalid observation input signature")
    start, end = (float(p["value"]) for p in ins)
    if (start, end) != WINDOW:
        raise ValueError("Operation time bounds diverge from the commissioning contract")
    inputs = {key: {"type": "number", "const": float(p["value"])}
              for key, p in zip(("start_s", "end_s"), ins)}
    signature = {"type": "object", "properties": inputs,
                 "dependentRequired": {"start_s": ["end_s"], "end_s": ["start_s"]},
                 "additionalProperties": False}
    output, = [entry["value"] for entry in op["outputVariables"]]
    if output["modelType"] != "Property" or output["valueType"] != "xs:double":
        raise ValueError("Invalid observation output")
    role = output["semanticId"]["keys"][0]["value"].rsplit(":", 1)[-1]
    if role not in ROLES or output["semanticId"] != cd(role):
        raise ValueError("Unknown observation output semantics")
    _, source, units = ROLES[role]
    independent = role not in ("command", "command_echo")
    if (q["Unit"] not in units or q["SignalOrigin"] != source or
            q["Independent"] != str(independent).lower() or q["Tool"] != op["idShort"]):
        raise ValueError("Inconsistent observation unit, provenance, or tool registration")
    return {"asset": serial, "role": role, "unit": q["Unit"], "independent": independent,
            "source": source, "tool": q["Tool"], "input_schema": signature,
            "operation_ref": modelref(("Submodel", identifier), ("Operation", op["idShort"]))}


def _verify_refs(env, node):
    if isinstance(node, list):
        for item in node:
            _verify_refs(env, item)
    elif isinstance(node, dict):
        if node.get("type") == "ModelReference":
            try:
                resolve(env, node)
            except (StopIteration, KeyError) as err:
                raise ValueError("Unresolved AAS model reference") from err
        else:
            for value in node.values():
                _verify_refs(env, value)


def discover(env, as_of=None):
    """Resolve public installation records and native Operations without reading plant state."""
    all_identifiables = env["assetAdministrationShells"] + env["submodels"] + env["conceptDescriptions"]
    if len({item["id"] for item in all_identifiables}) != len(all_identifiables):
        raise ValueError("Duplicate AAS identifiable")
    _verify_refs(env, env)
    topology = resolve(env, sm_ref(TOPOLOGY))
    as_of = as_of or val(topology, "AsOf")
    clock = instant(as_of)
    assets = defaultdict(dict)
    operations = {}
    serials = {s["id"]: s["assetInformation"]["globalAssetId"].rsplit(":", 1)[-1]
               for s in env["assetAdministrationShells"]}
    for s in env["assetAdministrationShells"]:
        if s["assetInformation"]["assetKind"] != "Instance":
            raise ValueError("An installed device must be an asset instance")
        serial = serials[s["id"]]
        for attached in s["submodels"]:
            sm = resolve(env, attached)
            for op in sm["submodelElements"]:
                if op["modelType"] != "Operation":
                    continue
                info = _unpack_operation(op, serial, sm["id"])
                tool = info["tool"]
                if tool in operations or info["role"] in assets[serial]:
                    raise ValueError("Ambiguous endpoint registration")
                operations[tool] = info
                assets[serial][info["role"]] = tool
    records = []
    for record in topology["submodelElements"]:
        if record["modelType"] != "SubmodelElementCollection" or not record["idShort"].startswith("Install"):
            continue
        target = val(record, "AppliesToSlot")
        if target != sm_ref(TOPOLOGY, SLOT):
            raise ValueError("Installation does not reference the target slot")
        serial = serials[resolve(env, val(record, "InstalledAsset"))["id"]]
        begin, end, entered = [val(record, field) for field in ("ValidFrom", "ValidUntil", "RecordedAt")]
        status = val(record, "ReviewStatus")
        if end and instant(end) <= instant(begin) or status not in ("confirmed", "unsigned"):
            raise ValueError("Invalid installation interval or review status")
        if instant(entered) > clock:
            continue
        records.append({"asset": serial, "slot": SLOT, "valid_from": begin, "valid_until": end,
                        "recorded_at": entered, "status": status,
                        "effective": instant(begin) <= clock and (not end or clock < instant(end))})
    active = [r for r in records if r["effective"]]
    eligible = active[0]["asset"] if len(active) == 1 and active[0]["status"] == "confirmed" else None
    expected_sites = {"flow": SLOT, "header_pressure": "CommonHeader",
                      "grip_pressure": "GripStation", "grip_force": "GripStation"}
    measurement_tools = {}
    for relation in topology["submodelElements"]:
        if relation.get("modelType") != "RelationshipElement" or relation.get("semanticId") != cd("observes"):
            continue
        sensor = resolve(env, relation["first"])
        serial = serials[sensor["id"]]
        for role, tool in assets[serial].items():
            if role in expected_sites and relation["second"] == sm_ref(TOPOLOGY, expected_sites[role]):
                if role in measurement_tools:
                    raise ValueError("Multiple instruments for a scoped observation")
                measurement_tools[role] = tool
    return {"as_of": as_of, "target_slot": SLOT, "eligible_asset": eligible, "assets": dict(assets),
            "operations": operations, "installations": records, "measurement_tools": measurement_tools}
