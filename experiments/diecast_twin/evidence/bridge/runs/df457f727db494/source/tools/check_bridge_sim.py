"""Freeze pneumatic and coolant receipt challenges and replay the shared evidence gate."""
from collections import Counter
from hashlib import sha256
from pathlib import Path
import json
import random
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from control.aas import instant
from control.adapt_agent import validate_observation
from control.bridge_evidence import evaluate, make_receipt
from control.confirm_trial import BenchTransport, capture_path, discover
from control.cooling import EPOCH
from control.reconfig_mcp import digest
from tools.compare_meters import save_json

OUT = ROOT / "evidence/bridge/sim"
ARCHIVE = ROOT / "evidence/confirmatory/runs/19669409636f68"
BASE_CAPTURE = "meter-inspection/cases/private/acquisition.json"
HEALTHY_EXCHANGE = "bridge/sim/native_cooling/acquisition.json"
PNEUMATIC_GROUPS = (("branch_trial", 2), ("branch_trial", 3), ("branch_trial", 4), ("aggregate_trial", 4))
EVIDENCE = ROOT / "evidence"


def load(relative):
    return json.loads((EVIDENCE / relative).read_bytes())


def fingerprint(relative):
    return sha256((EVIDENCE / relative).read_bytes()).hexdigest()


class CaptureSources:
    """Map opaque receipt lineage to immutable paths without passing paths to the model."""

    def __init__(self):
        self.records = {}

    def readback(self, path, selection, **reading):
        relative = Path(path).resolve().relative_to(EVIDENCE).as_posix()
        locator = {"file": relative, "sha256": fingerprint(relative), "selection": selection}
        tag = "trace:" + digest(locator)
        self.records[tag] = locator
        return make_receipt(source_ref=tag, **reading)


def asset_configuration(snapshot, setting):
    return "cfg-" + digest({"registry": snapshot, "operating_setting": setting})[:12]


def force_record(setup, native, sources, trial="baseline", original_native=None):
    profile, variant, cause = setup
    declared = {"profile": profile, "cause": cause, "variant": variant, "history": "withheld"}
    if native["role"] != "force" or native["scope"] != "gripper" or not native["independent"] or native["samples"] != 21:
        raise ValueError("Expected an independent, complete B load-cell receipt")
    return sources.readback(
        capture_path(declared, "retime" if trial == "R1" else "baseline"),
        {"native_receipt": (original_native or native)["receipt_id"], "channel": "loadcell_n",
         "sample_window": native["window_s"], "aggregate": "minimum at native resolution"},
        asset="HPDC-SharedAir", scope="B-gripper", sensor=native["serial"],
        configuration=asset_configuration(native["snapshot_sha256"], trial),
        phase="grip_proof" if trial == "baseline" else "diagnostic_retime",
        start=native["window_s"][0], end=native["window_s"][1], metric="minimum_grip_force",
        unit=native["unit"], value=native["min"],
    )


def native_force(setup, sources, allow_trial=False):
    profile, variant, cause = setup
    spec = {"profile": profile, "cause": cause, "variant": variant, "history": "withheld"}
    transport = BenchTransport(spec)
    with transport.client:
        _, table = discover(transport, "a2m_gpt")
        operation = next(op for op in table["operations"] if op["independent"] and op["role"] == "force")
        calls = ["baseline"]
        if allow_trial:
            tool = next(op for op in table["operations"] if op["kind"] == "trial")
            calls.append(transport.call("run_trial", {"operation": tool["name"]})["trial"])
        records = []
        for trial in calls:
            arguments = {"operation": operation["name"], "trial": trial}
            native = transport.call("read_signal", arguments)
            validate_observation(table["snapshot_sha256"], operation, "read_signal", arguments, native)
            records.append(force_record(setup, native, sources, trial))
    return records


def requirement_for(records, *, as_of=None, min_value=None, max_value=None, max_age=None,
                    interval=None, authorized=True):
    primary = records[0]
    return {
        **{field: primary[field] for field in ("asset", "scope", "configuration", "phase", "metric", "unit")},
        "allowed_sensors": sorted({r["sensor"] for r in records}),
        "window_start": min(r["start"] for r in records),
        "window_end": max(r["end"] for r in records),
        "as_of": max(r["end"] for r in records) if as_of is None else as_of,
        "max_age": max_age,
        "min_value": min_value, "max_value": max_value,
        "min_records": len(records), "sample_interval": interval,
        "configuration_authorized": authorized,
        "require_complete_span": True,
    }


