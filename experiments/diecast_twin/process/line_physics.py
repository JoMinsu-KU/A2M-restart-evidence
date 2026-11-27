"""Deterministic two-cell utility commissioning experiment (SI except labelled units).

The source restriction acts on a common compressed-air receiver. Coolant in
the two TCU branches is independent of that receiver. Test load, dimensions,
and acceptance limits are synthetic engineering assumptions for this fixture.
"""
import math

from control.cooling import PAPER


LINES = ("A", "B")
REGISTERED = {"A": "FT-A", "B": "FT-B"}
LIMITS = {"min_flow_lpm": 1.8, "max_flow_lpm": 2.2, "min_header_bar": 4.8,
          "min_air_bar": 4.5, "min_grip_force_n": 100., "min_blow_nl_min": 80.}
FINAL_SECOND = 12
SAMPLE_HZ = 10
SOLUTION_HZ = 200
CHECK_WINDOW = (7.1, 7.8)


def simulate(header="normal", meter="verified", restriction=None, record_missing=False,
             swap_profiles=False, air_restriction=None):
    """Return 10 Hz physical readbacks; missing paperwork cannot alter a trajectory.

    Air: isothermal fixed-volume header and two local volumes, fed by linear
    conductances. Q in NL/min and vessel V in litres give dp/dt=Q/(60 V)
    in bar/s with a 1 bar reference. Blow and grip pilot-test loads use
    approximate choked flow proportional to absolute inlet pressure. The
    grip circuit fills a vented chamber and then only consumes bleed air.
    Water: pressure-regulated quadratic resistance plus first-order flow
    transients. A lumped insert exchanges heat with flowing water.
    """
    if header not in ("normal", "low") or meter not in ("verified", "swapped"):
        raise ValueError("Unknown supply condition or meter installation")
    if restriction not in (None, *LINES) or air_restriction not in (None, *LINES):
        raise ValueError("Unknown branch")
    inlet = PAPER["inlet_c"]
    nom_flow = PAPER["nominal_flow_lph"] / 60.
    profiles = {"A": "pulse" if swap_profiles else "continuous",
                "B": "continuous" if swap_profiles else "pulse"}
    serials = REGISTERED if meter == "verified" else {"A": REGISTERED["B"], "B": REGISTERED["A"]}
    source_bar = 6.3
    source_k = 260. if header == "normal" else 24.
    # Small receiver and drops represent the local test distribution manifold.
    receiver_l, drop_l, chamber_l = .65, .12, .065
    header_p = source_bar
    air = {line: source_bar for line in LINES}
    chamber = {line: 0. for line in LINES}
    water = {line: 0. for line in LINES}
    temp = {line: inlet + 4. for line in LINES}
    rows = []
    dt = 1. / SOLUTION_HZ
    for step in range(FINAL_SECOND * SOLUTION_HZ + 1):
        t = step / SOLUTION_HZ
        inflows, details = {}, {}
        for line in LINES:
            pulse = profiles[line] == "pulse"
            valve = (2 <= t < 4 or 6 <= t < 8) if pulse else t >= 1.
            active = 5 <= t < 9 if pulse else 3 <= t < 9
            flow = water[line]
            # Finite water-side conductance and heat-capacity rate in W/K.
            capacity = flow / 60 * 4180
            ua = 36.
            effective_ua = capacity * (-math.expm1(-ua / capacity)) if capacity > .01 else 0.
            removed_w = effective_ua * (temp[line] - inlet)
            outlet = inlet + removed_w / capacity if effective_ua else None
            local = air[line]
            # Gripper closes on an instrumented proof block; no drop is simulated.
            fill = max(0., local - chamber[line]) * 45. if pulse and active else 0.
            blow = (local + 1.) * 16. if active and not pulse else 0.
            force = chamber[line] * 1e5 * math.pi * .02**2 / 4 * .8 if pulse and active else 0.
            details[line] = {
                "profile": profiles[line], "valve_open": valve, "flow_lpm": round(flow, 4),
                "outlet_c": None if outlet is None else round(outlet, 3),
                "die_c": round(temp[line], 4), "loaded": active, "air_bar": round(local, 4),
                "grip_force_n": round(force, 3), "blow_nl_min": round(blow, 3),
                "meter_serial": serials[line],
            }
            k_local = (1.25 if pulse else 18.) if air_restriction == line else 300.
            inflows[line] = k_local * (header_p - local)
            # During the loaded hold a small metered pilot bleed tests the feed,
            # independent of the short cylinder stroke's initial filling demand.
            bleed = .8 * chamber[line] if pulse and active else 0.
            if pulse and not active:
                chamber[line] *= math.exp(-dt / .12)
            else:
                # A held cylinder with a reversible service spool follows the
                # local feed as it sags; include reverse flow in the line balance.
                if pulse and active:
                    fill = (local - chamber[line]) * 45.
                chamber[line] += (fill - bleed) / (60 * chamber_l) * dt
            air[line] += (inflows[line] - blow - fill) / (60 * drop_l) * dt
            target = (nom_flow / (2 if restriction == line else 1)) if valve else 0.
            water[line] += (target - flow) * (-math.expm1(-dt / .18))
            temp[line] += (PAPER["reported_cooling_power_w"] - removed_w) / 1800. * dt
        if step % (SOLUTION_HZ // SAMPLE_HZ) == 0:
            rows.append({"t_s": round(t, 1), "header_bar": round(header_p, 4), "lines": details})
        supply_flow = source_k * max(0., source_bar - header_p)
        header_p += (supply_flow - sum(inflows.values())) / (60 * receiver_l) * dt
    return rows


def meter_evidence(samples, record_missing=False):
    """Expose per-serial readings and the distinct signed handover, if present."""
    readings = {serial: [] for serial in REGISTERED.values()}
    for row in samples:
        for state in row["lines"].values():
            readings[state["meter_serial"]].append({"t_s": row["t_s"], "flow_lpm": state["flow_lpm"]})
    installed = {line: samples[-1]["lines"][line]["meter_serial"] for line in LINES}
    return {"registered": dict(REGISTERED), "receipt": None if record_missing else installed,
            "readings": readings}
