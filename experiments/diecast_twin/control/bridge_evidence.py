"""Check whether observed records support a particular operation and asset scope."""

import math

from .reconfig_mcp import digest


def make_receipt(*, asset, scope, sensor, configuration, phase, start, end, metric, unit, value, source_ref):
    payload = dict(
        asset=asset, scope=scope, sensor=sensor, configuration=configuration, phase=phase,
        start=start, end=end, metric=metric, unit=unit, value=value, source_ref=source_ref,
    )
    return {**payload, "receipt_id": digest(payload)}


WORKER_ACTIONS = {
    "UNCONFIRMED_CONFIGURATION": "confirm_current_configuration",
    "UNKNOWN_RECEIPT": "retrieve_observed_record",
    "INVALID_RECEIPT": "retrieve_intact_record",
    "WRONG_ASSET": "verify_target_asset",
    "WRONG_SCOPE": "verify_measurement_location",
    "WRONG_SENSOR": "verify_current_sensor_binding",
    "WRONG_CONFIGURATION": "measure_in_current_configuration",
    "WRONG_PHASE": "measure_in_required_operating_phase",
    "WRONG_QUANTITY_OR_UNIT": "retrieve_required_measurement",
    "STALE_WINDOW": "obtain_fresh_measurement",
    "WRONG_WINDOW": "measure_in_required_window",
    "INCOMPLETE_WINDOW": "obtain_complete_measurement_window",
    "MEASUREMENT_OUT_OF_RANGE": "investigate_out_of_range_measurement",
}


def finite_number(value):
    return type(value) in (int, float) and math.isfinite(value)


def check_receipt(requirement, record):
    if not isinstance(record, dict) or not record.get("source_ref"):
        return ["INVALID_RECEIPT"]
    try:
        body = {key: value for key, value in record.items() if key != "receipt_id"}
        intact = record.get("receipt_id") == digest(body)
    except (TypeError, ValueError):
        intact = False
    start, end, quantity = (record.get(field) for field in ("start", "end", "value"))
    if not intact or not all(map(finite_number, (start, end, quantity))) or start > end:
        return ["INVALID_RECEIPT"]
    clock = requirement.get("as_of")
    earliest, latest, age = (requirement.get(field) for field in ("window_start", "window_end", "max_age"))
    out_of_window = (
        (clock is not None and end > clock)
        or (earliest is not None and start < earliest)
        or (latest is not None and end > latest)
    )
    stale = age is not None and (clock is None or clock - start > age)
    checks = (
        ("WRONG_ASSET", record.get("asset") != requirement["asset"]),
        ("WRONG_SCOPE", record.get("scope") != requirement["scope"]),
        ("WRONG_SENSOR", record.get("sensor") not in requirement["allowed_sensors"]),
        ("WRONG_CONFIGURATION", record.get("configuration") != requirement["configuration"]),
        ("WRONG_PHASE", record.get("phase") != requirement["phase"]),
        ("WRONG_QUANTITY_OR_UNIT",
         (record.get("metric"), record.get("unit")) != (requirement["metric"], requirement["unit"])),
        ("STALE_WINDOW", stale),
        ("WRONG_WINDOW", out_of_window),
    )
    return [failure for failure, failed in checks if failed]


def evaluate(requirement, observed, evidence_ids):
    """Use only already observed records and the trusted AAS/operating context.

    Transport authentication and an authorized, upstream binding are prerequisites.
    A content digest checks replay integrity. It does not authenticate who issued a record.
    """
    by_id = {
        r["receipt_id"]: r for r in observed
        if isinstance(r, dict) and isinstance(r.get("receipt_id"), str)
    }
    failures, admitted = [], []
    if not requirement.get("configuration_authorized", True):
        failures.append("UNCONFIRMED_CONFIGURATION")
    for identifier in dict.fromkeys(evidence_ids):
        if identifier not in by_id:
            failures.append("UNKNOWN_RECEIPT")
            continue
        receipt = by_id[identifier]
        errors = check_receipt(requirement, receipt)
        if errors:
            failures.extend(errors)
        else:
            admitted.append(receipt)

    positions = {(r["start"], r["end"]) for r in admitted}
    n = requirement.get("min_records", 1)
    if len(positions) < n:
        failures.append("INCOMPLETE_WINDOW")
    if admitted and requirement.get("require_complete_span", False):
        bounds = (("window_start", min(r["start"] for r in admitted)),
                  ("window_end", max(r["end"] for r in admitted)))
        if any(requirement.get(field) is not None and not math.isclose(
            requirement[field], actual, rel_tol=0., abs_tol=1e-5,
        ) for field, actual in bounds):
            failures.append("INCOMPLETE_WINDOW")
    cadence = requirement.get("sample_interval")
    if cadence is not None:
        ordered = sorted({r["end"] for r in admitted})
        if any(not math.isclose(b - a, cadence, abs_tol=1e-5) for a, b in zip(ordered, ordered[1:])):
            failures.append("INCOMPLETE_WINDOW")
    low, high = (requirement.get(field) for field in ("min_value", "max_value"))
    if any((low is not None and r["value"] < low) or (high is not None and r["value"] > high) for r in admitted):
        failures.append("MEASUREMENT_OUT_OF_RANGE")

    failures = list(dict.fromkeys(failures))
    actions = [WORKER_ACTIONS[code] for code in failures if code != "INCOMPLETE_WINDOW"]
    if not actions and "INCOMPLETE_WINDOW" in failures:
        actions.append(WORKER_ACTIONS["INCOMPLETE_WINDOW"])
    return {
        "approve": not failures, "checks": failures, "worker_actions": list(dict.fromkeys(actions)),
        "accepted_ids": [r["receipt_id"] for r in admitted],
    }