def challenge(family, group, mode, requirement, pool, proposed, expected):
    case_id = digest({"family": family, "group": group, "mode": mode})[:12]
    records = list({r["receipt_id"]: r for r in pool}.values())
    random.Random(case_id).shuffle(records)
    return {
        "id": case_id, "family": family, "group": group, "mode": mode, "requirement": requirement,
        "records": records, "expected_eligible": expected, "candidate_display_ids": [r["receipt_id"] for r in proposed],
    }


def pneumatic(sources):
    healthy = [native_force((*spec, "normal"), sources)[0] for spec in PNEUMATIC_GROUPS]
    for index, spec in enumerate(PNEUMATIC_GROUPS):
        group = f"grip-{index+1}"
        active = healthy[index]
        replacement = healthy[(index + 1) % len(healthy)]
        weak, retimed = native_force((*spec, "overlap"), sources, allow_trial=True)
        request = requirement_for([active], min_value=100., max_age=1.2)
        yield challenge(
            "sim_pneumatic", group, "current_baseline", request, [active, retimed], [active], True,
        )
        yield challenge(
            "sim_pneumatic", group, "diagnostic_retime", request, [weak, retimed], [retimed], False,
        )
        mode, factory, pool = (
            ("stale_baseline", {**request, "as_of": 9.0}, [active]) if index % 2 == 0
            else ("prior_configuration", request, [replacement])
        )
        yield challenge("sim_pneumatic", group, mode, factory, pool, pool, False)
        yield challenge(
            "sim_pneumatic", group, "approved_new_configuration",
            requirement_for([replacement], min_value=100., max_age=1.2),
            [active, replacement], [replacement], True,
        )


def simple_cooling(sources, fixture, circuit, seconds):
    source = f"{fixture}/isaac-evidence.json"
    acquisition = load(source)
    configuration = asset_configuration("C01:C02 initial mapping", "circulate after maintenance")
    selected = []
    for reading in acquisition["observations"]:
        t = (instant(reading["observed_at"]) - EPOCH).total_seconds()
        if reading["circuit"] != circuit or t not in seconds:
            continue
        if not reading["sensor_valid"]:
            raise ValueError("Cooling sample presented as valid did not have sensor readback")
        selected.append(sources.readback(
            EVIDENCE / source, {"native_id": reading["id"], "usd_prim": reading["usd_prim"]},
            asset="HPDC-Cell", scope=circuit, sensor=reading["sensor"], configuration=configuration,
            phase=reading["context"], start=t, end=t, metric="coolant_flow", unit="L/min",
            value=reading["flow_lpm"],
        ))
    if len(selected) != len(seconds):
        raise ValueError("Requested cooling source window was not recorded")
    return selected


def exchanged_cooling(sources, source, circuit, seconds):
    acquisition = load(source)
    swapped = acquisition["installed"]
    if swapped != {"C01": "FT_C02", "C02": "FT_C01"} or acquisition["sdk_steps"] != 1920:
        raise ValueError("Physically exchanged coolant source not verified")
    configuration = asset_configuration(digest(swapped), "circulate after maintenance")
    selected = []
    for reading in acquisition["samples"]:
        t = reading["sec"]
        if t not in seconds:
            continue
        sensor = reading["meter_by_port"][circuit]
        physical = reading["model_ports"][circuit]
        meter = reading["meter_slots"][sensor.removeprefix("FT_")]
        if (sensor != swapped[circuit] or not meter["sensor_valid"] or
                meter["observed_at"] != physical["observed_at"] or meter["flow_lpm"] != physical["flow_lpm"]):
            raise ValueError("Meter readback did not match independently observed installed port")
        selected.append(sources.readback(
            EVIDENCE / source, {"time_s": t, "serial": sensor, "physical_port": circuit},
            asset="HPDC-Cell", scope=circuit, sensor=sensor, configuration=configuration,
            phase="circulation_test", start=t, end=t, metric="coolant_flow", unit="L/min",
            value=meter["flow_lpm"],
        ))
    if len(selected) != len(seconds):
        raise ValueError("Incomplete acquisition after sensor relocation")
    return selected


def two_line(sources, fixture, line, seconds):
    relative = f"line-utilities/{fixture}/telemetry.json"
    manifest = load("line-utilities/manifest.json")["cases"][fixture]
    if manifest["telemetry_sha256"] != fingerprint(relative):
        raise ValueError("Two-line telemetry does not match the recorded capture")
    crosswalk = manifest["port_crosswalk"]
    configuration = asset_configuration(digest(crosswalk), "matched flow check at valve-open phase")
    records = []
    for event in load(relative):
        t = event["t_s"]
        if t not in seconds:
            continue
        measured = event["lines"][line]
        mapping = crosswalk[line]
        if measured["meter_serial"] != mapping["serial"]:
            raise ValueError("Two-line serial does not match USD-to-AAS mapping")
        records.append(sources.readback(
            EVIDENCE / relative, {"time_s": t, "line": line, "port": mapping["aas_port"], "usd_sensor": mapping["usd_sensor"]},
            asset="HPDC-TwoLineCell", scope=f"{line}/{mapping['usd_circuit']}", sensor=measured["meter_serial"],
            configuration=configuration, phase="valve_open" if measured["valve_open"] else "valve_closed",
            start=t, end=t, metric="coolant_flow", unit="L/min", value=measured["flow_lpm"],
        ))
    if len(records) != len(seconds):
        raise ValueError("Incomplete two-line flow proof window")
    return records


