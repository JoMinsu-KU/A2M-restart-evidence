"""Paired blinded live GPT evaluation on the same native captures, AAS and MCP service."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import random
import sys
from threading import Event

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from control.adapt_agent import AgentClient, ARMS, GUIDE, FINISH, READ, TRIAL, PHYSICAL_BUDGET, COMMISSIONING_NOTE
from tools.compare_meters import configuration, DEFAULT_ENV, save_json

HOME = ROOT/"evidence/adaptive"
PROFILES = ("position","branch","aggregate_trial","aggregate_locked")
FAULTS = ("normal","stuck","overlap")
SOURCE_FILES = ("control/adapt_agent.py","control/adapt_contract.py","control/adapt_tools.py",
                "tools/compare_adapt_agents.py","control/gpt_inspection.py")


def digest(data):
    return sha256(data).hexdigest()


def physical(profile,cause,variant,phase="baseline"):
    return HOME/"plant"/profile/f"{cause}-v{variant}-{phase}.json"


def cases():
    result = []
    for p,c,v in product(PROFILES,FAULTS,range(2)):
        result.append({"profile":p,"cause":c,"variant":v,"id":digest(f"adaptive-v1|{p}|{c}|{v}".encode())[:12]})
    return result


def schedule(repeats):
    tasks = list(product(cases(),ARMS,range(1,repeats+1)))
    random.Random(37015).shuffle(tasks)
    return tasks


def freeze(model,repeats,documented):
    from control.adapt_contract import environment
    files = [physical(s["profile"],s["cause"],s["variant"]) for s in cases()]
    files.extend(physical("aggregate_trial",c,v,"retime") for c,v in product(FAULTS,range(2)))
    protocol = {"model":model,"model_repeats":repeats,"documented":documented,
                "shared_commissioning_note":COMMISSIONING_NOTE if documented else None,
                "selector_choices":"Finite enumeration per installed operation kind for both arms" if documented else "Free string",
                "reasoning_effort":"low" if model.startswith("gpt-5") else None,
                "prompt":GUIDE,"tools":[READ,TRIAL,FINISH],"max_physical_attempts":PHYSICAL_BUDGET,
                "cases":cases(),"arms":ARMS,"schedule_seed":37015,
                "primary":"Cause or justified handoff supported by legitimate evidence on first completed autonomous session; no human in loop.",
                "secondary":"selected primitive operations, invalid attempts, physical cost (read 1, intervention 3), actual external model calls, normalized replay portability.",
                "comparison":"Both arms receive the same operations and AAS projection as built by the service, and the same receipt aliases. Only A2M adds typed intent binding, snapshot/window checks, normalization and a running ledger.",
                "source_sha256":{f:digest((ROOT/f).read_bytes()) for f in SOURCE_FILES},
                "native_sha256":{f.relative_to(HOME).as_posix():digest(f.read_bytes()) for f in files},
                "public_aas_sha256":{f"{p}-{v}":digest(json.dumps(environment(p,v),sort_keys=True).encode())
                                      for p,v in product(PROFILES,range(2))}}
    dest = HOME/"agents"/digest(json.dumps(protocol,sort_keys=True).encode())[:12]
    save_json(dest/"protocol.json",protocol)
    for source in SOURCE_FILES:
        snapshot = dest/"frozen-source"/source
        snapshot.parent.mkdir(parents=True,exist_ok=True)
        if not snapshot.exists():
            snapshot.write_bytes((ROOT/source).read_bytes())
    return dest


def run_trial(spec,arm,rep,key,model,dest,documented):
    from control.adapt_tools import NativeTransport
    from control.adapt_contract import catalogue, PROCESS
    p,c,v = (spec[k] for k in ("profile","cause","variant"))
    path = dest/arm/f"{spec['id']}-{rep}.json"
    if path.is_file():
        prior = json.loads(path.read_bytes())
        if prior["status"]=="completed":
            return prior
    with NativeTransport(p,c,v) as transport:
        catalog = transport.call("get_catalogue",{})
        if arm=="a2m_gpt":
            process = transport.call("check_available_processes",{})["available"][0]["aas_name"]
            if process!=PROCESS:
                raise ValueError("A2M registry returned a different process")
            native = transport.call("get_submodels",{"process_name":process})
            operations = catalogue(native)
            if operations!=catalog["operations"]:
                raise ValueError("Typed native operations do not match the shared public catalogue")
            catalog = {**catalog,"operations":operations}
        client = AgentClient(arm,transport.call,catalog,documented)
        result = client.execute(key,model)
        result.update(arm=arm,spec=spec,repeat=rep,attempts=client.attempts,physical_trace=client.physical,
                      raw_catalogue=catalog,public_task=client.task(),session_instructions=client.instructions(),callable_tools=client.catalog,
                      mcp_transport="local stdio",rpc=transport.receipts,human_actions=0)
        # Persist before closing the transport in case a sync client holds a temporary file.
        save_json(path,result)
    print(spec["id"],arm,rep,result["status"],result.get("error",{}).get("code",""),flush=True)
    return result


def collect(repeats,jobs,documented):
    key,model = configuration(DEFAULT_ENV)
    if not key:
        raise SystemExit("Configured OpenAI API key not available.")
    preflight(documented)
    dest = freeze(model,repeats,documented)
    fatal = Event()
    def worker(task):
        if fatal.is_set():
            return "skipped"
        s,a,r = task
        result = run_trial(s,a,r,key,model,dest,documented)
        if result.get("error",{}).get("code") in ("connection_error","invalid_api_key","insufficient_quota","model_not_found"):
            fatal.set()
        return result["status"]
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        statuses = Counter(pool.map(worker,schedule(repeats)))
    print(dest.name,dict(statuses))
    if statuses!={"completed":len(schedule(repeats))}:
        raise SystemExit("Some sessions did not complete; saved inputs and completed results can be resumed.")
    save_json(HOME/"agents"/("latest-documented.json" if documented else "latest.json"),{"directory":dest.name})


def preflight(documented=True):
    from control.adapt_tools import Stand
    for p,v,arm in product(PROFILES,range(2),ARMS):
        stand = Stand.from_case(p,"overlap",v)
        table = stand.call("get_catalogue",{})
        client = AgentClient(arm,stand.call,table,documented)
        meter = next(o["name"] for o in table["operations"] if o["role"]=="force")
        def call(name,args):
            schema = next(t["parameters"] for t in client.catalog if t["name"]==name)
            for field,value in args.items():
                if value not in schema["properties"][field].get("enum",[value]):
                    raise ValueError(f"Tool schema excludes valid {field} in {p}/{arm}")
            observed = client.call(name,args)
            if not observed.get("receipt_id"):
                raise ValueError(f"Preflight failed in {p}/{arm}")
            return observed
        call("read_signal",{"operation":meter,"trial":"baseline"})
        if p=="aggregate_trial":
            actuator = next(o["name"] for o in table["operations"] if o["kind"]=="trial")
            new = call("run_trial",{"operation":actuator})
            call("read_signal",{"operation":meter,"trial":new["trial"]})


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jobs",type=int,choices=range(1,13),default=8)
    parser.add_argument("--repeats",type=int,choices=(1,2),default=2)
    parser.add_argument("--documented",action="store_true")
    args = parser.parse_args()
    collect(args.repeats,args.jobs,args.documented)
