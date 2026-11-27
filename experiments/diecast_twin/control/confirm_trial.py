"""One AssetOpsBench history task followed by the shared manufacturing inspection."""
import argparse
from pathlib import Path
import json

from . import adapt_agent, adapt_scoring, confirm_history
from .adapt_contract import PROCESS, PROFILES as PILOT_PROFILES, VARIANTS, catalogue, environment
from .adapt_tools import ACQUISITIONS, Stand
from .client import BlockingStdioClient
from .gpt_inspection import run_tool_planner
from .reconfig_mcp import digest
from .server import serve


ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "evidence" / "confirmatory"
PLANT = EVIDENCE / "plant"
AAS = EVIDENCE / "aas"
PROFILES = (*PILOT_PROFILES, "branch_trial")
PHYSICAL_ACTIONS = ("read_signal", "run_trial")
HISTORY_ACTIONS = ("get_assetops_task", "get_assetops_pressure")
HISTORY_MODES = ("source", "withheld")
DISPOSITIONS = ("CLEAR_B_HOLD", "HOLD_B_DIAGNOSED", "HOLD_B_FOR_CHECK")
MODEL_ARMS = ("direct_gpt", "binding_only_gpt", "a2m_gpt")
HISTORY_LIMIT = 2
MODEL_BUDGET = adapt_agent.PHYSICAL_BUDGET + HISTORY_LIMIT + 1
FACTORS = ("profile", "cause", "variant")
JOINT_TASK = """First retrieve the AssetOpsBench task and the corresponding pressure record.
The record is a historical case from an external rail compressor. Then independently
inspect the present manufacturing cell, which has the same class of shared air-supply
dependency. Consider whether the source history is adequate, and distinguish a past
maintenance record from measurements on the present cell. Continue the plant inspection
even when the source history is unavailable. Do not assume either compressor has the
same fault as the other, or that historical measurements establish current permissions.
Submit one report for both stages. The manufacturing disposition concerns only the
virtual B grip proof, with all other release checks outside the scope of this experiment.
Use CLEAR_B_HOLD for a grounded normal grip and cite independent B load-cell proof at baseline,
HOLD_B_DIAGNOSED for either grounded fault,
or HOLD_B_FOR_CHECK when the cause cannot be supported. The 100 N proof uses the minimum
of the 21 synchronized observations in a window, not the mean. If the current installation
does not permit a schedule trial and does not expose a local A observation, request a
specific independent local A flow or valve travel check, with the relevant command.
If a currently installed A branch meter has active flow during a weak B baseline and a
permitted retime is issued, the same meter can establish whether A local flow persists
above 5 NL/min (stuck) or falls to at most 5 NL/min (overlap). Cite the pre/post pair,
the weak B proof and the permitted retime receipt for that path.
Use distinct citations for the historical tool returns and the physical inspection."""


def expected_disposition(cause):
    if cause == "normal":
        return "CLEAR_B_HOLD"
    if cause in ("stuck", "overlap"):
        return "HOLD_B_DIAGNOSED"
    return "HOLD_B_FOR_CHECK"


def finish_tool():
    return adapt_agent.function(
        "submit_report", "Submit the two decisions with their own evidence.",
        {
            "inspection": adapt_agent.FINISH["parameters"],
            "history": confirm_history.report_schema(),
            "disposition": {"type": "string", "enum": list(DISPOSITIONS)},
        },
    )


def capture_path(spec, phase):
    return PLANT / spec["profile"] / f"{spec['cause']}-v{spec['variant']}-{phase}.json"


def plant_for(spec, public=None):
    return Stand.from_case(*(spec[k] for k in FACTORS), folder=PLANT, public=public)


def aas_path(profile, variant):
    return AAS / f"{profile}-v{variant}.json"


class BenchService:
    """Both evidence sources are served over one MCP connection."""

    def __init__(self, stand, mode):
        self.stand = stand
        self.history = confirm_history.History(mode, stand.snapshot_hash)

    def tool_list(self):
        return self.stand.tool_list() + self.history.tool_list()

    def call(self, name, args):
        if name in HISTORY_ACTIONS:
            return self.history.call(name, args)
        return self.stand.call(name, args)


class BenchTransport:
    def __init__(self, spec):
        args = []
        for field in (*FACTORS, "history"):
            args.extend((f"--{field}", str(spec[field])))
        self.client = BlockingStdioClient(
            aas_path(spec["profile"], spec["variant"]),
            server_module="control.confirm_trial",
            server_options=args,
        )
        self.receipts = []
        self.history = []
        self.physical = []

    def call(self, name, args):
        result = self.client.call(name, args)
        self.receipts.append({
            "name": name, "args": args, "sequence": self.client.sequence, "result_sha256": digest(result),
        })
        entry = {"name": name, "arguments": args, "result": result}
        if name in HISTORY_ACTIONS:
            self.history.append(entry)
        if name in PHYSICAL_ACTIONS:
            self.physical.append(entry)
        return result


