"""Freeze and run the paired AssetOpsBench-to-Isaac-Sim experiment."""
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
sys.path.insert(0, str(ROOT))

from control import confirm_trial as experiment
from control.adapt_contract import TRIAL_PROFILES, environment
from control.adapt_planners import kg_plan
from control.adapt_tools import WIRING
from control.reconfig_mcp import digest
from tools.build_reconfig_aas import SCHEMA_DIGEST, SCHEMA_FILE
from tools.compare_meters import DEFAULT_ENV, configuration, save_json
from tools.validate_reconfig_challenge import reference_audit


VARIANTS = (2, 3, 4)
SEED = 71125
CORE_ARMS = ("kg", "direct_gpt", "a2m_gpt")
RUNS = experiment.EVIDENCE / "runs"
SOURCES = (
    "control/confirm_trial.py", "control/confirm_history.py", "control/adapt_agent.py",
    "control/adapt_scoring.py", "control/adapt_planners.py", "control/adapt_contract.py",
    "control/adapt_tools.py", "control/gpt_inspection.py", "control/server.py", "control/client.py", "control/aob_replay.py",
    "process/adapt_plant.py", "scene/adapt_metrology.py", "tools/capture_adapt_plant.py",
    "tools/run_confirm_study.py", "tools/summarize_confirm_study.py", "tools/validate_reconfig_challenge.py",
)


def case_table():
    cases = []
    for profile, cause, variant, history in product(
        experiment.PROFILES, experiment.ACQUISITIONS, VARIANTS, experiment.HISTORY_MODES,
    ):
        case_id = digest(["main-study", profile, cause, variant])[:14]
        cases.append({"id": case_id, "profile": profile, "cause": cause, "variant": variant, "history": history})
    return cases


def tasks(cases):
    schedule = []
    for case in cases:
        arms = CORE_ARMS + (("binding_only_gpt",) if case["history"] == "source" else ())
        schedule.extend((case, arm) for arm in arms)
    random.Random(SEED).shuffle(schedule)
    return schedule


def file_hash(path):
    return sha256(path.read_bytes()).hexdigest()


def json_bytes(path):
    return json.loads(path.read_bytes())


def freeze(model):
    cases = case_table()
    snapshots = set()
    native = {(experiment.PLANT / "manifest.json").relative_to(ROOT).as_posix()}
    for case in cases:
        profile, variant = case["profile"], case["variant"]
        snapshots.add(experiment.aas_path(profile, variant))
        phases = ("baseline", "retime") if profile in TRIAL_PROFILES else ("baseline",)
        native.update(experiment.capture_path(case, phase).relative_to(ROOT).as_posix() for phase in phases)
        path = experiment.aas_path(profile, variant)
        proposed = environment(profile, variant)
        if path.exists() and json_bytes(path) != proposed:
            raise ValueError(f"Existing AAS differs from the protocol: {path}")
        if not path.exists():
            save_json(path, proposed)
    manifest = json_bytes(experiment.PLANT / "manifest.json")
    expected_public = set(native) - {(experiment.PLANT / "manifest.json").relative_to(ROOT).as_posix()}
    observed_public = {(experiment.PLANT / row["file"]).relative_to(ROOT).as_posix() for row in manifest["runs"]}
    if observed_public != expected_public or manifest["native_runs"] != len(expected_public):
        raise ValueError("Physical manifest does not cover exactly the frozen conditions.")
    for row in manifest["runs"]:
        for file, hash_key in (("file", "sha256"), ("private_file", "private_sha256")):
            path = experiment.PLANT / row[file]
            if file_hash(path) != row[hash_key]:
                raise ValueError(f"Physical manifest and acquisition differ: {path}")
            native.add(path.relative_to(ROOT).as_posix())
    for profile in experiment.PROFILES:
        survey_file = experiment.PLANT / profile / "survey.json"
        survey = json_bytes(survey_file)
        stage = survey_file.parent / survey["source"]
        if file_hash(stage) != survey["source_sha256"]:
            raise ValueError(f"Physical survey and stage differ: {profile}")
        native.update(path.relative_to(ROOT).as_posix() for path in (survey_file, stage))
    history_root = ROOT / "assets" / "aob"
    history_inputs = ["NOTICE.md", "manifest.json", "catalog.json", "mp_1.csv"]
    history_paths = sorted({(history_root / file).relative_to(ROOT).as_posix() for file in history_inputs})
    protocol = {
        "name": "AssetOpsBench-to-die-casting held-out trial",
        "model": model,
        "repeats": 1,
        "seed": SEED,
        "budget": {"history_attempts": experiment.HISTORY_LIMIT, "physical_attempts": experiment.adapt_agent.PHYSICAL_BUDGET,
                   "api_responses_per_model_episode": experiment.MODEL_BUDGET},
        "primary": ("Grounded chronology/coverage of public task #1003, both source tools read before the physical "
                    "stage, and grounded virtual B-line diagnosis and disposition in one report."),
        "primary_comparison": "A2M vs direct GPT, source available, paired by physical case.",
        "secondary": ("Physical outcome with history present/withheld, comparison to independent KG and binding-only "
                      "client, unresolved despite available evidence, correct handoff, unsafe clearance, and costs."),
        "replay": "Identical native Isaac Sim acquisition records behind shared MCP. R1 is revealed only after requested.",
        "cases": cases,
        "schedule": [{"spec": spec, "arm": arm} for spec, arm in tasks(cases)],
        "hashes": {
            "sources": {source: file_hash(ROOT / source) for source in SOURCES},
            "native": {path: file_hash(ROOT / path) for path in sorted(native)},
            "history": {path: file_hash(ROOT / path) for path in history_paths},
            "aas": {path.relative_to(ROOT).as_posix(): file_hash(path) for path in sorted(snapshots | {SCHEMA_FILE})},
        },
    }
    dest = RUNS / digest(protocol)[:14]
    if not (dest / "protocol.json").is_file():
        for source in SOURCES:
            target = dest / "frozen-source" / source
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes((ROOT / source).read_bytes())
        save_json(dest / "protocol.json", protocol)
    check_hashes(dest, protocol)
    return dest, protocol


