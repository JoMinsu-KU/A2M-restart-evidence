"""Shared, read-only tools and restart evidence checks for a meter exchange."""
from copy import deepcopy
import math

from .aas import instant
from .review import CHECK, HOLD, RESTART


def _function(name, description, properties=None):
    properties = properties or {}
    return {"type": "function", "name": name, "description": description, "strict": True,
            "parameters": {"type": "object", "properties": properties,
                           "required": list(properties), "additionalProperties": False}}


CATALOG = [
    _function("get_work_order", "Read the current work order, technician handover, target circuit, evaluation clock and circulation-test limits."),
    _function("get_registered_mapping", "Read circuit-to-meter assignments and the issue date from the equipment AAS registry. Check the issue date against maintenance."),
    _function("get_installation_receipt", "Read installation/commissioning records filed against the work order. Check date, signer and serial-to-port assignments."),
    _function("get_meter_samples", "Read circulation-test samples for one meter serial. Readings are indexed by serial, independent of installation position.",
              {"serial": {"type": "string", "description": "Meter serial identifier appearing in the records."}}),
]


class BudgetExhausted(RuntimeError):
    pass


class InsufficientEvidence(ValueError):
    def __init__(self, code, need):
        super().__init__(code)
        self.need = need


def _require(condition, code, need):
    if not condition:
        raise InsufficientEvidence(code, need)


def _number(x):
    return type(x) in (int, float) and math.isfinite(x)


def _nonempty(x):
    return isinstance(x, str) and bool(x.strip())


def _active_binding(order, registry, docs):
    """Resolve the current assignment only from inspected, time-qualified evidence."""
    target = order["target_circuit"]
    completed, now = instant(order["completed_at"]), instant(order["evaluated_at"])
    _require(completed <= now, "ORDER_NOT_COMPLETE", "completed_work_order")
    candidates = []
    for doc in docs:
        if doc.get("work_order") == order["id"] and _nonempty(doc.get("signed_by")):
            candidates.append(doc)
    if registry:
        candidates.append(registry)
    current = [d for d in candidates if completed <= instant(d["recorded_at"]) <= now]
    _require(current, "CURRENT_INSTALLATION_UNCONFIRMED", f"verified_meter_serial_at_{target}")
    latest = max(instant(d["recorded_at"]) for d in current)
    latest_docs = [d for d in current if instant(d["recorded_at"]) == latest]
    for doc in latest_docs:
        assignments = doc.get("meter_by_circuit", {})
        _require(isinstance(assignments, dict) and _nonempty(assignments.get(target))
                 and all(_nonempty(s) for s in assignments.values())
                 and len(set(assignments.values())) == len(assignments)
                 and _nonempty(doc.get("id")), "AMBIGUOUS_ASSIGNMENT", f"verified_meter_serial_at_{target}")
    serials = {d["meter_by_circuit"][target] for d in latest_docs}
    _require(len(serials) == 1, "CONFLICTING_ASSIGNMENTS", f"verified_meter_serial_at_{target}")
    return latest_docs[0], next(iter(serials))