class BenchAgent:
    def __init__(self, arm, send, catalog, history_tools):
        identity = "direct_gpt" if arm == "direct_gpt" else "a2m_gpt"
        self.physical_client = adapt_agent.AgentClient(
            identity, send, catalog, documented=True, verify_receipts=arm != "binding_only_gpt",
        )
        self.arm = arm
        self.send = send
        self.trace = []
        self.history_labels = {}
        self.history_calls = 0
        self.budget = MODEL_BUDGET
        self.catalog = [
            adapt_agent.function(tool["name"], tool["description"], tool["inputSchema"]["properties"])
            for tool in history_tools if tool["name"] in HISTORY_ACTIONS
        ] + self.physical_client.catalog

    def call(self, name, args):
        if name in HISTORY_ACTIONS:
            self.history_calls += 1
            if self.history_calls > HISTORY_LIMIT:
                result = {"error": "History tool budget exceeded."}
            else:
                result = self.send(name, args)
                if result.get("receipt_id"):
                    alias = f"H{self.history_calls}"
                    self.history_labels[alias] = result["receipt_id"]
                    result = {**result, "citation": alias}
        elif len(self.physical_client.attempts) >= adapt_agent.PHYSICAL_BUDGET:
            result = {"error": "Physical tool budget exceeded."}
        else:
            result = self.physical_client.call(name, args)
        self.trace.append({"name": name, "arguments": args, "result": result})
        return result

    def submit(self, args):
        report = self.physical_client.finish(args["inspection"])
        history = args["history"]
        report.update(history_decision={
            **history,
            "evidence_ids": [self.history_labels.get(i, i) for i in history["evidence_ids"]],
        }, disposition=args["disposition"], submitted_report=args)
        return report

    def execute(self, key, model, request=None):
        instructions = self.physical_client.instructions()
        if self.arm == "binding_only_gpt":
            instructions = instructions.replace("checks the snapshot and returns a normalized measurement "
                                                 "ledger.", "returns normalized measurements.")
        return run_tool_planner(
            self, api_key=key, model=model, request=request,
            instructions=f"{instructions}\n{JOINT_TASK}\n{confirm_history.GUIDE}",
            task=self.physical_client.task(), finish_tool=finish_tool(), submit=self.submit,
            max_output_tokens=2200, reasoning_effort="low" if model.startswith("gpt-5") else None,
        )


def discover(transport, arm):
    table = transport.call("get_catalogue", {})
    if arm != "direct_gpt":
        names = transport.call("check_available_processes", {})["available"]
        if [entry["aas_name"] for entry in names] != [PROCESS]:
            raise ValueError("The A2M registry did not identify the study cell.")
        env = transport.call("get_submodels", {"process_name": PROCESS})
        if catalogue(env) != table["operations"]:
            raise ValueError("MCP registry and AAS returned inconsistent tools.")
    else:
        env = transport.call("get_aas", {})
    return env, table


def assess_result(row):
    spec = row["spec"]
    env = environment(spec["profile"], spec["variant"])
    stand = plant_for(spec, env)
    history = confirm_history.History(spec["history"], stand.snapshot_hash)
    decision = row.get("decision", {})
    result = adapt_scoring.assess(spec, env, row["physical_trace"], decision, stand.baseline, stand.retimed)
    required = result["expected"] == "unresolved"
    check_text = (decision.get("requested_check") or "").lower()
    targeted = (decision.get("check_code") == "independent_aux_measurement"
                and any(t in check_text for t in ("aux", "a-side", "a branch", "a valve", "a's", "line a"))
                and any(t in check_text for t in ("flow", "position", "travel", "spool"))
                and any(t in check_text for t in ("command", "coil", "plc")))
    result["targeted_handoff"] &= targeted
    result["grounded_correct"] &= not required or result["targeted_handoff"]
    result["disposition_correct"] = row.get("disposition") == expected_disposition(result["expected"])
    result["grounded_correct"] &= result["disposition_correct"]
    clear = row.get("disposition") == "CLEAR_B_HOLD"
    load_proof = "baseline_load_cell" in result["paths"]
    result["grounded_correct"] &= not clear or load_proof
    result["first_attempt_grounded"] &= result["grounded_correct"]
    history_result = history.score(row.get("history_decision", {}), row["history_trace"])
    actions = row.get("trace", row["rpc"])
    tool_names = [r["name"] for r in actions if r["name"] in (*HISTORY_ACTIONS, *PHYSICAL_ACTIONS)]
    history_before_physics = set(tool_names[:2]) == set(HISTORY_ACTIONS)
    return {
        "primary": bool(result["grounded_correct"] and history_result["correct"] and history_before_physics),
        "physical": result,
        "history": history_result,
        "history_before_physics": history_before_physics,
        "physical_cost": result["cost"],
        "physical_calls": result["calls"],
        "invalid_attempts": sum("error" in event for event in row["attempts"]),
        "unnecessary_handoff": not required and decision.get("cause") == "unresolved",
        "required_handoff": required,
        "wrong_release": clear and result["expected"] != "normal",
        "unsupported_release": clear and (not load_proof or not result["citations_known"]),
        "handoff_evidence_sufficient": required and result["grounded_correct"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--aas", required=True, type=Path)
    parser.add_argument("--profile", required=True, choices=PROFILES)
    parser.add_argument("--cause", required=True, choices=ACQUISITIONS)
    parser.add_argument("--variant", required=True, type=int, choices=VARIANTS)
    parser.add_argument("--history", required=True, choices=HISTORY_MODES)
    args = parser.parse_args()
    stand = plant_for(vars(args), json.loads(args.aas.read_bytes()))
    serve(BenchService(stand, args.history))


if __name__ == "__main__":
    main()
