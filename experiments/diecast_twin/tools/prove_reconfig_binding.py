"""Can a planner tell two physically different stands with identical approved AAS exports apart?"""
import argparse
import asyncio
from copy import deepcopy
from hashlib import sha256
from itertools import product
import json
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from control.client import BlockingStdioClient, with_inspection_client
from control.reconfig_aas import PROCESS, discover
from control.reconfig_benchmark import graph_index, _tool_for
from control.reconfig_challenge import CHALLENGE, OBSERVE, PATTERNS, PROFILE, proof_tools, proof_environment
from tools.compare_meters import save_json

OUTPUT = ROOT/"evidence/reconfiguration/challenge"
MODULE = "control.reconfig_challenge"


def current_information(env):
    base = deepcopy(env)
    base["submodels"] = [s for s in base["submodels"] if not s["id"].startswith(PROFILE)]
    for shell in base["assetAdministrationShells"]:
        shell["submodels"] = [r for r in shell["submodels"] if not r["keys"][0]["value"].startswith(PROFILE)]
    return base


def plot_bits(samples):
    expected = [round(4.75+k/20,2) for k in range(40)]
    if [r["t_s"] for r in samples]!=expected:
        raise ValueError("Incomplete flow recorder response")
    if any(type(r["flow_nl_min"]) not in (float,int) or not math.isfinite(r["flow_nl_min"]) or r["flow_nl_min"]<0 for r in samples):
        raise ValueError("Invalid physical flow observation")
    levels = []
    for k in range(4):
        # Discard 0.25 s of transition, over four first-order spool time constants.
        chunk = [r["flow_nl_min"] for r in samples[k*10+5:k*10+10]]
        if min(chunk)>25.:
            levels.append("1")
        elif max(chunk)<5.:
            levels.append("0")
        else:
            levels.append("?")
    return "".join(levels)


def policy(send,catalog,method,pattern):
    processes = send("check_available_processes",{})
    process = processes["available"][0]["aas_name"]
    env = send("get_submodels",{"process_name":process})
    base = current_information(env)
    meta = discover(base) if method=="a2m_witness" else graph_index(base)
    current = meta["eligible_asset"]
    if current is None:
        raise ValueError("The approved AAS snapshot must identify one installed valve")
    ops = proof_tools(env)
    available = {t["name"]:t["inputSchema"] for t in catalog}
    if any(available.get(k)!=info["schema"] for k,info in ops.items()):
        raise ValueError("AAS and live capability catalogue disagree")
    coils = sorted((v for v in ops.values() if v["semantic"]==CHALLENGE),key=lambda v:v["serial"]!=current)
    flow_serial = meta["operations"][_tool_for(meta,"flow")]["asset"]
    recorder, = (v["name"] for v in ops.values() if v["semantic"]==OBSERVE and v["serial"]==flow_serial)
    if method=="kg_record_only":
        return {"declared":current,"selected":current,"decision":"accept_record","tests":[]}
    tests = []
    for operation in coils:
        result = send(operation["name"],{"Pattern":pattern})
        try:
            receipt = json.loads(send(recorder,{"RunId":result["RunId"]})["TraceJson"])
            if receipt["run"]!=result["RunId"] or receipt["sensor_serial"]!=ops[recorder]["serial"] or receipt["unit"]!="NL/min":
                raise ValueError("Unmatched independent recording")
            if sha256(json.dumps(receipt["samples"],sort_keys=True).encode()).hexdigest()!=receipt["trace_sha256"]:
                raise ValueError("Damaged independent trace")
            observed = plot_bits(receipt["samples"])
        except (ValueError,TypeError,KeyError) as error:
            tests.append({"operation":operation["name"],"candidate":operation["serial"],"requested":pattern,
                          "observed":None,"recorder":recorder,"rejected":str(error)})
            return {"declared":current,"selected":None,"decision":"hold_invalid_recording","tests":tests}
        tests.append({"operation":operation["name"],"candidate":operation["serial"],"requested":pattern,
                      "observed":observed,"recorder":recorder,"receipt":receipt})
        if observed == pattern:
            changed = operation["serial"]!=current
            return {"declared":current,"selected":operation["serial"],
                    "decision":"hold_reconcile_wiring" if changed else "verified_declared","tests":tests}
    return {"declared":current,"selected":None,"decision":"hold_no_physical_witness","tests":tests}


def cases():
    for idx,(cause,serial,variant,pattern) in enumerate(product(("normal","overlap","stuck"),("VA-41","VA-17"),(0,1),PATTERNS)):
        yield {"id":f"C{idx+1:02}","cause":cause,"connected_coil":serial,"source_scale":(1.,.97)[variant],
               "load_scale":(1.,1.02)[variant],"pattern":pattern}


