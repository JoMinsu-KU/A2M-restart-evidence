"""Read-only Model Context Protocol server for one AAS snapshot (stdio)."""
import argparse
import json
from pathlib import Path
import sys

from . import aas
from .cooling import PROCESS


TOOLS = {
    "check_available_processes": ("Discover registered A2M process shells in this simulation.", {}),
    "get_submodels": ("Read the A2M ManufacturingProcess submodel.", {"process_name": "string"}),
    "get_maintenance": ("Resolve the work order, maintained circuit and benchmark context via AAS.", {"process_name": "string"}),
    "get_circuit_observations": ("Read the instrument records related to the named cooling branch.", {"circuit": "string"}),
}


class Repository:
    def __init__(self, env):
        self.env = env
        self.process = aas.resolve(env, aas.sm_ref(aas.PROCESS_SM))

    def call(self, name, args):
        if name not in TOOLS:
            raise ValueError(f"Unknown tool: {name}")
        # A2M checkouts in use expose both spellings for the same MCP input.
        if name == "get_submodels" and set(args) == {"value"}:
            args = {"process_name": args["value"]}
        fields = TOOLS[name][1]
        if set(args) != set(fields) or any(not isinstance(args[k], str) for k in fields):
            raise ValueError(f"Expected named string arguments {list(fields)}")
        if "process_name" in args and args["process_name"] != aas.val(self.process, "ProcessName"):
            raise ValueError("Process is not registered")
        if name == "check_available_processes":
            shell = next(s for s in self.env["assetAdministrationShells"] if s["idShort"] == PROCESS)
            return {"status": "ok", "available": [{"aas_name": shell["idShort"], "id": shell["id"],
                "status": "available", "source": "local AAS snapshot"}], "unavailable": []}
        if name == "get_submodels":
            return self.process
        if name == "get_maintenance":
            order_ref = aas.val(self.process, "MaintenanceRecord")
            order = aas.resolve(self.env, order_ref)
            sm = aas.resolve(self.env, aas.sm_ref(order_ref["keys"][0]["value"]))
            relation = aas.child(sm, "MaintainedCircuit")
            if relation["first"] != order_ref:
                raise ValueError("The work order does not identify the maintained circuit")
            circuit = aas.resolve(self.env, relation["second"])
            context = aas.child(sm, "BenchmarkContext")
            return {"work_order": aas.val(order, "WorkOrder"), "completed_at": aas.val(order, "CompletedAt"),
                    "target_circuit": circuit["idShort"], "relationship": relation,
                    "aob": {k: aas.val(context, k) for k in ("ScenarioId", "Chiller", "CalendarYear", "BundleWindowDays", "Source", "Scope")}}
        cooling = aas.resolve(self.env, aas.val(self.process, "CoolingConfiguration"))
        branch = aas.child(cooling, args["circuit"])
        branch_ref = aas.sm_ref(cooling["id"], branch["idShort"])
        sensors = [e["first"] for e in cooling["submodelElements"]
                   if e["modelType"] == "RelationshipElement" and e["idShort"].startswith("Measures_")
                   and e["second"] == branch_ref]
        if not sensors:
            raise ValueError("No configured sensor for the selected circuit")
        records = []
        for row in aas.val(cooling, "Observations"):
            ref = aas.val(row, "Sensor")
            if ref in sensors:
                records.append({"id": aas.val(row, "RecordId"), "sensor": aas.resolve(self.env, ref)["idShort"],
                    "observed_at": aas.val(row, "ObservedAt"), "context": aas.val(row, "Context"),
                    "valid": aas.val(row, "Valid") == "true", "flow_lpm": float(aas.val(row, "Flow")),
                    "inlet_c": float(aas.val(row, "InletTemperature")), "outlet_c": float(aas.val(row, "OutletTemperature"))})
        return {"circuit": branch["idShort"], "sensor_refs": sensors,
                "flow_unit": aas.resolve(self.env, aas.modelref(("ConceptDescription", aas.BASE + "cd:Flow")))["embeddedDataSpecifications"][0]["dataSpecificationContent"]["unit"],
                "records": records}


def tool_list():
    result = []
    for name, (description, fields) in TOOLS.items():
        schema = {
            "type": "object", "properties": {k: {"type": t} for k, t in fields.items()},
            "required": list(fields), "additionalProperties": False}
        if name == "get_submodels":
            del schema["required"]
            schema["properties"]["value"] = {"type": "string", "description": "Legacy A2M process name"}
            schema["oneOf"] = [{"required": ["process_name"]}, {"required": ["value"]}]
        result.append({"name": name, "description": description, "inputSchema": schema})
    return result


def respond(repo, request):
    if not isinstance(request, dict):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid request"}}
    id_ = request.get("id")
    if id_ is None:
        return None
    reply = {"jsonrpc": "2.0", "id": id_}
    method = request.get("method")
    if method == "initialize":
        version = request.get("params", {}).get("protocolVersion")
        reply["result"] = {"protocolVersion": version if version in ("2024-11-05", "2025-03-26") else "2025-03-26",
            "capabilities": {"tools": {}}, "serverInfo": {"name": "a2m-diecast", "version": "1.0"}}
    elif method == "ping":
        reply["result"] = {}
    elif method == "tools/list":
        reply["result"] = {"tools": getattr(repo, "tool_list", tool_list)()}
    elif method == "tools/call":
        try:
            params = request["params"]
            data = repo.call(params["name"], params.get("arguments", {}))
            reply["result"] = {"content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False)}]}
        except (KeyError, ValueError, TypeError, StopIteration, RuntimeError) as error:
            reply["result"] = {"isError": True, "content": [{"type": "text", "text": str(error) or "Unresolved AAS reference"}]}
    else:
        reply["error"] = {"code": -32601, "message": "Unknown method"}
    return reply


def serve(repo):
    for raw in sys.stdin.buffer:
        try:
            request = json.loads(raw)
            reply = respond(repo, request)
        except (UnicodeError, json.JSONDecodeError):
            reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        if reply is not None:
            sys.stdout.buffer.write(json.dumps(reply, ensure_ascii=False).encode("utf-8") + b"\n")
            sys.stdout.buffer.flush()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--aas", required=True, type=Path)
    args = parser.parse_args()
    serve(Repository(json.loads(args.aas.read_text(encoding="utf-8-sig"))))


if __name__ == "__main__":
    main()
