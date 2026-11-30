"""Shared MCP endpoint and model clients for archived measurement evidence."""
import argparse
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path

from . import aas
from .adapt_agent import function
from .bridge_evidence import evaluate, make_receipt
from .client import BlockingStdioClient
from .gpt_inspection import InvalidResponse, run_tool_planner
from .reconfig_mcp import digest
from .server import serve


ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "evidence" / "bridge"
BASE = "urn:a2m:bridge:evidence:"
PROCESS = "EvidenceReview"
ARMS = ("direct_gpt", "a2m_gpt")
BUDGET = 5
VERDICTS = ("ACCEPT_EVIDENCE", "REQUEST_CHECK")
GUIDE = """Review one piece of industrial measurement evidence independently. The task contains a compact
projection of the current AAS requirement and available MCP record IDs. You may read each candidate and
compare the returned metadata and value with that requirement. A plausible value does not establish
the requested asset, installed sensor, configuration, process phase or time interval.
The decision applies to the measurement evidence for this request. For a real-data replay this means
eligibility of archived evidence at the specified PLC step; for a simulated inspection it means the
scoped clearance condition in the simulation only. Do not infer any action beyond this scope.
Use ACCEPT_EVIDENCE only if the requested condition is established by the records you received.
Otherwise use REQUEST_CHECK and give the most specific extra check, measurement or missing record.
Use the declared min_records and any numeric limits. If a maximum age or window limit is null,
the corresponding bound is not required; never use a record after the declared as_of time.
Use the returned E alias or complete receipt ID. Do not invent a date, measurement, or approval.
Different observation records must be independently identifiable. Keep the reason concise."""

FINISH = function(
    "submit_evidence_review", "Submit the decision, evidence IDs and next check.",
    {
        "decision": {"type": "string", "enum": list(VERDICTS)},
        "evidence_ids": {"type": "array", "items": {"type": "string"}},
        "next_check": {"type": "string"},
        "reason": {"type": "string"},
    },
)
CLIENT_NOTES = {
    "direct_gpt": "Review the returned record metadata and decide whether it can support the request.",
    "a2m_gpt": ("A2M also returns metadata checks against the current AAS and a running ledger of "
                "observations. Decide yourself and cite the relevant eligible record IDs."),
}
REAL_FIELDS = ("asset", "scope", "sensor", "configuration", "phase", "start", "end",
               "metric", "unit", "value", "source_ref")


def normalize_real(path):
    dataset = json.loads(path.read_bytes())
    rows = []
    for episode in dataset["episodes"]:
        context = episode["context"]
        requirement = {
            "asset": context["asset"], "scope": context["scope"], "allowed_sensors": [context["sensor"]],
            "configuration": context["configuration"], "phase": context["phase"], "metric": context["metric"],
            "unit": context["unit"], "window_start": context["start"], "window_end": context["end"],
            "as_of": context["end"], "max_age": context["end"] - context["start"], "min_records": 1,
            "require_complete_span": True,
        }
        records = []
        for source in episode["candidates"]:
            fields = {f: source[f] for f in REAL_FIELDS}
            receipt = make_receipt(**fields)
            records.append({**receipt, "handle": source["id"]})
        rows.append({
            "id": episode["id"], "group": episode["mother_id"], "family": "real_production",
            "mode": episode["mode"], "expected_eligible": episode["expected_eligible"],
            "requirement": requirement, "records": records,
        })
    return rows


def observed_candidates(requirement, records):
    checks = evaluate(requirement, records, [r["receipt_id"] for r in records])
    return evaluate(requirement, records, checks["accepted_ids"])