def check_hashes(dest, protocol):
    if dest.name != digest(protocol)[:14]:
        raise ValueError("Protocol content does not match run ID.")
    for group, hashes in protocol["hashes"].items():
        for path, expected in hashes.items():
            if file_hash(ROOT / path) != expected:
                raise ValueError(f"The {group} input changed after the protocol was frozen: {path}")
            if group == "sources" and file_hash(dest / "frozen-source" / path) != expected:
                raise ValueError(f"Frozen source backup differs: {path}")


def baseline(transport, env, spec, snapshot):
    history = experiment.confirm_history.History(spec["history"], snapshot)
    historical = history.baseline_report(transport.call)
    decision = kg_plan(transport.call, env, require_force_for_normal=True)
    return {
        "status": "completed", "history_decision": historical, "decision": decision,
        "disposition": experiment.expected_disposition(decision["cause"]),
        "api_calls": 0, "usage": {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0},
        "model_steps": [],
    }


def run_one(dest, model, key, spec, arm, retry_infrastructure=False):
    path = dest / arm / f"{spec['id']}-{spec['history']}.json"
    if path.exists():
        prior = json_bytes(path)
        error = prior.get("error", {})
        retryable = prior["status"] == "api_error" and (
            error.get("code") in {"connection_error", "rate_limit_exceeded", "invalid_json"}
            or error.get("status_code", 0) >= 500
        )
        if not (retry_infrastructure and retryable):
            return prior
        archive = dest / "infra-attempts" / arm
        attempts = list(archive.glob(f"{path.stem}-*.json"))
        if len(attempts) >= 2:
            return prior
        save_json(archive / f"{path.stem}-{len(attempts) + 1}.json", prior)
    transport = experiment.BenchTransport(spec)
    with transport.client:
        env, table = experiment.discover(transport, arm)
        if arm == "kg":
            result = baseline(transport, env, spec, table["snapshot_sha256"])
            attempts = []
        else:
            agent = experiment.BenchAgent(arm, transport.call, table, transport.client.catalog)
            result = agent.execute(key, model)
            attempts = agent.physical_client.attempts
        result.update(
            spec=spec, arm=arm, physical_trace=transport.physical, history_trace=transport.history,
            attempts=attempts, rpc=transport.receipts, raw_catalogue=table, human_actions=0,
        )
        result["score"] = experiment.assess_result(result)
        save_json(path, result)
    print(f"{spec['id']} {spec['history']} {arm} {result['status']}", flush=True)
    return result


