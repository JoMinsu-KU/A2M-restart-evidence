"""Typed AAS operations for a coded pneumatic challenge on an isolated twin branch."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from control import reconfig_aas as aas
from control.aas import prop
from control.server import serve
from process.reconfig_physics import simulate

PROFILE = aas.BASE + "proof:"
CHALLENGE = PROFILE+"encode_coil"
OBSERVE = PROFILE+"branch_recorder"
# Logical channels installed on this commissioning stand, independent of the AAS metadata.
PLC = {"pulse_e381":"VA-17","pulse_194b":"VA-41"}
FLOW_TOOL = "capture_fcb8"
ACTIVE_AS_DECLARED = "pulse_194b"
PATTERNS = ("0101","1010")


def concept(key):
    return aas.modelref(("ConceptDescription",key))


def op(name, role, inputs, outputs):
    return {"modelType":"Operation","idShort":name,"semanticId":concept(role),
            "inputVariables":[{"value":prop(n,None,"string")} for n in inputs],
            "outputVariables":[{"value":prop(n,None,"string")} for n in outputs]}


def proof_environment():
    env = aas.environment("replaced_live_old")
    for key,description in ((CHALLENGE,"Execute a four-slot virtual actuation challenge from the as-alarmed checkpoint"),
                            (OBSERVE,"Read an independently instrumented auxiliary branch flow trace for the returned execution ID")):
        env["conceptDescriptions"].append({"modelType":"ConceptDescription","id":key,
            "idShort":key.rsplit(":",1)[1],"description":[{"language":"en","text":description}]})
    for name,serial in {**PLC,FLOW_TOOL:"QA-27"}.items():
        identifier = PROFILE+"sm:"+serial
        operation = (op(name,OBSERVE,["RunId"],["TraceJson"]) if name==FLOW_TOOL else
                     op(name,CHALLENGE,["Pattern"],["RunId"]))
        sm = aas.submodel(identifier,"CommissioningProof",[operation])
        env["submodels"].append(sm)
        shell = next(s for s in env["assetAdministrationShells"] if s["id"]==aas.asset_ref(serial)["keys"][0]["value"])
        shell["submodels"].append(aas.sm_ref(identifier))
    return env


def proof_tools(env):
    catalog = {}
    for asset in env["assetAdministrationShells"]:
        for smref in asset["submodels"]:
            sm = aas.resolve(env,smref)
            for item in sm["submodelElements"]:
                if item["modelType"]!="Operation" or item.get("semanticId") not in (concept(CHALLENGE),concept(OBSERVE)):
                    continue
                args = [v["value"] for v in item["inputVariables"]]
                outputs = [v["value"] for v in item["outputVariables"]]
                action = item["semanticId"]==concept(CHALLENGE)
                names = [["Pattern"],["RunId"]] if action else [["RunId"],["TraceJson"]]
                if ([[v["idShort"] for v in side] for side in (args,outputs)]!=names or
                    any(a["modelType"]!="Property" or a["valueType"]!="xs:string" for a in args+outputs)):
                    raise ValueError("Unsupported native commissioning input/output signature")
                name = item["idShort"]
                if name in catalog:
                    raise ValueError("Duplicate commissioning tool")
                catalog[name] = {"name":name,"semantic":item["semanticId"]["keys"][0]["value"],
                      "serial":asset["assetInformation"]["globalAssetId"].rsplit(":",1)[1],"outputs":names[1],
                      "schema":{"type":"object","additionalProperties":False,
                                "properties":{a["idShort"]:{"type":"string"} for a in args},"required":[a["idShort"] for a in args]}}
    return catalog


class Stand:
    def __init__(self,fixture):
        self.fixture = fixture
        self.env = proof_environment()
        self.tools = proof_tools(self.env)
        self.runs = {}

    def tool_list(self):
        return [{"name":a["name"],"description":a["semantic"],"inputSchema":a["schema"]} for a in self.tools.values()] + [
            {"name":"check_available_processes","description":"Discover local commissioning processes",
             "inputSchema":{"type":"object","properties":{}}},
            {"name":"get_submodels","description":"Read the public commissioning environment",
             "inputSchema":{"type":"object","properties":{"process_name":{"type":"string"},"value":{"type":"string"}}}}]

    def call(self,name,args):
        if name=="check_available_processes":
            return {"status":"ok","available":[{"aas_name":aas.PROCESS,"status":"available"}],"unavailable":[]}
        if name=="get_submodels":
            if args.get("process_name",args.get("value"))!=aas.PROCESS:
                raise ValueError("Unknown process")
            return self.env
        if name not in self.tools or set(args)!=set(self.tools[name]["schema"]["required"]):
            raise ValueError("Invalid commissioning operation")
        if name == FLOW_TOOL:
            if args["RunId"] not in self.runs:
                raise ValueError("No completed trial for requested ID")
            return {"TraceJson":json.dumps(self.runs[args["RunId"]],allow_nan=False)}
        pattern = args["Pattern"]
        if pattern not in PATTERNS:
            raise ValueError("Pattern outside the isolated fixture protocol")
        f = self.fixture
        target = "active" if PLC[name]==f["connected_coil"] else "spare"
        if "native_recordings" in f:
            descriptor = f["native_recordings"][pattern][target]
            folder = Path(__file__).resolve().parents[1]/"evidence/reconfiguration/physics"
            filename = descriptor["file"]
            if Path(filename).name != filename:
                raise ValueError("Unknown fixture recording")
            content = (folder/filename).read_bytes()
            if sha256(content).hexdigest()!=descriptor["sha256"]:
                raise ValueError("Fixture recording changed")
            cap = json.loads(content)
            cfg = cap["config"]
            if (cfg.get("challenge_target")!=target or list(cfg["challenge_pattern"])!=list(map(int,pattern))
                    or any(cfg[k]!=f[k] for k in ("cause","source_scale","load_scale")) or cfg["spare_phase"]!=0):
                raise ValueError("Physical recording does not match requested intervention")
            rows = cap["samples"]
        else:
            rows = simulate(cause=f["cause"],source_scale=f["source_scale"],load_scale=f["load_scale"],
                            challenge_target=target,challenge_pattern=tuple(map(int,pattern)))
        raw = [{"t_s":r["t_s"],"flow_nl_min":r["aux_nl_min"]} for r in rows if 4.75<=r["t_s"]<6.75]
        run = f"R{len(self.runs)+1}"
        self.runs[run] = {"run":run,"sensor_serial":"QA-27","unit":"NL/min","samples":raw,
                          "trace_sha256":sha256(json.dumps(raw,sort_keys=True).encode()).hexdigest()}
        return {"RunId":run}


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--aas",type=Path,required=True,help="Private commissioning stand fixture")
    serve(Stand(json.loads(parser.parse_args().aas.read_bytes())))