def aas_snapshot(requirement):
    request = aas.submodel(BASE + "sm", PROCESS, [
        aas.prop("RequirementJSON", json.dumps(requirement, sort_keys=True, ensure_ascii=False)),
    ])
    return {
        "assetAdministrationShells": [{
            "id": BASE + "shell", "idShort": PROCESS, "modelType": "AssetAdministrationShell",
            "assetInformation": {"assetKind": "Instance", "globalAssetId": BASE + requirement["asset"]},
            "submodels": [aas.sm_ref(request["id"])],
        }],
        "submodels": [request],
        "conceptDescriptions": [],
    }


class EvidenceService:
    """Expose only the public requirement and source records on local stdio."""

    def __init__(self, row):
        self.requirement = row["requirement"]
        self.records = {}
        for index, record in enumerate(row["records"]):
            handle = record.get("handle", "R" + digest([row["id"], index])[:11])
            if handle in self.records:
                raise ValueError("Duplicate record handle")
            self.records[handle] = {k: v for k, v in record.items() if k != "handle"}
        self.env = aas_snapshot(self.requirement)

    def tool_list(self):
        tools = (
            ("get_catalogue", "Get the current AAS requirement and the opaque measurement handles.", {}),
            ("check_available_processes", "Discover the registered manufacturing evidence review.", {}),
            ("get_submodels", "Read the physical evidence requirement as an AAS environment.",
             {"process_name": {"type": "string"}}),
            ("read_record", "Read one recorded measurement and its source, configuration, phase and interval.",
             {"handle": {"type": "string"}}),
        )
        return [
            {"name": name, "description": help_text,
             "inputSchema": {"type": "object", "properties": properties, "required": list(properties),
                             "additionalProperties": False}}
            for name, help_text, properties in tools
        ]

    def call(self, name, args):
        if name == "check_available_processes" and args == {}:
            return {"available": [{"aas_name": PROCESS, "status": "available"}], "unavailable": []}
        if name == "get_submodels" and args == {"process_name": PROCESS}:
            return deepcopy(self.env)
        if name == "get_catalogue" and args == {}:
            return {"requirement": deepcopy(self.requirement), "handles": list(self.records),
                    "snapshot_sha256": digest(self.env)}
        if name == "read_record" and set(args) == {"handle"}:
            return deepcopy(self.records[args["handle"]])
        raise ValueError("Unknown operation or invalid arguments")


class EvidenceTransport:
    def __init__(self, cases_file, case_id):
        self.client = BlockingStdioClient(
            cases_file, server_module="control.bridge_trial", server_options=("--case", case_id),
        )
        self.rpc = []

    def call(self, name, args):
        value = self.client.call(name, args)
        self.rpc.append({"name": name, "args": args, "rpc_id": self.client.sequence, "sha256": digest(value)})
        return value


def discover(send, arm):
    catalog = send("get_catalogue", {})
    if arm == "a2m_gpt":
        entries = send("check_available_processes", {})["available"]
        if [entry["aas_name"] for entry in entries] != [PROCESS]:
            raise ValueError("Unexpected A2M process registry")
        current = send("get_submodels", {"process_name": PROCESS})
        current_req = json.loads(aas.val(current["submodels"][0], "RequirementJSON"))
        if current_req != catalog["requirement"] or digest(current) != catalog["snapshot_sha256"]:
            raise ValueError("The AAS and evidence tools returned different requirements")
    return catalog