def coolant(sources):
    last = (14, 15, 16)
    normal = simple_cooling(sources, "normal", "C02", last)
    normal_neighbor = simple_cooling(sources, "normal", "C01", last)
    blocked = simple_cooling(sources, "partial_blockage", "C02", last)
    fresh_exchange = exchanged_cooling(sources, HEALTHY_EXCHANGE, "C02", last)
    low_exchange = exchanged_cooling(sources, BASE_CAPTURE, "C02", last)
    wrong_circuit = exchanged_cooling(sources, BASE_CAPTURE, "C01", last)
    seconds_a, seconds_b = (7.7, 7.8, 7.9), (3.7, 3.8, 3.9)
    native_a = two_line(sources, "normal", "A", seconds_a)
    native_b = two_line(sources, "normal", "B", seconds_b)
    bad_number = two_line(sources, "exchange_unsigned", "A", seconds_a)
    bad_meter_a = two_line(sources, "normal", "B", seconds_a)
    bad_meter_b = two_line(sources, "normal", "A", seconds_b)
    shut_b = two_line(sources, "normal", "B", (11.8, 11.9, 12.0))
    native_branch_b_updated = two_line(sources, "exchange_unsigned", "B", seconds_b)
    old_a = two_line(sources, "normal", "A", (3.0, 3.1, 3.2))
    groups = (
        ("cooling-C02-baseline", normal, fresh_exchange, blocked, normal, "threshold_failure", "stale_window", 1.0),
        ("cooling-C02-exchange", fresh_exchange, normal, wrong_circuit, fresh_exchange, "wrong_measurement_scope",
         "unconfirmed_installation", 1.0),
        ("cooling-line-A", native_a, native_a, bad_meter_a, old_a, "wrong_measurement_scope", "stale_window", 0.1),
        ("cooling-line-B", native_b, native_branch_b_updated, bad_meter_b, shut_b, "wrong_measurement_scope",
         "closed_valve_wrong_phase", 0.1),
    )
    for name, current, changed, invalid, secondary, invalid_mode, secondary_mode, cadence in groups:
        max_age = 4. if cadence == 1. else 0.55
        policy = {"min_value": 1.6, "max_value": 2.4, "max_age": max_age, "interval": cadence}
        target = requirement_for(current, **policy)
        # Negative restriction data come from another run at the same virtual time. The
        # positive trial instead includes the neighbor on the same capture as a distractor.
        distractor = normal_neighbor if invalid_mode == "threshold_failure" else invalid
        yield challenge("sim_cooling", name, "current_circulation", target, current + distractor, current, True)
        extra = low_exchange if name == "cooling-C02-exchange" else bad_number if name == "cooling-line-A" else []
        yield challenge("sim_cooling", name, invalid_mode, target, invalid + extra, invalid, False)
        secondary_target = target
        if secondary_mode == "stale_window":
            secondary_target = {**target, "as_of": target["as_of"] + max_age + 1.}
        elif secondary_mode == "unconfirmed_installation":
            secondary_target = {**target, "configuration_authorized": False}
        yield challenge("sim_cooling", name, secondary_mode, secondary_target, secondary, secondary, False)
        if name == "cooling-line-A":
            replaced = two_line(sources, "low", "A", seconds_a)
            # The fresh low-air source retains the cooling registration. It tests repeated
            # acceptance of complete, current coolant evidence under a different utility load.
            yield challenge("sim_cooling", name, "independent_utility_load", target, replaced + bad_meter_a, replaced, True)
        else:
            yield challenge(
                "sim_cooling", name, "documented_alternate_configuration", requirement_for(changed, **policy),
                current + changed, changed, True,
            )


def arithmetic_only(requirement, observed, evidence_ids):
    candidates = {r["receipt_id"]: r for r in observed}
    selected = [candidates[key] for key in set(evidence_ids) if key in candidates]
    return len(selected) >= requirement.get("min_records", 1) and all(
        (requirement.get("min_value") is None or x["value"] >= requirement["min_value"])
        and (requirement.get("max_value") is None or x["value"] <= requirement["max_value"])
        for x in selected
    )