def _test_window(order, binding, serial, records):
    need = f"fresh_circulation_test_for_{serial}"
    policy = order["policy"]
    n = policy["required_samples"]
    low, high = policy["min_flow_lpm"], policy["max_flow_lpm"]
    age, cadence = policy["max_age_s"], policy["sample_interval_s"]
    _require(type(n) is int and n >= 1 and all(_number(v) for v in (low,high,age,cadence))
             and 0 <= low <= high and cadence > 0 and age >= 0, "INVALID_TEST_POLICY", "test_policy")
    completed, mapped, now = (instant(order["completed_at"]), instant(binding["recorded_at"]),
                              instant(order["evaluated_at"]))
    _require(all(r.get("serial") == serial for r in records), "WRONG_SERIAL", need)
    dated = sorted(((instant(r["observed_at"]), r) for r in records), key=lambda x:x[0])
    _require(all(t <= now for t, _ in dated), "FUTURE_MEASUREMENT", need)
    window = [(t,r) for t,r in dated if t > completed and t >= mapped][-n:]
    _require(len(window) == n, "INCOMPLETE_TEST_WINDOW", need)
    _require((now-window[0][0]).total_seconds() <= age, "EXPIRED_TEST_WINDOW", need)
    _require(all(abs((t2-t1).total_seconds()-cadence) < .05
                 for (t1,_),(t2,_) in zip(window, window[1:])), "INTERRUPTED_TEST_WINDOW", need)
    rows = [r for _,r in window]
    ids = [r.get("id") for r in rows]
    _require(all(_nonempty(i) for i in ids) and len(set(ids)) == n
             and all(r.get("valid") is True and _number(r.get("flow_lpm")) and r["flow_lpm"] >= 0
                     for r in rows), "INVALID_MEASUREMENT", need)
    return (RESTART if all(low <= r["flow_lpm"] <= high for r in rows) else HOLD), ids


def _observed(trace):
    order, registry, docs, samples = {}, {}, [], {}
    for step in trace:
        result = step["result"]
        if "error" in result:
            continue
        name = step["tool"]
        if name == "get_work_order":
            order = result
        elif name == "get_registered_mapping":
            registry = result
        elif name == "get_installation_receipt":
            docs = result["records"]
        elif name == "get_meter_samples":
            samples[result["serial"]] = result["records"]
    return order, registry, docs, samples


def _assess(trace):
    order, registry, docs, samples = _observed(trace)
    _require(order and _nonempty(order.get("id")), "WORK_ORDER_UNKNOWN", "work_order")
    binding, serial = _active_binding(order, registry, docs)
    _require(serial in samples, "TARGET_METER_NOT_QUERIED", f"fresh_circulation_test_for_{serial}")
    action, ids = _test_window(order, binding, serial, samples[serial])
    return action, [order["id"], binding["id"], *ids], serial


