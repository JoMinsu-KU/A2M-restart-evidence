"""Clock-driven reduced-order cooling circuit and timestamped instrument records.

The jet-cooler test rig in Bohacek et al. (2023), Table 1, experiment 2,
supplies a nominal operating point. No casting safety limits are inferred
from that paper. Times are a repeatable virtual UTC clock.
"""
from collections import deque
from datetime import datetime, timedelta, timezone
import math


EPOCH = datetime(2026, 1, 1, 8, tzinfo=timezone.utc)
SCENARIOS = ("normal", "missing", "stale", "partial_blockage")
CIRCUITS = ("C01", "C02")
PROCESS = "DieCastingCooling"
TARGET = "C02"
COMPLETE_S = 2.0
PRIME_S = 4.0
DEFAULT_DURATION = 16.0
PAPER = {
    "doi": "10.3390/jmmp7060212",
    "source": "Bohacek et al., Table 1, Exp. 2 (laboratory jet cooler)",
    "nominal_flow_lph": 120.0,
    "inlet_c": 69.7,
    "outlet_c": 70.5,
    "reported_cooling_power_w": 120.0,
}


def timestamp(seconds):
    return (EPOCH + timedelta(seconds=seconds)).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def phase_at(t):
    if t < COMPLETE_S:
        return "maintenance"
    if t < PRIME_S:
        return "test_setup"
    return "circulation_test"


def reading(t, circuit, scenario):
    """Use a quasi-steady parallel circuit and first-order startup response.

    A pressure-regulated header makes branch flow proportional to 1/sqrt(K).
    K/K_nom = 4 is an injected restriction. Heat load is scaled from the
    measured water temperature rise at reference flow. During low-flow
    startup the load ramps in; these are synthetic signals, not CFD output.
    """
    gain = 1.0
    if scenario == "partial_blockage" and circuit == TARGET:
        gain = 4.0
    reference = PAPER["nominal_flow_lph"] / 60
    steady_flow = reference / math.sqrt(gain)
    if t < 0:
        factor = 1.0
    else:
        factor = -math.expm1(-max(t - PRIME_S, 0.0) / 0.65)
    rise = (PAPER["outlet_c"] - PAPER["inlet_c"]) * reference / steady_flow
    return {
        "flow_lpm": round(steady_flow * factor, 4),
        "inlet_c": PAPER["inlet_c"],
        "outlet_c": round(PAPER["inlet_c"] + rise * factor, 3),
        "sensor_valid": True,
    }


class CoolingRun:
    def __init__(self, scenario="normal"):
        if scenario not in SCENARIOS:
            raise ValueError(f"Unknown cooling scenario {scenario!r}")
        self.scenario = scenario
        self.time_s = 0.0
        self._next_sample = int(PRIME_S)
        self._records = {key: deque(maxlen=24) for key in CIRCUITS}
        for channel in CIRCUITS:
            if channel != TARGET or scenario != "missing":
                self._record(-3, channel, "pre_maintenance_test")

    def _record(self, t, circuit, context):
        self._records[circuit].append({
            "id": f"{circuit}.{int(t):d}",
            "circuit": circuit,
            "sensor": "FT_" + circuit,
            "observed_at": timestamp(t),
            "context": context,
            **reading(t, circuit, self.scenario if t >= 0 else "normal"),
        })

    def advance(self, dt_seconds):
        if not math.isfinite(dt_seconds) or dt_seconds < 0:
            raise ValueError("Simulation timestep must be finite and non-negative")
        self.time_s = round(self.time_s + dt_seconds, 9)
        # The exported evidence is a bounded, contiguous one-Hz review window.
        self._next_sample = max(self._next_sample, math.floor(self.time_s) - 23)
        while self._next_sample <= self.time_s + 1e-10:
            for channel in CIRCUITS:
                if channel == TARGET and self.scenario in ("missing", "stale"):
                    continue
                self._record(self._next_sample, channel, "circulation_test")
            self._next_sample += 1
        return self.frame()

    def frame(self):
        channels = {}
        for circuit in CIRCUITS:
            last = self._records[circuit][-1] if self._records[circuit] else None
            channels[circuit] = {
                k: last[k] if last else None for k in ("flow_lpm", "inlet_c", "outlet_c")
            }
            channels[circuit]["sensor_valid"] = bool(last and last["context"] == "circulation_test"
                and last["sensor_valid"] and not (circuit == TARGET and self.scenario in ("missing", "stale")))
            channels[circuit]["observed_at"] = last["observed_at"] if last else None
        return {"time_s": self.time_s, "timestamp": timestamp(self.time_s),
                "phase": phase_at(self.time_s), "circuits": channels,
                "chiller_ok": True, "maintenance_complete": self.time_s >= COMPLETE_S}

    def evidence(self):
        return {
            "schema_version": 1, "scenario": self.scenario, "process": PROCESS,
            "source": "reduced_order_cooling", "evaluated_at": timestamp(self.time_s),
            "chiller_ok": True,
            "maintenance": {"work_order": "WO-DT-0411", "circuit": TARGET,
                            "completed_at": timestamp(COMPLETE_S) if self.time_s >= COMPLETE_S else None},
            "observations": [dict(row) for key in CIRCUITS for row in self._records[key]],
        }
