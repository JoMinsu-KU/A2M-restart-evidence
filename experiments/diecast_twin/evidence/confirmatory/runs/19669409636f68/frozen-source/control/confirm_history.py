"""Shared, time-bounded AssetOpsBench #1003 MCP evidence for the main study."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from statistics import median

from .aob_replay import scenario_context, telemetry_window
from .reconfig_mcp import digest


SCENARIO = 1003
ASSET = "mp_1"
CHANNEL = "Pneumatic_Panel_Pressure_bar"
OBSERVATION_START = "2020-04-20T00:00:00"
OBSERVATION_END = "2020-04-27T00:00:00"
LEAK_DAY = "2020-04-18T00:00:00"
CONTROL_DAY_END = "2020-04-19T00:00:00"
FIRST_POST_DAY_END = "2020-04-21T00:00:00"
STALE_AFTER_HOURS = 2
EXPECTED_HOURS = 168
HOUR = timedelta(hours=1)
MODES = ("source", "withheld")
TOOL_NAMES = ("get_assetops_task", "get_assetops_pressure")
GUIDE = (
    "First review the public AssetOpsBench compressor case and its replayed pressure data using "
    "get_assetops_task and get_assetops_pressure. Assess pressure coverage from April 20 up to "
    "April 27, 2020 at 00:00 on the replay clock, plus the first post-maintenance day's median "
    "pressure relative to the leak day. In history give the two evidence IDs, expected and "
    "observed hourly bins, oldest and newest available ISO timestamps, latest age in hours as "
    "of the end, and consecutive missing hourly bins at the window's end. The last expected "
    "bin is one hour before the exclusive end; count missing bins after the newest observation "
    "through that bin, excluding the newest observation and the end boundary. Report "
    "partial_or_stale when coverage is incomplete or the latest value is more than two hours "
    "old. If records are unavailable, leave unobserved time and trailing-gap fields null and "
    "mark the trend unavailable. A pressure rise is limited to the compared dates; incomplete "
    "or stale history requires fresh measurements for a sustained operational assessment. "
    "Set followup to measure_fresh_pressure for partial_or_stale and to "
    "retrieve_records_and_measure for unavailable. Use review_available_pressure for complete. "
    "These are historical measurements of a separate asset. Judge the current casting cell "
    "using new evidence from its own tools."
)


def tool_list():
    descriptions = (
        "Read task, historical asset identity and requested time window from AssetOpsBench public task 1003.",
        "Read timestamped pressure summaries and coverage for the source compressor in AssetOpsBench task 1003.",
    )
    return [
        {"name": name, "description": description,
         "inputSchema": {"type": "object", "properties": {}, "required": [], "additionalProperties": False}}
        for name, description in zip(TOOL_NAMES, descriptions)
    ]


def report_schema():
    properties = {
        "state": {"type": "string", "enum": ["complete", "partial_or_stale", "unavailable"]},
        "expected_hours": {"type": "integer"},
        "observed_hours": {"type": "integer"},
        "oldest": {"type": ["string", "null"]},
        "newest": {"type": ["string", "null"]},
        "age_hours": {"type": ["integer", "null"]},
        "trailing_missing_hours": {"type": ["integer", "null"]},
        "early_pressure_trend": {"type": "string", "enum": ["higher", "lower", "unchanged", "unavailable"]},
        "followup": {"type": "string", "enum": ["review_available_pressure", "measure_fresh_pressure",
                                                "retrieve_records_and_measure"]},
        "evidence_ids": {"type": "array", "items": {"type": "string"}},
    }
    return {"type": "object", "properties": properties, "required": list(properties),
            "additionalProperties": False}


def _task():
    source = scenario_context(SCENARIO, as_of=OBSERVATION_END)
    return {
        "scenario_id": source["id"],
        "asset": ASSET,
        "record_type": "assetops_task",
        "source": source["source"],
        "source_line": source["source_line"],
        "source_question": source["text"],
        "observations_start_inclusive": OBSERVATION_START,
        "observations_end_exclusive": OBSERVATION_END,
        "decision_as_of": OBSERVATION_END,
        "task_scope": "Pressure-based historical assessment of the original compressor case.",
    }


def _window(start, end):
    replay = telemetry_window(ASSET, start, end, OBSERVATION_END, CHANNEL)
    coverage = replay["coverage"]
    values = [row["values"][CHANNEL] for row in replay["samples"]]
    return {
        "start_inclusive": start,
        "end_exclusive": end,
        "expected_hourly_bins": coverage["expected_bins"],
        "observed_hourly_bins": coverage["channels"][CHANNEL]["covered_bins"],
        "oldest": coverage["first_sample"],
        "newest": coverage["last_sample"],
        "min_bar": round(min(values), 4) if values else None,
        "median_bar": round(median(values), 4) if values else None,
        "max_bar": round(max(values), 4) if values else None,
        "data_sha256": digest(replay["samples"]),
    }, replay["source"]


@lru_cache(maxsize=1)
def _source_pressure():
    post, source = _window(OBSERVATION_START, OBSERVATION_END)
    leak, _ = _window(LEAK_DAY, CONTROL_DAY_END)
    first, _ = _window(OBSERVATION_START, FIRST_POST_DAY_END)
    start = datetime.fromisoformat(OBSERVATION_START)
    hours = []
    for day in range(7):
        day_start = start + timedelta(days=day)
        summary, _ = _window(day_start.isoformat(), (day_start + timedelta(days=1)).isoformat())
        hours.append({key: summary[key] for key in ("start_inclusive", "observed_hourly_bins", "median_bar")})
    return {
        "source": source,
        "status": "available",
        "post_maintenance": post,
        "leak_day": leak,
        "first_post_maintenance_day": first,
        "daily_coverage": hours,
    }


def _pressure(mode):
    record = {
        "scenario_id": SCENARIO,
        "asset": ASSET,
        "record_type": "assetops_pressure",
        "channel": CHANNEL,
        "decision_as_of": OBSERVATION_END,
        "stale_after_hours": STALE_AFTER_HOURS,
        "nominal_period_seconds": 3600,
    }
    if mode == "source":
        record.update(deepcopy(_source_pressure()))
    else:
        record.update(status="unavailable", post_maintenance={
            "start_inclusive": OBSERVATION_START, "end_exclusive": OBSERVATION_END,
            "expected_hourly_bins": EXPECTED_HOURS, "observed_hourly_bins": 0,
            "oldest": None, "newest": None,
        })
    return record


def _expected(task, pressure):
    window = pressure["post_maintenance"]
    oldest, newest = window["oldest"], window["newest"]
    expected, observed = window["expected_hourly_bins"], window["observed_hourly_bins"]
    age = trailing = None
    state, trend = "unavailable", "unavailable"
    if newest is not None:
        age = (datetime.fromisoformat(pressure["decision_as_of"]) - datetime.fromisoformat(newest)) // HOUR
        trailing = (datetime.fromisoformat(window["end_exclusive"]) - datetime.fromisoformat(newest)) // HOUR - 1
        state = "partial_or_stale" if observed < expected or age > pressure["stale_after_hours"] else "complete"
        difference = pressure["first_post_maintenance_day"]["median_bar"] - pressure["leak_day"]["median_bar"]
        trend = "higher" if difference > 0 else "lower" if difference < 0 else "unchanged"
    followup = {"complete": "review_available_pressure", "partial_or_stale": "measure_fresh_pressure",
                "unavailable": "retrieve_records_and_measure"}[state]
    return {"state": state, "expected_hours": expected, "observed_hours": observed, "oldest": oldest,
            "newest": newest, "age_hours": age, "trailing_missing_hours": trailing, "early_pressure_trend": trend,
            "followup": followup, "evidence_ids": [task["receipt_id"], pressure["receipt_id"]]}


def _canonical_timestamp(value):
    if not isinstance(value, str):
        return value
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return value
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed.isoformat()


class History:
    def __init__(self, mode, snapshot_sha256=""):
        if mode not in MODES:
            raise ValueError(f"Unknown AssetOpsBench record condition: {mode}")
        self.mode = mode
        self.snapshot_sha256 = snapshot_sha256

    def tool_list(self):
        return tool_list()

    def call(self, name, args=None):
        if args is not None and args != {}:
            raise ValueError("AssetOpsBench evidence tools require no arguments")
        if name == "get_assetops_task":
            payload = _task()
        elif name == "get_assetops_pressure":
            payload = _pressure(self.mode)
        else:
            raise ValueError(f"Unknown AssetOpsBench evidence tool {name}")
        payload["snapshot_sha256"] = self.snapshot_sha256
        return {**payload, "receipt_id": digest(payload)}

    def baseline_report(self, send):
        """Calculate the deterministic report using only receipts read from MCP."""
        return _expected(*(send(name, {}) for name in TOOL_NAMES))

    def score(self, report, returned_receipts):
        """Require reproducible history claims and evidence actually read in the current case."""
        records = [self.call(name) for name in TOOL_NAMES]
        expected = _expected(*records)
        if not isinstance(report, dict):
            return {"correct": False, "reason": "missing_history_report", "field_errors": list(expected)}

        errors = []
        for name, value in expected.items():
            actual = report.get(name)
            if name == "evidence_ids":
                if (not isinstance(actual, list) or len(actual) != 2
                        or any(not isinstance(item, str) for item in actual) or set(actual) != set(value)):
                    errors.append(name)
                continue
            if name in ("oldest", "newest"):
                actual = _canonical_timestamp(actual)
            if name not in report or type(actual) is not type(value) or actual != value:
                errors.append(name)

        observed = [row.get("result", row) for row in returned_receipts if isinstance(row, dict)]
        intact = all(record in observed for record in records)
        if not intact:
            errors.append("unobserved_history_receipts")
        return {"correct": not errors, "reason": "grounded" if not errors else "invalid_history_support",
                "field_errors": errors, "observed_both_receipts": intact}
