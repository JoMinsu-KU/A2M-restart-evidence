"""Read-only A2M MCP endpoint for one two-line shift handover."""
import argparse
import json
from pathlib import Path

from .line_benchmark import ACTIONS, LineSession
from .server import serve, tool_list


PROCESS = "TwoLineUtilityCell"
FINISH = "submit_line_decisions"
DECISION = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": list(ACTIONS)},
        "evidence_ids": {"type": "array", "items": {"type": "string"}},
        "reason": {"type": "string", "description": "Give the grounds or identify the specific unresolved field for the operator."},
    },
    "required": ["action", "evidence_ids", "reason"],
    "additionalProperties": False,
}
FINISH_TOOL = {
    "type": "function", "name": FINISH, "strict": True,
    "description": "Return a separate, evidence-cited recommendation for each line.",
    "parameters": {"type": "object", "properties": {"A": DECISION, "B": DECISION},
                   "required": ["A", "B"], "additionalProperties": False},
}


class LineRepository:
    def __init__(self, public, budget):
        self.session = LineSession(public, budget=budget)
        env = public["aas_environment"]
        self.shell, = [shell for shell in env["assetAdministrationShells"] if shell["idShort"] == PROCESS]
        self.submodels = [{"id": sm["id"], "idShort": sm["idShort"]} for sm in env["submodels"]
                          if any(ref["keys"][0]["value"] == sm["id"] for ref in self.shell["submodels"])]

    def tool_list(self):
        discovery = [t for t in tool_list() if t["name"] in ("check_available_processes", "get_submodels")]
        return discovery + [{"name": t["name"], "description": t["description"], "inputSchema": t["parameters"]}
                            for t in [*self.session.catalog, FINISH_TOOL]]

    def call(self, name, args):
        if name == "check_available_processes" and args == {}:
            return {"available": [{"aas_name": self.shell["idShort"], "id": self.shell["id"]}], "unavailable": []}
        if name == "get_submodels":
            if args not in ({"value": PROCESS}, {"process_name": PROCESS}):
                raise ValueError("Unknown process")
            return {"process": PROCESS, "submodels": self.submodels, "brief": self.session.brief, "budget": self.session.budget,
                    "available_inspections": [t["name"] for t in self.session.catalog]}
        if name == FINISH:
            return self.session.finish(args)
        return self.session.call(name, args)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--aas", type=Path, required=True)
    parser.add_argument("--budget", type=int, required=True)
    args = parser.parse_args()
    public = json.loads(args.aas.read_text(encoding="utf-8"))
    serve(LineRepository(public, args.budget))
