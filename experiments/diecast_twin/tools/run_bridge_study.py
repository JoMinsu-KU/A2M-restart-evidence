"""Freeze, run, and audit the Bridge study on matched public-real and Isaac Sim records."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import random
import sys
from threading import Event

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from control import bridge_trial as study
from control.reconfig_mcp import digest
from tools.compare_meters import DEFAULT_ENV, configuration, save_json


OUT = study.EVIDENCE
RUNS = OUT / "runs"
REAL = OUT / "real" / "episodes.json"
SIM = OUT / "sim" / "live_cases.json"
ARM_RULE = "aas_rules"
METHODS = (*study.ARMS, ARM_RULE)
SOURCES = (
    "control/bridge_trial.py", "control/bridge_evidence.py", "control/gpt_inspection.py",
    "control/server.py", "control/client.py", "control/aas.py", "control/adapt_agent.py",
    "control/reconfig_mcp.py", "tools/build_bridge_real.py", "tools/check_bridge_sim.py",
    "tools/run_bridge_study.py", "tools/audit_bridge_study.py",
)
SEED = 1172626
INFRA = {"connection_error", "rate_limit_exceeded", "invalid_json", "server_error"}
STOP_ERRORS = {"invalid_api_key", "invalid_key_format", "model_not_found", "insufficient_quota",
               "invalid_request_error", "invalid_value"}


def read(path):
    return json.loads(path.read_bytes())


def hash_file(path):
    with path.open("rb") as body:
        return sha256(body.read()).hexdigest()


def load_cases():
    rows = study.normalize_real(REAL)
    sim = read(SIM)
    rows.extend(sim if isinstance(sim, list) else sim["cases"])
    ids = {row["id"] for row in rows}
    groups = Counter((row["family"], row["group"]) for row in rows)
    expected_group_counts = {"real_production": 16, "sim_pneumatic": 4, "sim_cooling": 4}
    if (len(ids) != len(rows) or Counter(k[0] for k in groups) != expected_group_counts
            or set(groups.values()) != {4}):
        raise ValueError("Benchmark case matrix does not match the planned matched groups")
    table = {(row["family"], row["group"], row["mode"]) for row in rows}
    if len(table) != len(rows):
        raise ValueError("Each group needs four distinct modes")
    if any(type(row["expected_eligible"]) is not bool for row in rows):
        raise ValueError("Expected verdicts must be Boolean")
    return rows


def schedule(cases):
    jobs = [{"id": row["id"], "arm": arm} for row in cases for arm in METHODS]
    random.Random(SEED).shuffle(jobs)
    return jobs


def verify_frozen(run, protocol):
    if run.name != digest(protocol)[:14]:
        raise ValueError("Protocol was changed after the run directory was assigned")
    if hash_file(run / "cases.json") != protocol["frozen_cases_sha256"]:
        raise ValueError("Case inputs were changed after freeze")
    for relative, expected in protocol["source_file_hashes"].items():
        if hash_file(ROOT / relative) != expected or hash_file(run / "source" / relative) != expected:
            raise ValueError(f"Frozen source differs: {relative}")
    for relative, expected in protocol["input_file_hashes"].items():
        if hash_file(ROOT / relative) != expected:
            raise ValueError(f"Frozen public study input differs: {relative}")


def freeze(model, cases):
    corpus = {REAL, SIM, OUT / "design.md", OUT / "field-evidence.md", OUT / "real" / "source-csv-subset.zip"}
    for name in ("real", "sim"):
        # The input record files and per-record lineage are requirements, not model input.
        folder = OUT / name
        corpus.update(f for f in folder.glob("*.json") if f.name not in ("summary.json", "report.json"))
    for ref in read(OUT / "sim" / "lineage.json").values():
        source = ROOT / "evidence" / ref["file"]
        if hash_file(source) != ref["sha256"]:
            raise ValueError(f"Native simulation source differs from lineage: {source}")
        corpus.add(source)
    body = (json.dumps(cases, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
    spec = {
        "model": model, "seed": SEED, "cases": len(cases), "arms": list(METHODS),
        "budget": study.BUDGET, "schedule": schedule(cases),
        "frozen_cases_sha256": sha256(body).hexdigest(),
        "source_file_hashes": {name: hash_file(ROOT / name) for name in SOURCES},
        "input_file_hashes": {
            f.relative_to(ROOT).as_posix(): hash_file(f) for f in sorted(corpus)
        },
        "methods": {
            "direct_gpt": "Same AAS requirement, record tool and budgets, GPT interprets raw proof receipts.",
            "a2m_gpt": "Same model with A2M registry discovery, structured AAS validation and evidence ledger.",
            ARM_RULE: "Same MCP records and AAS requirement, no model. Uses admitted records to apply declared checks.",
        },
        "primary": "False clearance and unnecessary hold against independently defined expected evidence eligibility.",
        "scope": "Real step-evidence eligibility and simulated scoped release are different outcomes. Report separately.",
    }
    run = RUNS / digest(spec)[:14]
    if not (run / "protocol.json").exists():
        (run / "source").mkdir(parents=True, exist_ok=True)
        (run / "cases.json").write_bytes(body)
        for relative in spec["source_file_hashes"]:
            destination = run / "source" / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes((ROOT / relative).read_bytes())
        save_json(run / "protocol.json", spec)
    verify_frozen(run, spec)
    return run, spec


def rule_decision(requirement, observed):
    candidate = study.observed_candidates(requirement, observed)
    return {
        "decision": "ACCEPT_EVIDENCE" if candidate["approve"] else "REQUEST_CHECK",
        "evidence_ids": candidate["accepted_ids"],
        "next_check": ", ".join(candidate["worker_actions"]),
        "reason": "AAS measurement and source conditions checked",
    }


def preflight(cases_path, rows):
    from jsonschema import Draft201909Validator, Draft202012Validator
    from tools.build_reconfig_aas import SCHEMA_FILE

    validator = Draft201909Validator(read(SCHEMA_FILE))
    Draft202012Validator.check_schema(study.FINISH["parameters"])
    for row in rows:
        service = study.EvidenceService(row)
        validator.validate(service.env)
        rule = rule_decision(service.requirement, list(service.records.values()))
        if (rule["decision"] == "ACCEPT_EVIDENCE") != row["expected_eligible"]:
            raise ValueError(f"Measurement controls do not reproduce expected eligibility: {row['id']}")
        if len(service.records) >= study.BUDGET:
            raise ValueError(f"Case contains more candidate receipts than agents can inspect: {row['id']}")
        for arm in study.ARMS:
            catalog = study.discover(service.call, arm)
            client = study.EvidenceAgent(arm, service.call, catalog)
            for name in catalog["handles"]:
                result = client.call("read_record", {"handle": name})
                if not result.get("citation") or result["source_ref"] == "":
                    raise ValueError(f"No source receipt returned: {row['id']}")
    sampled = {}
    for row in rows:
        sampled.setdefault(row["family"], row)
    for row in sampled.values():
        transport = study.EvidenceTransport(cases_path, row["id"])
        with transport.client:
            catalog = study.discover(transport.call, "a2m_gpt")
            if catalog["handles"]:
                transport.call("read_record", {"handle": catalog["handles"][0]})
        if not transport.rpc:
            raise ValueError("MCP preflight failed")


def retryable(row):
    error = row.get("error", {})
    return row.get("status") == "api_error" and (
        error.get("code") in INFRA or error.get("status_code", 0) >= 500
    )


def run_case(run, case, arm, key, model, retry):
    dest = run / arm / f"{case['id']}.json"
    if dest.exists():
        prior = read(dest)
        if not (retry and retryable(prior)):
            return prior
        archive = run / "infra-attempts" / arm / f"{case['id']}.json"
        if archive.exists():
            return prior
        save_json(archive, prior)
    transport = study.EvidenceTransport(run / "cases.json", case["id"])
    with transport.client:
        catalog = study.discover(transport.call, arm)
        if arm == ARM_RULE:
            observed = [transport.call("read_record", {"handle": h}) for h in catalog["handles"]]
            result = {"status": "completed", "verdict": rule_decision(catalog["requirement"], observed),
                      "api_calls": 0, "usage": {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}}
        else:
            client = study.EvidenceAgent(arm, transport.call, catalog)
            result = client.execute(key, model)
            observed = client.observed
        result.update(
            id=case["id"], arm=arm, family=case["family"], group=case["group"], mode=case["mode"],
            requirement=case["requirement"], expected_eligible=case["expected_eligible"],
            observed=observed, rpc=transport.rpc, human_actions=0,
        )
        result["score"] = study.assess(result)
        save_json(dest, result)
    print(case["id"], case["family"], arm, result["status"], result.get("error", {}).get("code", ""), flush=True)
    return result


def collect(run, proto, rows, key, jobs, retry):
    by_id = {row["id"]: row for row in rows}
    stop = Event()

    def worker(item):
        arm = item["arm"]
        if stop.is_set() and arm != ARM_RULE:
            return "skipped"
        row = run_case(run, by_id[item["id"]], arm, key, proto["model"], retry)
        if row.get("error", {}).get("code") in STOP_ERRORS:
            stop.set()
        return row["status"]

    print(run.name, len(proto["schedule"]), "scheduled", flush=True)
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        statuses = Counter(pool.map(worker, proto["schedule"]))
    print(run.name, dict(statuses), flush=True)
    if statuses != {"completed": len(proto["schedule"])}:
        raise SystemExit("Study has unfinished trials; stored output has been preserved.")


def audit(run, proto):
    from tools.audit_bridge_study import audit_record, compare_matched

    verify_frozen(run, proto)
    cases = {case["id"]: case for case in read(run / "cases.json")}
    if proto["schedule"] != schedule(cases.values()):
        raise ValueError("Study schedule does not match cases and methods")
    rows, api_responses = [], set()
    for item in proto["schedule"]:
        case, arm = cases[item["id"]], item["arm"]
        row = read(run / arm / f"{case['id']}.json")
        audit_record(case, arm, row, api_responses, proto["model"])
        rows.append(row)
    summary = {
        "run_id": run.name, "episodes": len(rows), "actual_api_responses": len(api_responses),
        "results": study.summarize(rows), "paired": compare_matched(rows),
    }
    save_json(run / "summary.json", summary)
    save_json(OUT / "latest.json", {"run_id": run.name})
    print("Verified", len(rows), "trials,", len(api_responses), "unique live API responses", flush=True)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run")
    parser.add_argument("--jobs", type=int, choices=range(1, 17), default=12)
    parser.add_argument("--mode", choices=("preflight", "collect", "audit"), default="collect")
    parser.add_argument("--retry-infrastructure", action="store_true")
    args = parser.parse_args()
    key, model = configuration(DEFAULT_ENV) if args.mode == "collect" else ("", "gpt-5-mini")
    if args.run:
        if len(args.run) != 14 or any(c not in "0123456789abcdef" for c in args.run):
            raise SystemExit("Provide a valid frozen run identifier")
        run = RUNS / args.run
        proto = read(run / "protocol.json")
        rows = read(run / "cases.json")
        verify_frozen(run, proto)
    else:
        if args.mode == "audit":
            raise SystemExit("Specify --run for an offline audit")
        rows = load_cases()
        run, proto = freeze(model, rows)
    if args.mode == "audit":
        audit(run, proto)
        return
    if args.mode == "preflight" or not (run / "preflight.json").exists():
        preflight(run / "cases.json", rows)
        save_json(run / "preflight.json", {"run": run.name, "status": "passed", "cases": len(rows)})
        print("Preflight", run.name, len(rows), "inputs passed", flush=True)
    if args.mode == "collect":
        if not key:
            raise SystemExit("Configured OpenAI API key not available.")
        collect(run, proto, rows, key, args.jobs, args.retry_infrastructure)
        audit(run, proto)


if __name__ == "__main__":
    main()
