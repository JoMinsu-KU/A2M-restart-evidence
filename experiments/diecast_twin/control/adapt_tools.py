"""Shared adaptive inspection MCP service. No planner gets private physical case labels."""
import argparse
from contextlib import AbstractContextManager
import json
import math
from pathlib import Path

from .adapt_contract import CONFIGURATION, PROCESS, PROFILES, TRIAL_PROFILES, VARIANTS, WINDOW, catalogue, endpoint, environment
from .client import BlockingStdioClient
from .reconfig_mcp import digest
from .server import serve


ROOT = Path(__file__).resolve().parents[1]
PLANT = ROOT/"evidence/adaptive/plant"
EXPORT = ROOT/"evidence/adaptive/aas"
# Physical addressing is a separate, private commissioning input; it is never returned.
WIRING = {
    "local_cmd":"aux_command", "local_position":"aux_spool", "local_flow":"aux_nl_min",
    "common_flow":"common_nl_min", "proof_force":"loadcell_n", "grip_enable":"command_echo",
    "old_position":"spare_spool", "old_command":"spare_command", "retime":"retime",
}
ACQUISITIONS = ("normal","stuck","overlap")


def load_capture(profile,cause,variant,action,folder=PLANT):
    if profile not in CONFIGURATION or cause not in ACQUISITIONS or type(variant) is not int or variant not in VARIANTS or action not in ("baseline","retime"):
        raise ValueError("Unknown commissioning case")
    file = Path(folder)/profile/f"{cause}-v{variant}-{action}.json"
    return json.loads(file.read_bytes())["samples"]


def compact_catalog(env):
    return {"window_s":list(WINDOW),"operations":catalogue(env),"snapshot_sha256":digest(env)}


def _schema(name, description, params):
    return {"name":name,"description":description,"inputSchema":{"type":"object",
            "properties":{p:{"type":"string"} for p in params},"required":list(params),"additionalProperties":False}}


def tool_list():
    return [_schema("get_aas","Read the complete public IDTA AAS environment.",()),
            _schema("get_catalogue","Read public AAS operations, instruments, scopes, source, unit, status and cost.",()),
            _schema("run_trial","Run a registered reversible virtual schedule operation and return a paired trial handle.",("operation",)),
            _schema("read_signal","Read synchronized calibrated 5–6 s observations for an operation and trial. The initial trial handle is baseline.",("operation","trial")),
            _schema("check_available_processes","Discover the same local process through the original A2M interface.",()),
            {"name":"get_submodels","description":"Read the same complete AAS through native A2M discovery.",
             "inputSchema":{"type":"object","properties":{"process_name":{"type":"string"},"value":{"type":"string"}},
                            "oneOf":[{"required":["process_name"]},{"required":["value"]}],"additionalProperties":False}}]


def _calibrated(value,role,unit):
    if not isinstance(value,(bool,int,float)) or not math.isfinite(value):
        raise ValueError("Nonfinite physical observable")
    if role=="position" and unit=="%":
        return float(round(value*100))
    if role=="position":
        return round(float(value),2)
    return float(round(value))


def _summary(values,unit,role):
    # Summary indicators and individual readings share the published instrument resolution.
    return round(sum(values)/len(values),2 if role=="position" and unit=="1" else 0)


