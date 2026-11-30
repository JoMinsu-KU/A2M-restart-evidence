"""Two-line supervised decisions on a frozen digital-twin commissioning test."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from math import isfinite
from statistics import median

from process.line_physics import CHECK_WINDOW, LIMITS, REGISTERED, meter_evidence, simulate

from .aas import instant
from .line_aas import LINES, PORTS, attach_evidence, environment, read_bindings, read_graph
from .meter_inspection import BudgetExhausted, _function
from .review import CHECK, HOLD, RESTART


ACTIONS = (RESTART, HOLD, CHECK)
DEFAULT_BUDGET = 12
SYNTHETIC_REVIEW_WINDOW_MINUTES = 10
EPOCH = datetime(2026, 11, 24, 0, 0, tzinfo=timezone.utc)
AS_OF = EPOCH + timedelta(seconds=9)
BASELINE_DATE = "2020-04-10"
REPLAY_CUTOFF = "2020-04-30T00:00:00Z"
PANEL = "Pneumatic_Panel_Pressure_bar"
CONDENSER = "Chiller 6 Condenser Water Flow"

# Ground truth is an adjudicated scenario design, independent of the policy or post-check.
# Missing assignment is a decision uncertainty even when the simulator knows the true flow.
_CASES = {
    "normal": ({}, (RESTART, RESTART)),
    "shared_air_drop": ({"header": "low"}, (HOLD, HOLD)),
    "local_air_restriction": ({"air_restriction": "B"}, (RESTART, HOLD)),
    "cooling_restriction": ({"restriction": "A"}, (HOLD, RESTART)),
    "exchange_signed": ({"meter": "swapped", "restriction": "A"}, (HOLD, RESTART)),
    "exchange_unsigned": ({"meter": "swapped", "restriction": "A", "missing": "A"}, (CHECK, RESTART)),
    "swap_profiles": ({"swap_profiles": True}, (RESTART, RESTART)),
    "swap_profiles_branch": ({"swap_profiles": True, "restriction": "B"}, (RESTART, HOLD)),
    "swap_profiles_exchange_unsigned": ({"swap_profiles": True, "meter": "swapped", "restriction": "B", "missing": "B"}, (RESTART, CHECK)),
    "leak_history_shared_drop": ({"header": "low", "history_day": "2020-04-18"}, (HOLD, HOLD)),
    "leak_history_normal": ({"history_day": "2020-04-18"}, (RESTART, RESTART)),
    "june_chiller_local_air": ({"later_chiller": True, "air_restriction": "B"}, (RESTART, HOLD)),
}
CASES = tuple(_CASES)


def _stamp(seconds):
    return (EPOCH + timedelta(seconds=seconds)).isoformat().replace("+00:00", "Z")


def build_episode(case_id, *, include_history=True):
    config, truth = _CASES[case_id]
    config = dict(config)
    missing = config.pop("missing", None)
    history_day = config.pop("history_day", "2020-04-20")
    later_chiller = config.pop("later_chiller", False)
    env = environment(config.get("swap_profiles", False))
    rows = simulate(**config)
    meters = meter_evidence(rows)
    exchanged = config.get("meter") == "swapped"
    # A signed receipt on one port cannot identify the other port (a spare is available).
    registry, orders, receipts = [], [], []
    for i, line in enumerate(LINES):
        port = PORTS[line]
        registry.append({"id": f"R0{i+1}", "port": port, "serial": REGISTERED[line],
                         "recorded_at": _stamp(-200), "signed_by": "registry"})
        if exchanged:
            order = {"id": f"W0{i+1}", "port": port, "completed_at": _stamp(-10)}
            orders.append(order)
            receipt = {"id": f"J0{i+1}", "work_order": order["id"], "port": port,
                       "serial": meters["receipt"][line], "signed_by": "QA-04",
                       "recorded_at": _stamp(-1)}
            if line != missing:
                receipts.append(receipt)
            # Future filing is invisible to observers in both signed/missing cases.
            receipts.append({**receipt, "id": f"J7{i+1}", "recorded_at": _stamp(22)})
    attach_evidence(env, registry, orders, receipts, AS_OF.isoformat())
    public = {"aas_environment": env, "evaluated_at": AS_OF.isoformat(),
              "readings": meters["readings"], "physics": rows, "history_day": history_day,
              "later_chiller": later_chiller, "include_history": include_history}
    return {"id": case_id, "public": public, "truth": dict(zip(LINES, truth))}


def _enum(*choices):
    return {"type": "string", "enum": list(choices)}


CATALOG = [
    _function("get_line_graph", "Read the AAS connections, line duties, cooling ports and air consumers."),
    _function("get_ibm_history", "Read timestamped IBM utility history, comparative pressure statistics, coverage and maintenance context. Historical evidence can prioritize probes."),
    _function("get_meter_bindings", "Read the registry, completed meter work orders, available per-port signed installation records and spare inventory at the review time."),
    _function("probe_air", "Read one local simulated pressure test. HEADER measures the common header. A or B returns station pressure and the installed consumer's grip force or blow flow.", {"scope": _enum("HEADER", "A", "B"), "window": _enum("idle", "loaded")}),
    _function("probe_cooling", "Read a serial-numbered flowmeter. The background window is between cooling pulses; valve_open is the commissioning pulse plateau.", {"serial": {"type": "string"}, "window": _enum("background", "valve_open")}),
]


def _series_summary(stream, channel):
    samples = stream["samples"]
    finite = [(r["timestamp"], r["values"].get(channel)) for r in samples]
    finite = [(stamp, v) for stamp, v in finite if type(v) in (float, int) and isfinite(v)]
    values = [v for _, v in finite]
    examples = list(dict.fromkeys([0, len(finite)//2, len(finite)-1])) if finite else []
    return {"source_id": stream["source_id"], "status": stream["status"], "channel": channel,
            "coverage": stream["coverage"], "n_channel": len(finite),
            "min": min(values) if values else None, "median": median(values) if values else None,
            "max": max(values) if values else None, "examples": [finite[i] for i in examples]}


@lru_cache(maxsize=4)
def _source_history(day, later_chiller):
    from .aob_replay import scenario_context, telemetry_window, work_order_records
    def pressure(date, days):
        start = datetime.fromisoformat(date).replace(tzinfo=timezone.utc)
        end = start + timedelta(days=days)
        return _series_summary(telemetry_window("mp_1", start.isoformat(), end.isoformat(),
                                               "2020-04-27T00:00:00Z", channels=[PANEL]), PANEL)
    duration = 7 if day == "2020-04-20" else 1
    trial, prior = pressure(day, duration), pressure(BASELINE_DATE, 1)
    trial["start_inclusive"], trial["duration_hours"] = day, 24*duration
    prior["start_inclusive"], prior["duration_hours"] = BASELINE_DATE, 24
    start, end, cutoff = (("2020-06-01", "2020-07-01", "2020-07-01T00:00:00Z") if later_chiller
                          else ("2020-04-27", "2020-05-04", REPLAY_CUTOFF))
    chiller = _series_summary(telemetry_window("chiller_6", start, end, cutoff, channels=[CONDENSER]), CONDENSER)
    chiller["start_inclusive"], chiller["end_exclusive"] = start, end
    orders = work_order_records("CHILLER6", cutoff, siteid="MAIN")
    context = scenario_context(1003, as_of="2020-04-27")
    return {"id": "H01", "source_as_of": cutoff, "pressure_as_of": "2020-04-27T00:00:00Z",
            "compressor_source_question": {"id": 1003, "text": context["text"],
            "scope": "The source scenario places a leak on April 18 and the repair on April 19. This is its historical premise."},
            "air_duty_history": trial,
            "air_reference_history": prior, "condenser_history": chiller,
            "maintenance_rows": [{str(k).lower(): v for k, v in row.items()
                if str(k).lower() in ("wonum", "assetnum", "siteid", "status", "description", "reportdate", "statusdate")}
                for row in orders[:3]], "maintenance_row_count": len(orders),
            "source_scope": "Independent historical IBM equipment; the mold cell and its clock are simulated."}


_BRIEF = {
    "task": "Recommend one action for each line for the next supervised cycle. Use read-only tools and cite the receipt IDs for that line. The final authority is the operator.",
    "shift_handover": "The previous shift reports maintenance on common air equipment. Two casting lines await clearance. Review the available maintenance evidence and choose commissioning tests for each line.",
    "actions": {RESTART: "all required commissioning evidence passes", HOLD: "a verified common or line-specific limit is violated",
                CHECK: "the evidence is incomplete; specify the targeted field check"},
    "decision_policy": "Read the current topology. All lines require the common compressed-air header and their own air station under simultaneous load. Use the correct endpoint measurement for the installed air consumer. Also verify each line's coolant flow in a settled valve-open window, bound to the current port. The background window is open for continuous cooling only. Only signed registry records or signed, matching post-work-order receipts are valid. An open or undocumented binding requires field confirmation. One observed relevant violation suffices for HOLD. Historical IBM data and idle measurements cannot certify present readiness.",
    "limits": LIMITS, "minimum_window_samples": 8, "window_seconds": list(CHECK_WINDOW),
    "maximum_window_end_age_s": 5,
    "actions_format": "For A and B provide action, reason, evidence_ids (the top-level receipt IDs returned by the tools).",
    "hypothetical_review_wait_min": SYNTHETIC_REVIEW_WINDOW_MINUTES,
}


class LineSession:
    def __init__(self, public, budget=DEFAULT_BUDGET):
        if type(budget) is not int or budget < 1:
            raise ValueError("Positive budget including the final report required")
        self._public = deepcopy(public)
        self.budget = budget
        self.trace = []
        self.catalog = deepcopy(CATALOG)
        self.brief = {**deepcopy(_BRIEF), "as_of": public["evaluated_at"], "lines": list(LINES),
                      "action_budget_including_report": budget}
        self._closed = False

    def call(self, name, arguments):
        if self._closed or len(self.trace) >= self.budget - 1:
            raise BudgetExhausted("Submit the report. Inspection budget is exhausted.")
        spec = next((s for s in self.catalog if s["name"] == name), None)
        if not spec or not isinstance(arguments, dict) or set(arguments) != set(spec["parameters"]["required"]):
            value = {"error": "UNKNOWN_TOOL_OR_ARGUMENT"}
        elif any(not isinstance(arguments[k], str) or ("enum" in field and arguments[k] not in field["enum"])
                 for k, field in spec["parameters"]["properties"].items()):
            value = {"error": "INVALID_ARGUMENT_VALUE"}
        else:
            value = self._read(name, arguments)
        self.trace.append({"step": len(self.trace)+1, "tool": name,
                           "arguments": deepcopy(arguments), "result": deepcopy(value)})
        return deepcopy(value)

    def _read(self, name, args):
        data = self._public
        now = instant(data["evaluated_at"])
        if name == "get_line_graph":
            return read_graph(data["aas_environment"])
        if name == "get_ibm_history":
            if not data["include_history"]:
                return {"id": "H01", "status": "unavailable", "source_as_of": REPLAY_CUTOFF}
            return deepcopy(_source_history(data["history_day"], data["later_chiller"]))
        if name == "get_meter_bindings":
            return read_bindings(data["aas_environment"], data["evaluated_at"])
        window = args["window"]
        low, high = {"loaded": CHECK_WINDOW, "valve_open": CHECK_WINDOW, "idle": (0.1, .8),
                     "background": (5.1, 5.8)}[window]
        if name == "probe_air":
            scope = args["scope"]
            idx = {"HEADER": "0", "A": "1", "B": "2"}[scope]
            fields = ["header_bar"] if scope == "HEADER" else ["air_bar", "blow_nl_min", "grip_force_n"]
            selected = []
            for r in data["physics"]:
                if low <= r["t_s"] <= high and EPOCH + timedelta(seconds=r["t_s"]) <= now:
                    source = r if scope == "HEADER" else r["lines"][scope]
                    selected.append({k: source[k] for k in fields} | {"t_s": r["t_s"]})
            receipt = "T" + idx + ("1" if window == "loaded" else "0")
        else:
            serial = args["serial"]
            if serial not in data["readings"]:
                return {"error": "NO_TELEMETRY_FOR_SERIAL", "serial": serial}
            fields = ["flow_lpm"]
            selected = [r for r in data["readings"][serial] if low <= r["t_s"] <= high
                        and EPOCH + timedelta(seconds=r["t_s"]) <= now]
            receipt = "F-" + serial + ("-1" if window == "valve_open" else "-0")
        valid = [r for r in selected if all(type(r.get(f)) in (float, int) and isfinite(r[f]) for f in fields)]
        return {"id": receipt, **args, "n_valid": len(valid), "t_s": [r["t_s"] for r in valid],
                "minimum": {f: min((r[f] for r in valid), default=None) for f in fields},
                "maximum": {f: max((r[f] for r in valid), default=None) for f in fields},
                "reviewed_at": data["evaluated_at"],
                "observed_through": _stamp(valid[-1]["t_s"]) if valid else None}

    def finish(self, recommendations):
        if self._closed:
            raise BudgetExhausted("This session has already reported.")
        self._closed = True
        return _report(self.trace, recommendations)


def _binding(bundle, port):
    if not bundle:
        return None
    registry = [r for r in bundle["registry"] if r["port"] == port and r.get("signed_by")]
    orders = [r for r in bundle["orders"] if r["port"] == port]
    if not orders:
        records = registry
    else:
        order = max(orders, key=lambda r: instant(r["completed_at"]))
        after = instant(order["completed_at"])
        records = [r for r in bundle["signed_receipts"] if r["port"] == port and r.get("signed_by")
                   and r["work_order"] == order["id"] and instant(r["recorded_at"]) >= after]
        records += [r for r in registry if instant(r["recorded_at"]) >= after]
    if not records:
        return None
    latest = max(instant(r["recorded_at"]) for r in records)
    serials = {r["serial"] for r in records if instant(r["recorded_at"]) == latest}
    return serials.pop() if len(serials) == 1 else None


def _bindings(bundle, graph):
    if not bundle or not graph:
        return {}
    serials = {key: _binding(bundle, ln["cooling_port"]) for key, ln in graph["lines"].items()}
    return {key: value for key, value in serials.items() if value
            and sum(v == value for v in serials.values()) == 1}


def _valid_window(row):
    low, high = {"loaded": CHECK_WINDOW, "valve_open": CHECK_WINDOW, "background": (5.1, 5.8)}.get(row["window"], (0, -1))
    grid = [i / 10 for i in range(round(low*10), round(high*10)+1)]
    if len(grid) != 8 or row["t_s"] != grid or row["n_valid"] != len(grid) or not row["observed_through"]:
        return False
    age = (instant(row["reviewed_at"]) - instant(row["observed_through"])).total_seconds()
    return 0 <= age <= _BRIEF["maximum_window_end_age_s"]


def _air_fails(row, line):
    if row["scope"] == "HEADER":
        return row["minimum"]["header_bar"] < LIMITS["min_header_bar"]
    measure, limit = (("blow_nl_min", "min_blow_nl_min") if line["air_load"] == "blow"
                      else ("grip_force_n", "min_grip_force_n"))
    return row["minimum"]["air_bar"] < LIMITS["min_air_bar"] or row["minimum"][measure] < LIMITS[limit]


def _water_fails(row):
    return row["minimum"]["flow_lpm"] < LIMITS["min_flow_lpm"] or row["maximum"]["flow_lpm"] > LIMITS["max_flow_lpm"]


def _facts(trace, key):
    proof = {}
    for step in trace:
        row, tool = step["result"], step["tool"]
        if "error" in row:
            continue
        if tool == "get_line_graph":
            proof["graph"] = row
        elif tool == "get_meter_bindings":
            proof["bindings"] = row
        elif tool == "probe_air" and row["window"] == "loaded" and _valid_window(row):
            proof[row["scope"]] = row
        elif tool == "probe_cooling" and _valid_window(row):
            proof[row["serial"], row["window"]] = row
    graph = proof.get("graph")
    if not graph:
        return None, [], ["line_topology"]
    topo = graph["lines"][key]
    graph_id = graph["id"]
    header, endpoint, bundle = proof.get("HEADER"), proof.get(key), proof.get("bindings")
    serial = _bindings(bundle, graph).get(key)
    water = proof.get((serial, "valve_open"))
    if not water and topo["cooling_mode"] == "continuous":
        water = proof.get((serial, "background"))
    for row in (header, endpoint):
        if row and _air_fails(row, topo):
            return HOLD, [graph_id, row["id"]], []
    if water and _water_fails(water):
        return HOLD, [graph_id, bundle["id"], water["id"]], []
    needed = []
    if not header:
        needed.append("common_header_under_load")
    if not endpoint:
        needed.append("loaded_" + topo["air_load"] + "_test_on_" + key)
    if not serial:
        needed.append("signed_meter_assignment_at_" + topo["cooling_port"])
    elif not water:
        needed.append("bound_open_window_for_" + serial)
    ids = [r["id"] for r in (graph, header, endpoint, bundle, water) if r]
    if needed:
        return None, ids, needed
    return RESTART, ids, []


def _report(trace, recommendations):
    lines, first = {}, {}
    seen = {s["result"]["id"] for s in trace if "id" in s["result"]}
    for key in LINES:
        supplied = recommendations.get(key, {}) if isinstance(recommendations, dict) else {}
        supplied = supplied if isinstance(supplied, dict) else {}
        action = supplied.get("action")
        citations = supplied.get("evidence_ids", [])
        citations = citations if isinstance(citations, list) else []
        ids = list(dict.fromkeys(i for i in citations if isinstance(i, str)))
        fact, verified, needs = _facts(trace, key)
        unseen = sorted(set(ids) - seen)
        cited_steps = [s for s in trace if s["result"].get("id") in ids]
        cited_fact, cited_proof, _ = _facts(cited_steps, key)
        sufficient = cited_fact == action and not unseen
        final, guard = action, "SUPPORTED"
        if action not in ACTIONS:
            final, guard = CHECK, "INVALID_ACTION"
        elif action == RESTART and fact != RESTART:
            final, guard = fact or CHECK, "VERIFIED_LIMIT_VIOLATION" if fact == HOLD else "INCOMPLETE_EVIDENCE"
        elif action == RESTART and not sufficient:
            final, guard = CHECK, "INVALID_OR_MISSING_CITATION"
        elif action == HOLD and (fact != HOLD or not sufficient):
            guard = "UNSUPPORTED_HOLD"
        elif action == CHECK and fact:
            guard = "ADDITIONAL_CHECK_REQUESTED"
        lines[key] = {"raw_action": action, "final_action": final, "guard_reason": guard,
                      "guard_changed": action != final, "verified_action": fact, "validated_ids": verified,
                      "cited_verified_action": cited_fact, "cited_validated_ids": cited_proof,
                      "evidence_ids": ids, "unseen_ids": unseen, "needed_fields": needs,
                      "reason": supplied.get("reason", ""), "querying_human": final == CHECK}
        first[key] = None
        for index, step in enumerate(trace, 1):
            prefix = trace[:index]
            verdict, receipts, pending = _facts(prefix, key)
            missing_receipt = next((f for f in pending if f.startswith("signed_meter_assignment_at_")), None)
            # Unresolved signed binding is evidenced by the register, never by skipping its lookup.
            reported_bundle = any(s["tool"] == "get_meter_bindings" and "id" in s["result"] for s in prefix)
            if verdict or (not fact and missing_receipt and reported_bundle):
                first[key] = {"step": index, "tool": step["tool"], "evidence_ids": receipts,
                              "finding": verdict or missing_receipt}
                break
    return {"lines": lines, "first_discriminating_by_line": first, "trace": deepcopy(trace),
            "call_count": len(trace), "action_count": len(trace)+1, "production_command_sent": False}


def _priority_air(history):
    recent = history.get("air_duty_history", {})
    baseline = history.get("air_reference_history", {})
    return (recent.get("status") == "partial" or
            (recent.get("min") is not None and baseline.get("median") is not None
             and recent["min"] < .95 * baseline["median"]))


def run_graph_rules(session):
    """Inspect time-qualified bindings and actual AAS dependencies via the same read-only tools as GPT."""
    inspected = []
    def read(tool, **args):
        if len(inspected) >= session.brief["action_budget_including_report"] - 1:
            raise BudgetExhausted("Final report reserved")
        value = session.call(tool, args)
        inspected.append({"tool": tool, "result": value})
        return value

    def remaining(keys):
        return [key for key in keys if _facts(inspected, key)[0] != HOLD]

    def air():
        if not remaining(LINES):
            return
        read("probe_air", scope="HEADER", window="loaded")
        for key in remaining(LINES):
            read("probe_air", scope=key, window="loaded")

    def water(graph):
        active_lines = remaining(LINES)
        if not active_lines:
            return
        bundle = read("get_meter_bindings")
        serials = _bindings(bundle, graph)
        for key in active_lines:
            if key in serials:
                mode = graph["lines"][key]["cooling_mode"]
                read("probe_cooling", serial=serials[key], window="valve_open" if mode == "pulse" else "background")

    try:
        graph = read("get_line_graph")
        history = read("get_ibm_history")
        if _priority_air(history):
            air()
            water(graph)
        else:
            water(graph)
            air()
    except BudgetExhausted:
        pass
    recommendations = {}
    for key in LINES:
        fact, evidence, needs = _facts(inspected, key)
        reason = {HOLD: "Observed limit violation in " + ", ".join(evidence),
                  RESTART: "Supply, endpoint and bound flow passed their commissioned limits."}.get(fact)
        recommendations[key] = {"action": fact or CHECK, "evidence_ids": evidence,
                                "reason": reason or "Confirm " + ", ".join(needs)}
    return session.finish(recommendations)