def score(result,fixture):
    selected = result["selected"]
    responds = fixture["cause"]!="stuck"
    as_declared = fixture["connected_coil"]==result["declared"]
    ideal = ("verified_declared" if as_declared else "hold_reconcile_wiring") if responds else "hold_no_physical_witness"
    disposition = result["decision"]
    return {"responsive":responds,"wiring_agrees":as_declared,"selected_matches_private_wiring":selected==fixture["connected_coil"],
            "successful_identification":responds and selected==fixture["connected_coil"],
            "wrong_endpoint_claim":selected is not None and selected!=fixture["connected_coil"],
            "appropriate_disposition":disposition==ideal or (disposition=="accept_record" and responds and as_declared),
            "unwitnessed_acceptance":disposition=="accept_record","tests":len(result["tests"])}


def native_sources():
    index = {}
    for file in (OUTPUT.parent/"physics").glob("*.json"):
        content = file.read_bytes()
        record = json.loads(content)
        cfg = record.get("config",{})
        if not cfg.get("challenge_target") or cfg["spare_phase"]!=0 or cfg["hz"]!=240:
            continue
        key = (cfg["cause"],cfg["source_scale"],cfg["load_scale"])
        pattern = "".join(map(str,cfg["challenge_pattern"]))
        target = cfg["challenge_target"]
        both = index.setdefault(key,{}).setdefault(pattern,{})
        if target in both:
            raise ValueError("Duplicate native acquisition for an experimental condition")
        both[target] = {"file":file.name,"sha256":sha256(content).hexdigest()}
    return index


def run(native=False):
    folder = OUTPUT/"physx" if native else OUTPUT
    sources = native_sources() if native else {}
    methods = ("kg_record_only","kg_witness","a2m_witness")
    env = proof_environment()
    save_json(folder/"challenge-aas.json",env)
    save_json(folder/"protocol.json",{"cases":list(cases()),"methods":methods,"patterns":PATTERNS,
             "slot_start_s":4.75,"slot_period_s":.5,"proof":"last five 20 Hz samples per slot; all below 5 or all above 25 NL/min",
             "public_aas_sha256":sha256(json.dumps(env,sort_keys=True).encode()).hexdigest(),
             "input_source":"native Isaac Sim instrument replay" if native else "reduced-order live simulation",
             "scope":"separate non-production counterfactual from the same virtual checkpoint per addressed coil; only the evaluator knows the true wiring",
             "forecast":"graph and A2M with the same execution-and-verification protocol should agree"})
    results = []
    for fixture in cases():
        if native:
            fixture["native_recordings"] = sources[fixture["cause"],fixture["source_scale"],fixture["load_scale"]]
            if any(set(fixture["native_recordings"].get(p,()))!={"active","spare"} for p in PATTERNS):
                raise ValueError("Full native factorial has not been acquired")
        config = folder/"private"/(fixture["id"]+".json")
        save_json(config,fixture)
        for method in methods:
            with BlockingStdioClient(config,server_module=MODULE) as connection:
                result = policy(connection.call,connection.catalog,method,fixture["pattern"])
            results.append({"id":fixture["id"],"method":method,"result":result,"score":score(result,fixture)})
    summary = {}
    for method in methods:
        scores = [r["score"] for r in results if r["method"]==method]
        summary[method] = {"n":len(scores),**{k:sum(s[k] for s in scores) for k in scores[0]}}
    save_json(folder/"paired-trials.json",results)
    save_json(folder/"summary.json",summary)
    print(json.dumps(summary,indent=2))


async def with_original_client(native=False):
    checkout = Path.home()/"A2M"
    folder = OUTPUT/"physx" if native else OUTPUT
    refs = {}
    for case in ("C01","C05","C17"):
        fixture = json.loads((folder/"private"/(case+".json")).read_bytes())
        result = await with_inspection_client(folder/"private"/(case+".json"),checkout,
            lambda send,catalog:policy(send,catalog,"a2m_witness",fixture["pattern"]),server_module=MODULE)
        refs[case] = dict(result=result,score=score(result,fixture))
    save_json(folder/"original-a2m-client.json",{"upstream_module_sha256":sha256((checkout/"AI_Agent/Tool/mcp_client.py").read_bytes()).hexdigest(),
              "protocol":"original A2M discovery methods, FastMCP stdio with local simulated PLC", "cases":refs})
    print({k:v["result"]["decision"] for k,v in refs.items()})


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream",action="store_true")
    parser.add_argument("--native",action="store_true")
    args = parser.parse_args()
    if args.upstream:
        asyncio.run(with_original_client(args.native))
    else:
        run(args.native)