class Stand:
    def __init__(self,profile,variant,baseline,retimed=None,public=None):
        self.env = environment(profile,variant) if public is None else public
        public_table = compact_catalog(self.env)
        self.snapshot_hash = public_table["snapshot_sha256"]
        self.operations = {r["name"]:r for r in public_table["operations"]}
        self.wiring = {endpoint(k,variant):WIRING[k] for k in CONFIGURATION[profile]}
        if set(self.wiring)!=set(self.operations):
            raise ValueError("Registry and physical stand disagree on installed endpoints")
        self.baseline = baseline
        self.retimed = retimed
        self.trials = {"baseline":baseline}
        self.receipts = []

    @classmethod
    def from_case(cls,profile,cause,variant,folder=PLANT,public=None):
        before = load_capture(profile,cause,variant,"baseline",folder)
        after = load_capture(profile,cause,variant,"retime",folder) if profile in TRIAL_PROFILES else None
        return cls(profile,variant,before,after,public=public)

    def tool_list(self):
        return tool_list()

    def _receipt(self,payload):
        value = dict(payload,snapshot_sha256=self.snapshot_hash)
        value["receipt_id"] = digest(value)
        self.receipts.append(value)
        return dict(value)

    def call(self,name,args=None):
        args = {} if args is None else args
        if name=="get_aas" and not args:
            return self.env
        if name=="get_catalogue" and not args:
            return compact_catalog(self.env)
        if name=="check_available_processes" and not args:
            return {"status":"ok","available":[{"aas_name":PROCESS,"status":"available"}],"unavailable":[]}
        if name=="get_submodels" and args in ({"value":PROCESS},{"process_name":PROCESS}):
            return self.env
        if not isinstance(args,dict) or args.get("operation") not in self.operations:
            raise ValueError("Unknown registered operation")
        op = self.operations[args["operation"]]
        meta = {k:op[k] for k in ("role","scope","source","independent","unit","serial","status","cost")}
        meta.update(operation=op["name"],window_s=list(WINDOW))
        if name=="run_trial" and set(args)=={"operation"} and op["kind"]=="trial":
            if op["status"]!="current" or self.retimed is None:
                raise ValueError("A matched proof trial is not permitted on this stand")
            self.trials["R1"] = self.retimed
            return self._receipt({**meta,"trial":"R1","baseline":"baseline",
                                  "change":"shift A auxiliary-blow demand after B hold","held":["B grip demand","air supply set point","load setting"]})
        if name!="read_signal" or set(args)!={"operation","trial"} or op["kind"]!="read":
            raise ValueError("Operation cannot be executed through this tool")
        trial = args["trial"]
        if trial not in self.trials:
            raise ValueError("Unknown or not yet acquired trial")
        physical = self.wiring[op["name"]]
        values = [(r["t_s"],_calibrated(r[physical],op["role"],op["unit"]))
                  for r in self.trials[trial] if WINDOW[0]<=r["t_s"]<=WINDOW[1]]
        if [t for t,_ in values]!=[5.+i/20 for i in range(21)]:
            raise ValueError("Incomplete physical proof window")
        samples = [y for _,y in values]
        return self._receipt({**meta,"trial":trial,"samples":len(values),"min":min(samples),"max":max(samples),
                              "mean":_summary(samples,op["unit"],op["role"]),"observations_sha256":digest(values)})


class NativeTransport(AbstractContextManager):
    """Real JSON-RPC over OS pipes. Only the private child receives the capture selector."""
    def __init__(self,profile,cause,variant,folder=PLANT):
        self.profile,self.cause,self.variant = profile,cause,variant
        self.snapshot = EXPORT / f"{profile}-v{variant}.json"
        self.opts = ["--profile",profile,"--cause",cause,"--variant",str(variant),"--plant",str(Path(folder).resolve())]
        self.receipts = []

    def __enter__(self):
        self.client = BlockingStdioClient(self.snapshot,server_module="control.adapt_tools",server_options=self.opts)
        self.client.__enter__()
        self.catalog = self.client.catalog
        return self

    def call(self,name,args=None):
        args = {} if args is None else args
        result = self.client.call(name,args)
        self.receipts.append({"name":name,"args":args,"sequence":self.client.sequence,"result_sha256":digest(result)})
        return result

    def __exit__(self,*exc):
        return self.client.__exit__(*exc)


if __name__=="__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--aas",type=Path,required=True)
    p.add_argument("--profile",choices=PROFILES,required=True)
    p.add_argument("--cause",choices=ACQUISITIONS,required=True)
    p.add_argument("--variant",type=int,choices=[0,1],required=True)
    p.add_argument("--plant",type=Path,default=PLANT)
    opts = p.parse_args()
    serve(Stand.from_case(opts.profile,opts.cause,opts.variant,opts.plant,public=json.loads(opts.aas.read_bytes())))
