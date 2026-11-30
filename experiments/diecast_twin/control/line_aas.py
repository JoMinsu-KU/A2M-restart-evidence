"""AAS 3.0 project submodel for two simulated production lines and their utilities."""
import json
from functools import lru_cache
from pathlib import Path

from .aas import BASE, collection, instant, link, prop, shell, sm_ref, submodel


SM = BASE + "sm:lineUtilities"
RECORDS = BASE + "sm:lineReviewEvidence"
LINES = ("A", "B")
PORTS = {"A": "P17", "B": "P24"}
MODES = {"A": ("continuous", "blow"), "B": ("pulse", "grip")}


def environment(swapped=False):
    """Line-to-equipment and utility relations are project-specific AAS relationships."""
    nodes = [collection("AirHeader", [prop("Medium", "compressed air")]),
             collection("CoolantUtility", [prop("Medium", "coolant")])]
    for key in LINES:
        index = ("B" if key == "A" else "A") if swapped else key
        cooling, air = MODES[index]
        line, port, station = "Line" + key, PORTS[key], "AirStation" + key
        nodes.extend([collection(line, [prop("LineIdentifier", key)]),
                      collection(port, [prop("CoolingMode", cooling)]),
                      collection(station, [prop("LoadType", air)]),
                      link("CoolantFeeds" + port, sm_ref(SM, "CoolantUtility"), sm_ref(SM, port)),
                      link("Cools" + key, sm_ref(SM, port), sm_ref(SM, line)),
                      link("AirFeeds" + key, sm_ref(SM, "AirHeader"), sm_ref(SM, station)),
                      link("Actuates" + key, sm_ref(SM, station), sm_ref(SM, line))])
    return {"assetAdministrationShells": [shell("TwoLineUtilityCell", "two-line-cell", [SM])],
            "submodels": [submodel(SM, "LineUtilities", nodes)]}


def read_graph(env):
    elements = env["submodels"][0]["submodelElements"]
    nodes = {item["idShort"]: {p["idShort"]: p["value"] for p in item["value"]}
             for item in elements if item["modelType"] == "SubmodelElementCollection"}
    edges = [(item["first"]["keys"][-1]["value"], item["second"]["keys"][-1]["value"])
             for item in elements if item["modelType"] == "RelationshipElement"]
    lines = {}
    for node, attrs in nodes.items():
        if "LineIdentifier" not in attrs:
            continue
        predecessors = [source for source, target in edges if target == node]
        port, = [s for s in predecessors if "CoolingMode" in nodes[s]]
        station, = [s for s in predecessors if "LoadType" in nodes[s]]
        air_source, = [source for source, target in edges if target == station]
        coolant_source, = [source for source, target in edges if target == port]
        lines[attrs["LineIdentifier"]] = {"cooling_port": port, "cooling_mode": nodes[port]["CoolingMode"],
                "coolant_source": coolant_source, "air_station": station,
                "air_load": nodes[station]["LoadType"], "air_source": air_source}
    return {"id": "G01", "lines": lines}


@lru_cache(maxsize=1)
def _sources():
    manifest = Path(__file__).resolve().parents[1] / "assets" / "aob" / "manifest.json"
    return json.loads(manifest.read_bytes())["sources"]


def attach_evidence(env, registry, orders, receipts, as_of):
    """Add typed, time-scoped local records and pinned external reference URLs."""
    elements = [prop("AsOf", as_of, "dateTime")]
    for kind, records, clock in (("registry", registry, "recorded_at"), ("orders", orders, "completed_at"),
                                  ("signed_receipts", receipts, "recorded_at")):
        for record in records:
            if instant(record[clock]) > instant(as_of):
                continue
            fields = [prop("RecordKind", kind)]
            fields.extend(prop(k, v, "dateTime" if k.endswith("_at") else "string") for k, v in record.items())
            elements.extend([collection(record["id"], fields), link("Applies" + record["id"],
                             sm_ref(RECORDS, record["id"]), sm_ref(SM, record["port"]))])
    for node, key in (("CompressorHistory", "mp_1"), ("CondenserHistory", "chiller_6"),
                      ("SourceWorkOrders", "work_orders"), ("Query1003", "compressor_scenarios")):
        source = _sources()[key]
        elements.append(collection(node, [prop("SourceId", key), prop("SHA256", source["sha256"]),
            {"modelType": "ReferenceElement", "idShort": "OriginalFile", "value": {
                "type": "ExternalReference", "keys": [{"type": "GlobalReference", "value": source["url"]}]}}]))
    elements.extend([link("AirHistoryAnalogue", sm_ref(SM, "AirHeader"), sm_ref(RECORDS, "CompressorHistory")),
                     link("CoolantHistoryAnalogue", sm_ref(SM, "CoolantUtility"), sm_ref(RECORDS, "CondenserHistory"))])
    for meter, node in (("FT-A", "MeterChannelA"), ("FT-B", "MeterChannelB")):
        elements.append(collection(node, [prop("MeterSerial", meter), prop("ProbeTool", "probe_cooling"),
                                          prop("Unit", "L/min"), prop("Source", "simulated flowmeter")]))
    env["submodels"].append(submodel(RECORDS, "ReviewEvidenceIndex", elements))
    env["assetAdministrationShells"][0]["submodels"].append(sm_ref(RECORDS))


def read_bindings(env, as_of):
    records = next(sm for sm in env["submodels"] if sm["id"] == RECORDS)
    output = {kind: [] for kind in ("registry", "orders", "signed_receipts")}
    for node in records["submodelElements"]:
        if node["modelType"] != "SubmodelElementCollection":
            continue
        fields = {child["idShort"]: child["value"] for child in node["value"] if child["modelType"] == "Property"}
        kind = fields.pop("RecordKind", None)
        if kind in output and instant(fields.get("recorded_at") or fields["completed_at"]) <= instant(as_of):
            output[kind].append(fields)
    return {"id": "D01", "as_of": as_of, "spare_serials": ["FT-S"], **output}
