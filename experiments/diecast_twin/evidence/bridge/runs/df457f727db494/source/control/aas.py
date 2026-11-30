"""Construct the AAS 3.0 environment and resolve its typed model references."""
from datetime import datetime
import math

from .cooling import CIRCUITS, PROCESS, TARGET


BASE = "urn:a2m:diecast:"
PROCESS_SM = BASE + "sm:process"
COOLING_SM = BASE + "sm:cooling"
MAINT_SM = BASE + "sm:maintenance"
SOURCE_AOB = (
    "https://huggingface.co/datasets/ibm-research/AssetOpsBench/commit/"
    "3633e060716680ff9d78f1decef3ac009895b44e"
)
QUANTITIES = {"Flow": ("L/min", "Volumetric coolant flow"),
              "InletTemperature": ("°C", "Coolant inlet temperature"),
              "OutletTemperature": ("°C", "Coolant outlet temperature")}
FLOW_MIN = 1.6
FLOW_MAX = 2.4
RECENT_S = 4.0
WINDOW = 3


def instant(value):
    if not isinstance(value, str):
        raise ValueError("Timestamp must be an ISO 8601 string")
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.utcoffset() is None:
        raise ValueError("Timestamp must include its UTC offset")
    return stamp


def modelref(*pairs):
    return {"type": "ModelReference", "keys": [{"type": k, "value": v} for k, v in pairs]}


def prop(name, value, typ="string", concept=None):
    result = {"modelType": "Property", "idShort": name, "valueType": "xs:" + typ}
    if value is not None:
        result["value"] = str(value).lower() if isinstance(value, bool) else str(value)
    if concept:
        result["semanticId"] = modelref(("ConceptDescription", BASE + "cd:" + concept))
    return result


def collection(name, children):
    return {"modelType": "SubmodelElementCollection", "idShort": name, "value": children}


def link(name, first, second):
    return {"modelType": "RelationshipElement", "idShort": name, "first": first, "second": second}


def sm_ref(id_, element=None):
    keys = [("Submodel", id_)]
    if element:
        keys.append(("SubmodelElementCollection", element))
    return modelref(*keys)


def submodel(id_, name, elements):
    return {"id": id_, "idShort": name, "modelType": "Submodel", "submodelElements": elements}


def shell(name, equipment, submodels):
    return {"modelType": "AssetAdministrationShell", "id": BASE + "aas:" + name, "idShort": name,
            "assetInformation": {"assetKind": "Instance", "globalAssetId": BASE + "asset:" + equipment},
            "submodels": [sm_ref(i) for i in submodels]}


def concept(name, unit, description):
    return {
        "modelType": "ConceptDescription", "idShort": name, "id": BASE + "cd:" + name,
        "embeddedDataSpecifications": [{
            "dataSpecification": {"type": "ExternalReference", "keys": [
                {"type": "GlobalReference", "value": "https://admin-shell.io/DataSpecificationTemplates/DataSpecificationIec61360/3"}]},
            "dataSpecificationContent": {"modelType": "DataSpecificationIec61360",
                "preferredName": [{"language": "en", "text": description}],
                "definition": [{"language": "en", "text": description + " for the simulated die cooling branch."}],
                "dataType": "REAL_MEASURE", "unit": unit},
        }],
    }


def _check(run):
    if run.get("schema_version") != 1 or run.get("process") != PROCESS:
        raise ValueError("Unsupported evidence file or process")
    instant(run["evaluated_at"])
    if not isinstance(run["chiller_ok"], bool):
        raise ValueError("Invalid header state")
    order = run["maintenance"]
    if not isinstance(order.get("work_order"), str) or not order["work_order"].strip():
        raise ValueError("The maintenance work order must be identified")
    if order["completed_at"] is not None:
        instant(order["completed_at"])
    if order["circuit"] not in CIRCUITS:
        raise ValueError("Unregistered maintenance target")
    seen = set()
    seen_ids = set()
    for row in run["observations"]:
        circuit = row["circuit"]
        stamp = instant(row["observed_at"])
        if circuit not in CIRCUITS or row["sensor"] != "FT_" + circuit:
            raise ValueError("Unregistered sensor-to-branch association")
        if not isinstance(row["sensor_valid"], bool) or row["context"] not in ("circulation_test", "pre_maintenance_test", "idle"):
            raise ValueError("Unknown observation quality or measurement context")
        if (circuit, stamp) in seen or row["id"] in seen_ids:
            raise ValueError("Duplicate observation identity or circuit timestamp")
        seen.add((circuit, stamp))
        seen_ids.add(row["id"])
        for field in ("flow_lpm", "inlet_c", "outlet_c"):
            value = row[field]
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise ValueError("Sensor values must be finite numbers")


