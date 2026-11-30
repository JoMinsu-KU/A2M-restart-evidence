"""A2M's discovery and submodel calls open a read-only meter inspection session."""
import argparse
import json
from pathlib import Path

from .cooling import PROCESS
from .meter_inspection import ToolSession
from .server import Repository, serve, tool_list


ROOT = Path(__file__).resolve().parents[1]
FINISH = "submit_inspection"


class MeterRepository:
    def __init__(self, public_snapshot, budget):
        self.session = ToolSession(public_snapshot, budget=budget)
        self.registry = Repository(json.loads((ROOT / "assets/aas/cell.json").read_text(encoding="utf-8")))

    def tool_list(self):
        catalog = [s for s in tool_list() if s["name"] in ("check_available_processes", "get_submodels")]
        catalog.extend({"name": s["name"], "description": s["description"], "inputSchema": s["parameters"]}
                       for s in self.session.catalog)
        catalog.append({"name": FINISH, "description": "Submit the inspection recommendation and check its evidence.",
                        "inputSchema": {"type":"object", "properties":{
                            "action":{"type":"string"}, "evidence_ids":{"type":"array","items":{"type":"string"}},
                            "reason":{"type":"string"}}, "required":["action","evidence_ids","reason"],
                            "additionalProperties":False}})
        return catalog

    def call(self, name, args):
        if name == "check_available_processes":
            return self.registry.call(name, args)
        if name == "get_submodels":
            # Both arms discover the original process shell. Historical readings
            # in the base commissioning model are outside this trial.
            sm = self.registry.call(name, args)
            return {"process":PROCESS, "id":sm["id"], "idShort":sm["idShort"],
                    "available_inspections":[s["name"] for s in self.session.catalog]}
        if name == FINISH:
            return self.session.finish(**args)
        return self.session.call(name, args)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--aas", type=Path, required=True, help="Public acquisition snapshot")
    parser.add_argument("--budget", type=int, required=True)
    args = parser.parse_args()
    serve(MeterRepository(json.loads(args.aas.read_text(encoding="utf-8-sig")), args.budget))