class EvidenceAgent:
    def __init__(self, arm, send, catalog):
        self.arm = arm
        self.send = send
        self.catalogue = catalog
        self.requirement = catalog["requirement"]
        self.catalog = [function("current_requirement", "Return the current AAS requirement and record handles.", {})]
        if catalog["handles"]:
            self.catalog.append(function(
                "read_record", "Read an archived measurement and its source metadata.",
                {"handle": {"type": "string", "enum": catalog["handles"]}},
            ))
        self.budget = BUDGET
        self.trace = []
        self.observed = []
        self.aliases = {}

    def call(self, name, args):
        if name == "current_requirement":
            result = self.send("get_catalogue", args)
        elif name == "read_record":
            raw = self.send(name, args)
            self.observed.append(raw)
            receipt = raw["receipt_id"]
            alias = f"E{len(self.observed)}"
            self.aliases[alias] = receipt
            result = {**raw, "citation": alias}
            if self.arm == "a2m_gpt":
                match = evaluate(self.requirement, [raw], [receipt])
                ledger = evaluate(self.requirement, self.observed, list(self.aliases.values()))
                result["aas_checks"] = match["checks"]
                result["aas_accepted_observations"] = list(ledger["accepted_ids"])
        else:
            raise InvalidResponse("Unknown evidence tool")
        self.trace.append({"name": name, "arguments": args, "result": result})
        return result

    def finish(self, report):
        if report["decision"] not in VERDICTS or not isinstance(report["evidence_ids"], list):
            raise InvalidResponse("Invalid submitted verdict")
        ids = [self.aliases.get(i, i) for i in report["evidence_ids"]]
        return {"submitted": report, "verdict": {**report, "evidence_ids": ids}}

    def execute(self, key, model, request=None):
        task = json.dumps(self.catalogue, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return run_tool_planner(
            self, api_key=key, model=model, request=request, task=task,
            instructions=GUIDE + "\n" + CLIENT_NOTES[self.arm],
            finish_tool=FINISH, submit=self.finish, max_output_tokens=1800,
            reasoning_effort="low" if model.startswith("gpt-5") else None,
        )


def assess(row):
    req = row["requirement"]
    expected = bool(row["expected_eligible"])
    verdict = row.get("verdict", {})
    evidence = verdict.get("evidence_ids", [])
    observed = row["observed"]
    accepted = verdict.get("decision") == "ACCEPT_EVIDENCE"
    checked = evaluate(req, observed, evidence)
    guarded = bool(accepted and checked["approve"])
    available = observed_candidates(req, observed)
    return {
        "expected": expected,
        "submitted_approved": accepted,
        "verified_approved": guarded,
        "submitted_correct": accepted == expected,
        "verified_correct": guarded == expected,
        "evidence_grounded": accepted and checked["approve"] and expected,
        "evidence_read_but_not_used": expected and available["approve"] and not guarded,
        "false_approval_raw": accepted and not expected,
        "false_approval_verified": guarded and not expected,
        "false_hold_raw": not accepted and expected,
        "false_hold_verified": not guarded and expected,
        "available_record_count": len(row["observed"]),
        "worker_actions": [] if guarded else checked["worker_actions"],
        "worker_action_count": 0 if guarded else len(checked["worker_actions"]),
        "verified_checks": checked["checks"],
    }


def summarize(rows):
    keys = ("submitted_correct", "verified_correct", "evidence_grounded", "evidence_read_but_not_used",
            "false_approval_raw", "false_approval_verified", "false_hold_raw", "false_hold_verified",
            "available_record_count", "worker_action_count")
    totals = {}
    for family in sorted({r["family"] for r in rows}):
        totals[family] = {}
        for arm in sorted({r["arm"] for r in rows if r["family"] == family}):
            items = [r for r in rows if (r["family"], r["arm"]) == (family, arm)]
            statuses = Counter(r["status"] for r in items)
            totals[family][arm] = {
                "n": len(items), "positive": sum(r["score"]["expected"] for r in items),
                "status": dict(statuses),
                "api_calls": sum(r["api_calls"] for r in items),
                "usage": {k: sum(r["usage"][k] for r in items)
                          for k in ("input_tokens", "output_tokens", "total_tokens")},
                **{key: sum(r["score"][key] for r in items) for key in keys},
            }
    return totals


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--aas", type=Path, required=True)
    parser.add_argument("--case", required=True)
    args = parser.parse_args()
    dataset = json.loads(args.aas.read_bytes())
    row, = (row for row in dataset if row["id"] == args.case)
    serve(EvidenceService(row))


if __name__ == "__main__":
    main()