def build(run):
    _check(run)
    job = run["maintenance"]
    topology = [collection("Die", [prop("AssetId", BASE + "asset:die250")])]
    observations = []
    for circuit in CIRCUITS:
        topology.extend([
            collection(circuit, [prop("AssetId", BASE + "branch:" + circuit)]),
            collection("FT_" + circuit, [prop("AssetId", BASE + "sensor:FT_" + circuit)]),
            link("FeedsDie_" + circuit, sm_ref(COOLING_SM, circuit), sm_ref(COOLING_SM, "Die")),
            link("Measures_" + circuit, sm_ref(COOLING_SM, "FT_" + circuit), sm_ref(COOLING_SM, circuit)),
        ])
    for i, item in enumerate(run["observations"]):
        circuit = item["circuit"]
        ref = {"modelType": "ReferenceElement", "idShort": "Sensor",
               "value": sm_ref(COOLING_SM, item["sensor"])}
        observations.append(collection(f"Reading{i:04}", [
            prop("RecordId", item["id"]), ref, prop("ObservedAt", item["observed_at"], "dateTime"),
            prop("Context", item["context"]), prop("Valid", item["sensor_valid"], "boolean"),
            prop("Flow", item["flow_lpm"], "double", "Flow"),
            prop("InletTemperature", item["inlet_c"], "double", "InletTemperature"),
            prop("OutletTemperature", item["outlet_c"], "double", "OutletTemperature"),
        ]))
    policy = collection("ReviewPolicy", [
        prop("Version", "sim-demo-1"), prop("LowerFlow", FLOW_MIN, "double", "Flow"),
        prop("UpperFlow", FLOW_MAX, "double", "Flow"), prop("MaxAgeSeconds", RECENT_S, "double"),
        prop("RequiredConsecutiveSamples", WINDOW, "integer"), prop("SampleIntervalSeconds", 1, "double"),
        prop("FinalAuthority", "operator"), prop("Scope", "Synthetic circulation test only"),
    ])
    process = submodel(PROCESS_SM, "ManufacturingProcess", [
        prop("ProcessName", PROCESS), prop("EvaluatedAt", run["evaluated_at"], "dateTime"),
        prop("ChillerReady", run["chiller_ok"], "boolean"), policy,
        {"modelType": "ReferenceElement", "idShort": "MaintenanceRecord", "value": sm_ref(MAINT_SM, "Order")},
        {"modelType": "ReferenceElement", "idShort": "CoolingConfiguration", "value": sm_ref(COOLING_SM)},
    ])
    maintenance = submodel(MAINT_SM, "Maintenance", [
        collection("Order", [prop("WorkOrder", job["work_order"]), prop("CompletedAt", job["completed_at"], "dateTime")]),
        link("MaintainedCircuit", sm_ref(MAINT_SM, "Order"), sm_ref(COOLING_SM, job["circuit"])),
        collection("BenchmarkContext", [
            prop("ScenarioId", 411, "integer"), prop("Chiller", "CWC04009"),
            prop("CalendarYear", 2017, "integer"), prop("BundleWindowDays", 14, "integer"), prop("Source", SOURCE_AOB),
            prop("Scope", "Work-order bundling context; the downstream synthetic work order and restart task are local."),
        ]),
    ])
    cooling = submodel(COOLING_SM, "DieCooling", topology + [collection("Observations", observations)])
    return {"assetAdministrationShells": [
                shell("DieCastingCooling", "cell250", [PROCESS_SM, MAINT_SM]),
                shell("Die250", "die250", [COOLING_SM])],
            "submodels": [process, maintenance, cooling],
            "conceptDescriptions": [concept(n, *v) for n, v in QUANTITIES.items()]}


def child(node, name):
    elements = node["submodelElements"] if node["modelType"] == "Submodel" else node["value"]
    return next(e for e in elements if e["idShort"] == name)


def val(node, name):
    return child(node, name).get("value")


def resolve(env, reference):
    keys = reference["keys"]
    objects = {"Submodel": "submodels", "ConceptDescription": "conceptDescriptions",
               "AssetAdministrationShell": "assetAdministrationShells"}
    current = next(it for it in env[objects[keys[0]["type"]]] if it["id"] == keys[0]["value"])
    for key in keys[1:]:
        current = child(current, key["value"])
        if current["modelType"] != key["type"]:
            raise ValueError("Inconsistent AAS reference type")
    return current
