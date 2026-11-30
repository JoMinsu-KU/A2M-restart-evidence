"""Inspect the physical station behind each AAS operation and record native A2M parity."""
import argparse
import asyncio
from hashlib import sha256
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from control.adapt_contract import PROCESS, PROFILES
from control.adapt_tools import NativeTransport, Stand, PLANT, EXPORT
from control.client import with_inspection_client
from tools.compare_meters import save_json


# Independent station/quantity interpretation of physical locations in the USD readback.
PORTS = {"/World/ProofRig/LoadCell":("gripper","force"),"/World/Ports/BController":("gripper","command_echo"),
         "/World/ProofRig/SpareSpool":("spare","position"),"/World/Ports/SpareCoil":("spare","command"),
         "/World/Ports/AuxCoil":("aux","command"),"/World/ProofRig/ActiveSpool":("aux","position"),
         "/World/Ports/AuxOutlet":("aux","flow"),"/World/Ports/HeaderSupply":("header","flow")}


def audit():
    records = []
    same_when_locked = {}
    for layout in PROFILES:
        folder = PLANT/layout
        survey = json.loads((folder/"survey.json").read_bytes())
        if sha256((folder/survey["source"]).read_bytes()).hexdigest()!=survey["source_sha256"]:
            raise ValueError("Survey no longer describes acquisition USD")
        for variant in (0,1):
            observed = {}
            for cause in ("normal","stuck","overlap"):
                service = Stand.from_case(layout,cause,variant)
                with NativeTransport(layout,cause,variant) as live:
                    env = live.call("get_aas",{})
                    catalog = live.call("get_catalogue",{})
                    if (env!=service.call("get_aas",{}) or catalog!=service.call("get_catalogue",{}) or
                            env!=json.loads(live.snapshot.read_bytes())):
                        raise ValueError("Public commissioning information differs across transports")
                    signals = []
                    trials = [op for op in catalog["operations"] if op["kind"]=="trial"]
                    if bool(trials)!=survey["retime_permitted"]:
                        raise ValueError("Permitted AAS test inconsistent with stand interlock")
                    testids = ["baseline"]
                    if trials:
                        args = {"operation":trials[0]["name"]}
                        issued = live.call("run_trial",args)
                        if issued!=service.call("run_trial",args):
                            raise ValueError("Mismatched trial handle")
                        testids.append(issued["trial"])
                    baseline = {}
                    for op in catalog["operations"]:
                        if op["kind"]!="read":
                            continue
                        channel,sensor = next((key,s) for key,s in survey["sensors"].items()
                                      if s["serial"]==op["serial"] and PORTS[s["physical_port"]]==(op["scope"],op["role"]))
                        for trial in testids:
                            args = {"operation":op["name"],"trial":trial}
                            packet = live.call("read_signal",args)
                            if packet!=service.call("read_signal",args):
                                raise ValueError("Mismatched stdio and memory observations")
                            raw = service.trials[trial]
                            samples = [r[channel]*(100 if op["unit"]=="%" else 1) for r in raw if 5<=r["t_s"]<=6]
                            if len(samples)!=21 or any(abs(packet[k]-func(samples))>1e-8 for k,func in (("min",min),("max",max))):
                                raise ValueError("Physical signal source mismatch")
                            signals.append({"trial":trial,"operation":op["name"],"receipt_id":packet["receipt_id"],
                                            "native_sensor_prim":sensor["prim"],"physical_port":sensor["physical_port"]})
                            if trial=="baseline":
                                baseline[op["name"]]=packet
                    observed[cause]=baseline
                    records.append({"layout":layout,"variant":variant,"cause":cause,"jsonrpc_calls":len(live.receipts),
                                    "signals":signals})
            if layout in ("aggregate_trial","aggregate_locked"):
                equal = observed["overlap"]==observed["stuck"]
                same_when_locked[f"{layout}-v{variant}"]=equal
                if not equal:
                    raise ValueError("A passive channel or public digest discloses the ambiguous physical state")
    save_json(EXPORT/"physical-contract-audit.json",{"release_scope":"All exposed operations and measurable states, independent USD location + raw extrema and identical OS-pipe vs in-process packets.",
             "episodes":records,"passive_observation_equality_stuck_vs_overlap":same_when_locked})
    print("Verified",len(records),"case/catalog combinations and",sum(len(r["signals"]) for r in records),"measurement receipts.")


async def original():
    checkout = Path.home()/"A2M"
    output = []
    for layout in ("position","branch","aggregate_trial","aggregate_locked"):
        case = NativeTransport(layout,"overlap",1)
        def inspect(send,tools):
            discovery = send("check_available_processes",{})
            if discovery["available"][0]["aas_name"]!=PROCESS:
                raise ValueError("Unexpected upstream process registration")
            env = send("get_submodels",{"process_name":PROCESS})
            if env!=json.loads(case.snapshot.read_bytes()):
                raise ValueError("Upstream client discovered a different AAS")
            projection = send("get_catalogue",{})
            force = next(o["name"] for o in projection["operations"] if o["role"]=="force")
            signals = [send("read_signal",{"operation":force,"trial":"baseline"})]
            trials = [o["name"] for o in projection["operations"] if o["kind"]=="trial"]
            if trials:
                trial = send("run_trial",{"operation":trials[0]})
                signals.append(trial)
                signals.append(send("read_signal",{"operation":force,"trial":trial["trial"]}))
            return {"layout":layout,"snapshot_sha256":projection["snapshot_sha256"],"discovery":discovery,"signals":signals}
        result = await with_inspection_client(case.snapshot,checkout,inspect,server_module="control.adapt_tools",server_options=case.opts)
        output.append(result)
    save_json(EXPORT/"upstream-replay.json",{"integration":"original upstream A2M discovery methods + FastMCP stdio, local simulated devices",
             "upstream_sha256":sha256((checkout/"AI_Agent/Tool/mcp_client.py").read_bytes()).hexdigest(),"cases":output})
    print("Confirmed upstream A2M routing and matching public AAS for",len(output),"layouts")


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream",action="store_true")
    if parser.parse_args().upstream:
        asyncio.run(original())
    else:
        audit()
