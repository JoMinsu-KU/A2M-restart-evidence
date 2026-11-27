"""Simulator-only MCP server. The process receives public observation files; no reference label."""
import argparse
import json
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))

from finite.native_contract import start_packet, tool_packet, signature
VERSION="a2m-di-reading/1"
def aas_environment(start):
    sid="urn:a2m:di:submodel:inspection"
    properties=[("ProcessName","Inspection"),("Target",start["target"]),("PrimaryRead","fresh_read"),
                ("IndependentTest",",".join(start["allowed_tests"])),("PublicActionContract",json.dumps(start["contract"],sort_keys=True))]
    sm={"modelType":"Submodel","idShort":"Inspection","id":sid,"submodelElements":[
        {"modelType":"Property","idShort":key,"valueType":"xs:string","value":v} for key,v in properties]}
    shell={"modelType":"AssetAdministrationShell","id":"urn:a2m:di:shell","idShort":"InspectionCell",
           "assetInformation":{"assetKind":"Instance","globalAssetId":"urn:a2m:di:asset:study"},
           "submodels":[{"type":"ModelReference","keys":[{"type":"Submodel","value":sid}]}]}
    return {"assetAdministrationShells":[shell],"submodels":[sm]}

class Repository:
    def __init__(self, observation, family, path=None):
        self.observation=observation
        self.path=path
        self.start=start_packet(observation,family)
        self.env=aas_environment(self.start)
        self.catalog=("check_available_processes","get_submodels","read","fresh_read",*self.start["allowed_tests"])
        self.cache={}
        self.probes=0
    def call(self,name,args):
        if name not in self.catalog or set(args)!={"request_id"}: raise ValueError("operation or argument not in public catalog")
        rid=args["request_id"]
        if not isinstance(rid,str) or len(rid)>100 or not rid:raise ValueError("invalid request ID")
        if rid in self.cache:
            old,response=self.cache[rid]
            if old!=name:raise ValueError("request ID conflicts with previous operation")
            return response
        if name=="check_available_processes": out={"available":["InspectionCell"]}
        elif name=="get_submodels": out={"aas":self.env,"start":self.start}
        else:
            current=self.observation
            if self.probes and name!="read" and self.path is not None:
                prefix_path=self.path.parent.parent/("prefix"+str(self.probes))/self.path.parent.name/self.path.name
                current=json.loads(prefix_path.read_bytes())
            if name in self.start["allowed_tests"]:
                if self.probes>=8: raise ValueError("diagnostic budget exhausted")
                self.probes+=1
            out=tool_packet(current,name)
        response={"version":VERSION,"request_id":rid,"tool":name,"data":out,"public_content_sha256":signature(out)}
        self.cache[rid]=(name,response)
        return response
    def dispatch(self,rpc):
        method=rpc["method"]
        if method=="initialize":
            return {"protocolVersion":"2025-03-26","capabilities":{"tools":{}},"serverInfo":{"name":"DI isolated manufacturing inspection","version":VERSION}}
        if method=="tools/list":
            return {"tools":[{"name":t,"description":"Read declared configuration or capture the named simulated observation.",
                              "inputSchema":{"type":"object","properties":{"request_id":{"type":"string"}},"required":["request_id"],"additionalProperties":False}}
                             for t in self.catalog]}
        if method=="tools/call":
            try:
                result=self.call(rpc["params"]["name"],rpc["params"]["arguments"])
                return {"content":[{"type":"text","text":json.dumps(result,ensure_ascii=False)}],"isError":False}
            except (KeyError,ValueError) as exc:
                return {"content":[{"type":"text","text":str(exc)}],"isError":True}
        raise ValueError("unknown MCP method")

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--observation",type=Path,required=True);p.add_argument("--family",required=True)
    args=p.parse_args()
    rep=Repository(json.loads(args.observation.read_bytes()),args.family,args.observation)
    for line in sys.stdin.buffer:
        req=json.loads(line)
        if "id" not in req:continue
        out={"jsonrpc":"2.0","id":req["id"]}
        try: out["result"]=rep.dispatch(req)
        except (ValueError,KeyError,TypeError) as exc: out["error"]={"code":-32602,"message":str(exc)}
        sys.stdout.buffer.write(json.dumps(out,ensure_ascii=False).encode()+b"\n")
        sys.stdout.buffer.flush()
