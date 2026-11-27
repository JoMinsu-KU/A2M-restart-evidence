"""Auditable, deterministic A2M tool-use policy for supervised simulation."""
from . import aas
from .cooling import PROCESS


RESTART = "RECOMMEND_RESTART"
CHECK = "REQUEST_CHECK"
HOLD = "HOLD"
EXPECTED = {"normal": RESTART, "missing": CHECK, "stale": CHECK, "partial_blockage": HOLD}


def decision(action, reason, ids=()):
    return {"action": action, "reason": reason, "evidence_ids": list(ids), "final_authority": "operator",
            "scope": "simulated circulation test", "production_command_sent": False}


def assess(process, work, instrument):
    now = aas.instant(aas.val(process, "EvaluatedAt"))
    if aas.val(process, "ChillerReady") != "true":
        return decision(HOLD, "CHILLER_UNAVAILABLE")
    if not work["completed_at"] or aas.instant(work["completed_at"]) > now:
        return decision(CHECK, "OPEN_MAINTENANCE_ORDER")
    if instrument["circuit"] != work["target_circuit"] or instrument["flow_unit"] != "L/min":
        return decision(CHECK, "EVIDENCE_BINDING_OR_UNIT_MISMATCH")
    rows = sorted(instrument["records"], key=lambda r: aas.instant(r["observed_at"]))
    if not rows:
        return decision(CHECK, "MISSING_TARGET_MEASUREMENT")
    if any(aas.instant(r["observed_at"]) > now for r in rows):
        return decision(CHECK, "FUTURE_OBSERVATION")
    completed = aas.instant(work["completed_at"])
    tested = [r for r in rows if aas.instant(r["observed_at"]) > completed and r["context"] == "circulation_test"]
    if not tested:
        return decision(CHECK, "NO_POST_MAINTENANCE_TEST", [rows[-1]["id"]])
    policy = aas.child(process, "ReviewPolicy")
    count = int(aas.val(policy, "RequiredConsecutiveSamples"))
    fresh = float(aas.val(policy, "MaxAgeSeconds"))
    interval = float(aas.val(policy, "SampleIntervalSeconds"))
    lower = float(aas.val(policy, "LowerFlow"))
    upper = float(aas.val(policy, "UpperFlow"))
    window = tested[-count:]
    ids = [r["id"] for r in window]
    if len(window) != count or (now - aas.instant(window[0]["observed_at"])).total_seconds() > fresh:
        return decision(CHECK, "INCOMPLETE_OR_EXPIRED_TEST_WINDOW", ids)
    if any(not r["valid"] for r in window):
        return decision(CHECK, "SENSOR_QUALITY", ids)
    gaps = [(aas.instant(b["observed_at"]) - aas.instant(a["observed_at"])).total_seconds()
            for a, b in zip(window, window[1:])]
    if any(abs(gap - interval) > 0.05 for gap in gaps):
        return decision(CHECK, "INTERRUPTED_TEST_WINDOW", ids)
    if any(not lower <= r["flow_lpm"] <= upper for r in window):
        return decision(HOLD, "FLOW_OUTSIDE_SIMULATED_TEST_BAND", ids)
    return decision(RESTART, "TARGET_TEST_WINDOW_IN_BAND", ids)


def _plan():
    trace = []
    def call(name, args):
        result = yield name, args
        trace.append({"step": len(trace) + 1, "tool": name, "arguments": args, "result": result})
        return result

    available = yield from call("check_available_processes", {})
    if PROCESS not in [x["aas_name"] for x in available["available"]]:
        raise ValueError("The A2M process is not registered")
    process = yield from call("get_submodels", {"process_name": PROCESS})
    work = yield from call("get_maintenance", {"process_name": PROCESS})
    asof = aas.instant(aas.val(process, "EvaluatedAt"))
    complete = work["completed_at"] and aas.instant(work["completed_at"]) <= asof
    header = aas.val(process, "ChillerReady") == "true"
    baseline = decision(RESTART, "HEADER_READY_AND_ORDER_CLOSED") if complete and header else decision(CHECK, "HEADER_OR_ORDER")
    measurements = yield from call("get_circuit_observations", {"circuit": work["target_circuit"]})
    return {"policy": "deterministic_a2m_evidence_review", "decision": assess(process, work, measurements),
            "baseline": baseline, "target_circuit": work["target_circuit"], "trace": trace}


def review_blocking(client):
    plan = _plan()
    request = next(plan)
    while True:
        response = client.call(*request)
        try:
            request = plan.send(response)
        except StopIteration as finished:
            return finished.value


async def review(client):
    plan = _plan()
    request = next(plan)
    while True:
        response = await client.call(*request)
        try:
            request = plan.send(response)
        except StopIteration as finished:
            return finished.value