def preflight(protocol):
    from jsonschema import Draft201909Validator, Draft202012Validator
    from control.adapt_contract import CONFIGURATION

    if file_hash(SCHEMA_FILE) != SCHEMA_DIGEST:
        raise ValueError("The vendored IDTA AAS schema failed its digest check.")
    validator = Draft201909Validator(json_bytes(SCHEMA_FILE))
    Draft202012Validator.check_schema(experiment.finish_tool()["parameters"])
    for profile, variant in sorted({(s["profile"], s["variant"]) for s in protocol["cases"]}):
        env = json_bytes(experiment.aas_path(profile, variant))
        validator.validate(env)
        reference_audit(env)
        survey = json_bytes(experiment.PLANT / profile / "survey.json")
        expected_channels = {WIRING[key] for key in CONFIGURATION[profile] if key != "retime"}
        if expected_channels != set(survey["sensors"]) or survey["retime_permitted"] != (profile in TRIAL_PROFILES):
            raise ValueError(f"AAS devices or intervention permission disagree with the native survey: {profile}")
    for spec in protocol["cases"]:
        if spec["cause"] != "overlap":
            continue
        transport = experiment.BenchTransport(spec)
        with transport.client:
            env, table = experiment.discover(transport, "a2m_gpt")
            historical = experiment.confirm_history.History(spec["history"], table["snapshot_sha256"])
            history_report = historical.baseline_report(transport.call)
            if not historical.score(history_report, transport.history)["correct"]:
                raise ValueError(f"Historical read/score round trip failed: {spec}")
            force = next(row for row in table["operations"] if row["role"] == "force")
            for arm in experiment.MODEL_ARMS:
                agent = experiment.BenchAgent(arm, transport.call, table, transport.client.catalog)
                tool = next(t for t in agent.catalog if t["name"] == "read_signal")
                parameters = tool["parameters"]["properties"]
                trials = parameters["trial"].get("enum", [])
                allowed = parameters["operation"].get("enum", [])
                if "baseline" not in trials or force["name"] not in allowed:
                    raise ValueError(f"Physical schema excludes the baseline: {spec}, {arm}")
                before = agent.call("read_signal", {"operation": force["name"], "trial": "baseline"})
                if before.get("min", 100) >= 100:
                    raise ValueError(f"Expected a weak baseline: {spec}, {arm}")
                action = next((row for row in table["operations"] if row["kind"] == "trial"), None)
                if action:
                    res = agent.call("run_trial", {"operation": action["name"]})
                    after = agent.call("read_signal", {"operation": force["name"], "trial": res["trial"]})
                    if res["trial"] not in trials or after.get("min", 0) < 100:
                        raise ValueError(f"Expected the retiming proof to pass: {spec}, {arm}")
            if not kg_plan(transport.call, env)["evidence_ids"]:
                raise ValueError(f"KG preflight has no evidence: {spec}")


def collect(dest, protocol, key, jobs, phase, retry_infrastructure=False):
    selection = [
        (row["spec"], row["arm"]) for row in protocol["schedule"]
        if phase == "all" or (row["arm"] == "kg") == (phase == "kg")
    ]
    fatal = Event()
    fatal_codes = {"invalid_api_key", "invalid_key_format", "insufficient_quota", "model_not_found", "connection_error"}

    def worker(item):
        if fatal.is_set():
            return "skipped"
        spec, arm = item
        row = run_one(dest, protocol["model"], key, spec, arm, retry_infrastructure)
        if row.get("error", {}).get("code") in fatal_codes:
            fatal.set()
        return row["status"]

    print(f"{dest.name}: {len(selection)} planned {phase} episodes", flush=True)
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        statuses = Counter(pool.map(worker, selection))
    print(dest.name, dict(statuses), flush=True)
    if fatal.is_set() or sum(statuses.values()) != len(selection):
        raise SystemExit("Run stopped after a transport or provider failure. Evidence already collected is preserved.")


def check_live_schema(key, model):
    from control.adapt_tools import NativeTransport

    def check(arm):
        with NativeTransport("aggregate_trial", "overlap", 0) as pilot:
            table = pilot.call("get_catalogue", {})
            history = experiment.confirm_history.History("source", table["snapshot_sha256"])

            def read(name, args):
                if name in experiment.HISTORY_ACTIONS:
                    return history.call(name, args)
                return pilot.call(name, args)

            agent = experiment.BenchAgent(arm, read, table, history.tool_list())
            return arm, agent.execute(key, model)

    with ThreadPoolExecutor(max_workers=3) as pool:
        results = dict(pool.map(check, experiment.MODEL_ARMS))
    save_json(experiment.EVIDENCE / "schema-smoke.json", results)
    states = {arm: row["status"] for arm, row in results.items()}
    print("OpenAI schema smoke on pilot captures:", states, flush=True)
    if any(state != "completed" for state in states.values()):
        raise SystemExit("The OpenAI live schema preflight failed. See schema-smoke.json.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jobs", type=int, choices=range(1, 17), default=10)
    parser.add_argument("--phase", choices=("smoke", "preflight", "kg", "models", "all"), default="all")
    parser.add_argument("--run")
    parser.add_argument("--retry-infrastructure", action="store_true")
    args = parser.parse_args()
    key, model = configuration(DEFAULT_ENV) if args.phase in ("smoke", "all", "models") else ("", "gpt-5-mini")
    if args.phase == "smoke":
        if not key:
            raise SystemExit("Configured OpenAI API key not available.")
        check_live_schema(key, model)
        return
    if args.run:
        dest = RUNS / args.run
        protocol = json_bytes(dest / "protocol.json")
        check_hashes(dest, protocol)
    else:
        dest, protocol = freeze(model)
    if args.phase == "preflight" or not (dest / "preflight.json").exists():
        preflight(protocol)
        save_json(dest / "preflight.json", {"status": "passed", "directory": dest.name})
    if args.phase == "preflight":
        print(dest.name, "preflight passed", flush=True)
    else:
        if args.phase in ("all", "models") and not key:
            raise SystemExit("Configured OpenAI API key not available.")
        collect(dest, protocol, key, args.jobs, args.phase, args.retry_infrastructure)


if __name__ == "__main__":
    main()
