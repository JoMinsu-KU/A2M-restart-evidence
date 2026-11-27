"""Offline, time-bounded evidence from pinned AssetOpsBench extracts.

Queries use an inclusive start/as-of and an exclusive end. Naive IBM telemetry
timestamps are placed on a UTC comparison clock without changing their labels.
No installation or restart authority is inferred from these source records.
"""

import csv
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path


DATA = Path(__file__).resolve().parents[1] / "assets" / "aob"
_ALIASES = {"mp_1": "mp_1", "Chiller 6": "chiller_6", "CHILLER6": "chiller_6", "chiller_6": "chiller_6"}
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_CONTEXT_AS_OF = {109: None, 411: "2018-01-01", 509: "2020-05-04", 1003: "2020-04-27"}


def _instant(value):
    if isinstance(value, datetime):
        instant = value
    elif isinstance(value, str):
        if value.endswith("Z"):
            value = value[:-1] + "+00:00"
        instant = datetime.fromisoformat(value)
    else:
        raise TypeError("Use an ISO date/time string or a datetime.")
    if instant.tzinfo is None:
        return instant.replace(tzinfo=timezone.utc)
    return instant.astimezone(timezone.utc)


@lru_cache(maxsize=1)
def _manifest():
    return json.loads((DATA / "manifest.json").read_bytes())


def _read_product(name):
    data = (DATA / name).read_bytes()
    if sha256(data).hexdigest() != _manifest()["products_sha256"][name]:
        raise ValueError(f"Replay integrity check failed: {name}")
    return data


@lru_cache(maxsize=1)
def _catalog():
    return json.loads(_read_product("catalog.json"))


@lru_cache(maxsize=2)
def _series(key):
    result = []
    for row in csv.DictReader(StringIO(_read_product(key + ".csv").decode())):
        stamp = row.pop("timestamp")
        values = {ch: float(value) for ch, value in row.items() if value}
        result.append((_instant(stamp), stamp, values))
    return result


def _source(key):
    return dict(_manifest()["sources"][key])


def telemetry_window(asset_id, start, end, as_of, channels=None):
    """Select finite measured values; report missing channels, coverage and age.

    Coverage counts nominal clock buckets overlapping the requested window.
    An off-grid sample counts in its actual bucket. Coverage never imputes a
    value, and a historical window can be complete yet stale at decision time.
    """
    if asset_id not in _ALIASES:
        raise ValueError(f"Unknown replay asset: {asset_id}")
    key = _ALIASES[asset_id]
    asset = _catalog()["assets"][key]
    begin, stop, decision = map(_instant, (start, end, as_of))
    if stop <= begin:
        raise ValueError("end must be after start")
    if isinstance(channels, str):
        channels = [channels]
    names = list(dict.fromkeys(asset["channels"] if channels is None else channels))
    if not names or any(ch not in asset["channels"] for ch in names):
        raise ValueError(f"Select channels from {asset['channels']}")

    period = asset["period_s"]
    step = timedelta(seconds=period)
    first_bucket = (begin - _EPOCH) // step
    last_bucket = ((stop - timedelta(microseconds=1)) - _EPOCH) // step
    expected = last_bucket - first_bucket + 1
    buckets = {ch: set() for ch in names}
    counts = dict.fromkeys(names, 0)
    latest = {}
    samples = []
    for observed, stamp, row in _series(key):
        if observed < begin:
            continue
        if observed >= stop or observed > decision:
            break
        values = {ch: row[ch] for ch in names if ch in row}
        if not values:
            continue
        bucket = (observed - _EPOCH) // step
        for ch in values:
            buckets[ch].add(bucket)
            counts[ch] += 1
            latest[ch] = observed
        samples.append({"timestamp": stamp, "values": values})

    per_channel = {}
    for ch in names:
        age = (decision - latest[ch]).total_seconds() if ch in latest else None
        per_channel[ch] = {
            "samples": counts[ch], "covered_bins": len(buckets[ch]), "age_at_as_of_s": age,
            "stale_at_as_of": None if age is None else age > period * 2,
        }
    truncated = decision < stop - timedelta(microseconds=1)
    full = not truncated and all(len(buckets[ch]) == expected for ch in names)
    status = ("complete" if full else "partial") if samples else "unavailable"
    return {
        "asset_id": asset["asset_id"], "siteid": asset["siteid"], "location": asset["location"],
        "source_id": key, "source": _source(key), "status": status, "samples": samples,
        "coverage": {
            "nominal_period_s": period, "expected_bins": expected, "channels": per_channel,
            "samples": len(samples), "first_sample": samples[0]["timestamp"] if samples else None,
            "last_sample": samples[-1]["timestamp"] if samples else None,
            "stale_after_s": period * 2, "as_of_truncated": truncated,
        },
    }


def work_order_records(assetnum, as_of, siteid=None):
    """Read reported seed work orders for an exact assetnum (and optional site).

    Future target/scheduled dates are plans. An actual finish and completed status
    appear only once the completion timestamp is reached. The seed has no audit
    history for approval transitions, so APPR is withheld.
    """
    decision = _instant(as_of)
    result = []
    for record in _catalog()["work_orders"]:
        if record["assetnum"] != assetnum or (siteid is not None and siteid != record["siteid"]):
            continue
        if _instant(record["reportdate"]) > decision:
            continue
        row = dict(record)
        if row["actfinish"] is not None and _instant(row["actfinish"]) > decision:
            row["actfinish"] = None
        if row["status"] == "WAPPR":
            row["status_basis"] = "Awaiting approval in the seed snapshot; no dated approval transition."
        elif row["actfinish"]:
            row["status_basis"] = "Actual finish is visible by the query time."
        else:
            row["status"] = None
            row["status_basis"] = "No dated status transition is visible by the query time."
        row["source_id"] = "work_orders"
        result.append(row)
    return result


def scenario_context(scenario_id, as_of=None):
    """Return the public source question only. Date-gate it for historical tools.

    Date bounds cover the complete period mentioned in each question. They
    describe the replay policy, not an IBM publication or a plant event time.
    """
    number = int(scenario_id)
    row = _catalog()["scenarios"][str(number)]
    bound = _CONTEXT_AS_OF[number]
    if as_of is not None and bound is not None and _instant(as_of) < _instant(bound):
        return None
    return {**row, "source": _source(row["source_id"])}