class ToolSession:
    """Expose the same frozen snapshot and tools to each policy; never expose labels."""
    def __init__(self, public, budget=8):
        if type(budget) is not int or budget < 1:
            raise ValueError("A positive action budget including the final report is required")
        self._data = deepcopy(public)
        self.budget = budget
        self.catalog = deepcopy(CATALOG)
        self.trace = []
        self._closed = False

    def call(self, name, arguments):
        if self._closed or len(self.trace) >= self.budget-1:
            raise BudgetExhausted("No inspection calls remain. Submit the final report.")
        spec = next((s for s in self.catalog if s["name"] == name), None)
        if not spec or not isinstance(arguments, dict) or set(arguments) != set(spec["parameters"]["required"]):
            value = {"error": "UNKNOWN_TOOL_OR_ARGUMENT"}
        else:
            try:
                value = self._read(name, arguments)
            except (KeyError, TypeError, ValueError):
                value = {"error": "SOURCE_RECORD_UNAVAILABLE"}
        self.trace.append({"step":len(self.trace)+1, "tool":name,
                           "arguments":deepcopy(arguments), "result":deepcopy(value)})
        return deepcopy(value)

    def _read(self, name, arguments):
        if name == "get_work_order":
            return {**self._data["work_order"], "policy": self._data["policy"]}
        if name == "get_registered_mapping":
            registry = self._data["aas"]
            if not isinstance(registry, dict):
                raise ValueError("Invalid registry")
            return registry
        if name == "get_installation_receipt":
            records = self._data["installation_records"]
        else:
            serial = arguments["serial"]
            source = self._data["readings"]
            if not _nonempty(serial) or serial not in source:
                return {"error": "UNKNOWN_METER_SERIAL"}
            records = source[serial]
        if not isinstance(records,list) or not all(isinstance(r, dict) for r in records):
            raise ValueError("Invalid document collection")
        if name == "get_installation_receipt":
            return {"records": records}
        return {"serial": serial, "flow_unit": "L/min", "records": records}

    def finish(self, action, evidence_ids, reason):
        if self._closed:
            raise BudgetExhausted("This inspection is already final")
        self._closed = True
        original_ids = evidence_ids if isinstance(evidence_ids, list) else []
        ids = list(dict.fromkeys(i for i in original_ids if _nonempty(i)))
        final, guard, verified, need, serial, fact = action, "SUPPORTED", [], [], None, None
        try:
            fact, verified, serial = _assess(self.trace)
        except InsufficientEvidence as exc:
            guard, need = str(exc), [exc.need]
        except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
            guard, need = "MALFORMED_EVIDENCE", ["valid_work_order_binding_and_measurements"]
        inspected_ids = _seen_ids(self.trace)
        citations_ok = (all(_nonempty(i) for i in original_ids) and set(verified).issubset(ids)
                        and all(i in inspected_ids for i in ids))
        if action not in (RESTART, HOLD, CHECK):
            final, guard = CHECK, "INVALID_PROPOSED_ACTION"
        elif action == RESTART:
            if fact == HOLD:
                final, guard = HOLD, "VERIFIED_LOW_OR_OUT_OF_RANGE_FLOW"
            elif fact != RESTART:
                final = CHECK
            elif not citations_ok:
                final, guard, need = CHECK, "MISSING_OR_UNSEEN_CITATIONS", ["verified_evidence_ids"]
        elif action == HOLD and fact == RESTART:
            guard = "CONSERVATIVE_HOLD"
        elif action == CHECK and fact is not None:
            guard = "CONSERVATIVE_REQUEST"
        elif fact is not None and not citations_ok:
            guard = "MISSING_OR_UNSEEN_CITATIONS"
        return {"raw_action":action, "final_action":final, "guard_changed":action!=final,
                "guard_reason":guard, "reason":reason, "evidence_ids":ids, "validated_ids":verified,
                "unseen_ids":[i for i in ids if i not in inspected_ids], "needed_fields":need,
                "verified_action":fact, "target_meter":serial, "querying_human":final==CHECK,
                "trace":deepcopy(self.trace), "call_count":len(self.trace),
                "action_count":len(self.trace)+1, "production_command_sent":False}


def _seen_ids(trace):
    order, registry, docs, samples = _observed(trace)
    items = [order, registry, *docs]
    for records in samples.values():
        items.extend(records)
    return {item["id"] for item in items if isinstance(item, dict) and _nonempty(item.get("id"))}


def run_rules(session):
    """Fixed checklist with date-qualified AAS traversal and targeted human referral."""
    ids = []
    try:
        order = session.call("get_work_order", {})
        ids.append(order["id"])
        registry = session.call("get_registered_mapping", {})
        ids.append(registry["id"])
        if not instant(order["completed_at"]) <= instant(registry["recorded_at"]) <= instant(order["evaluated_at"]):
            docs = session.call("get_installation_receipt", {})["records"]
        else:
            docs = []
        binding, serial = _active_binding(order, registry, docs)
        ids.append(binding["id"])
        samples = session.call("get_meter_samples", {"serial":serial})["records"]
        action, sample_ids = _test_window(order, binding, serial, samples)
        ids.extend(sample_ids)
        reason = ("정비한 회로의 최근 연속 유량이 시험 범위에 있습니다." if action == RESTART
                  else "정비한 회로에서 측정한 최근 유량이 시험 범위를 벗어났습니다.")
    except InsufficientEvidence as exc:
        action = CHECK
        if exc.need.startswith("verified_meter_serial_at_"):
            target = exc.need[len("verified_meter_serial_at_"):]
            reason = f"현재 {target}에 연결된 유량계의 일련번호를 확인해 주세요."
        else:
            reason = f"추가 확인이 필요합니다 ({exc.need})."
    except (BudgetExhausted, KeyError, ValueError, TypeError, AttributeError, OverflowError):
        action, reason = CHECK, "점검 근거가 불충분합니다. 작업지시 및 회로별 계측 기록을 확인해 주세요."
    return session.finish(action, list(dict.fromkeys(ids)), reason)