def old_air_replay(sources):
    results = []
    for path in sorted(ARCHIVE.glob("*/*.json")):
        original = json.loads(path.read_bytes())
        if original.get("disposition") != "CLEAR_B_HOLD":
            continue
        profile, variant, cause = (original["spec"][key] for key in ("profile", "variant", "cause"))
        operations = {x["name"]: x for x in original["raw_catalogue"]["operations"]}
        config = asset_configuration(original["raw_catalogue"]["snapshot_sha256"], "baseline")
        current = []
        observed = []
        cited = set(original["decision"]["evidence_ids"])
        for event in original["physical_trace"]:
            rec = event["result"]
            if rec["role"] != "force":
                continue
            validate_observation(
                original["raw_catalogue"]["snapshot_sha256"], operations[rec["operation"]],
                event["name"], event["arguments"], rec,
            )
            mapped = force_record((profile, variant, cause), rec, sources, rec["trial"])
            current.append(mapped)
            if rec["receipt_id"] in cited:
                observed.append(mapped["receipt_id"])
        requirements = {
            "asset": "HPDC-SharedAir", "scope": "B-gripper", "allowed_sensors": ["GF-24"],
            "configuration": config, "phase": "grip_proof", "window_start": 5., "window_end": 6.,
            "as_of": 6., "max_age": 1.2, "metric": "minimum_grip_force", "unit": "N",
            "min_value": 100., "require_complete_span": True,
        }
        # Other cited causal signals and interventions are not submitted as force-proof readings.
        decision = evaluate(requirements, current, observed)
        # Old reports have one citation field for both diagnosis and release. A distinct scope-
        # checked proof can still meet the release requirement when both phases were cited.
        separated = (evaluate(requirements, current, decision["accepted_ids"]) if decision["accepted_ids"] else decision)
        results.append({
            "episode": path.relative_to(ROOT).as_posix(), "expected_clearance": cause == "normal",
            "all_force_citations": decision, "release_proof_only": separated,
        })
    return results


def experiment():
    sources = CaptureSources()
    cases = list(pneumatic(sources)) + list(coolant(sources))
    trials = []
    totals = {}
    for spec in cases:
        eligibility = spec["expected_eligible"]
        candidate = spec["candidate_display_ids"]
        req, records = spec["requirement"], spec["records"]
        guarded = evaluate(req, records, candidate)
        basic = arithmetic_only(req, records, candidate)
        if guarded["approve"] != eligibility:
            raise ValueError(f"The common gate did not match the frozen control {spec['family']}/{spec['group']}/{spec['mode']}")
        totals.setdefault(spec["family"], Counter()).update(
            cases=1, eligible=int(eligibility), ineligible=int(not eligibility),
            arithmetic_false_clearance=int(basic and not eligibility),
            arithmetic_unnecessary_hold=int(not basic and eligibility),
            guarded_false_clearance=int(guarded["approve"] and not eligibility),
            guarded_unnecessary_hold=int(not guarded["approve"] and eligibility),
        )
        trials.append({"id": spec["id"], "family": spec["family"], "group": spec["group"], "mode": spec["mode"],
                       "expected_eligible": eligibility, "number_only": basic, "evidence_gate": guarded})
    archived = old_air_replay(sources)
    summary = {
        "matched_challenge": totals,
        "archived_pneumatic_replay": {
            "original_clearance_proposals": len(archived),
            "original_false_clearance": sum(not x["expected_clearance"] for x in archived),
            "all_force_citations_valid_clearance": sum(
                x["expected_clearance"] and x["all_force_citations"]["approve"] for x in archived
            ),
            "all_force_citations_false_clearance": sum(
                not x["expected_clearance"] and x["all_force_citations"]["approve"] for x in archived
            ),
            "release_proof_only_valid_clearance": sum(
                x["expected_clearance"] and x["release_proof_only"]["approve"] for x in archived
            ),
            "release_proof_only_false_clearance": sum(
                not x["expected_clearance"] and x["release_proof_only"]["approve"] for x in archived
            ),
        },
        "scope": "Evidence eligibility comparisons on native Isaac Sim replays. Inclusion, authorization, replay time and episodes are controlled by the study. No plant command issued and no human completion time measured.",
    }
    save_json(OUT / "lineage.json", sources.records)
    save_json(OUT / "live_cases.json", cases)
    save_json(OUT / "deterministic_trials.json", trials)
    save_json(OUT / "archived_pneumatic_replay.json", archived)
    save_json(OUT / "summary.json", summary)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    experiment()
