"""Four matched pneumatic alarms in a virtual steady-state commissioning fixture.

The public file is an observation bank for selective tool access. The separate
verification file holds the injected configuration and virtual repair outcomes.
No archived IBM measurements are inputs to this pneumatic model.
"""
import argparse
from dataclasses import asdict, dataclass, replace
import json
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from process.line_physics import LIMITS


# Fixture settings in gauge bar, NL/min and newtons. Conductances express
# a local linearization of the pressure/flow relations around this proof load.
SUPPLY_BAR = 6.3
NORMAL_SUPPLY_CONDUCTANCE = 85.0
NORMAL_BRANCH_CONDUCTANCE = 300.0
CYLINDER_FEED_CONDUCTANCE = 45.0
PROOF_BLEED_CONDUCTANCE = 0.8
BLOW_FEED_CONDUCTANCE = 300.0
BLOW_NOZZLE_COEFFICIENT = 16.0
BLOW_EQUIVALENT = 1 / (1 / BLOW_FEED_CONDUCTANCE + 1 / BLOW_NOZZLE_COEFFICIENT)
FORCE_PER_BAR = 100_000 * math.pi * (0.02 / 2) ** 2 * 0.8
TARGET_GRIP_N = 96.0
PROBES = {
    "receiver": "Header pressure at the common receiver under simultaneous proof load, bar(g).",
    "other_station": "Total flow into the blow station, its main nozzle flow, and the auxiliary bank flow, NL/min.",
    "aux_control": "Effective auxiliary command for this cycle and independent valve-position feedback.",
    "gripper_station": "Pressure at the gripper manifold under load, bar(g).",
}


@dataclass(frozen=True)
class Fixture:
    supply_conductance: float = NORMAL_SUPPLY_CONDUCTANCE
    branch_conductance: float = NORMAL_BRANCH_CONDUCTANCE
    aux_coefficient: float = 0.0
    aux_command: bool = False
    aux_stuck_open: bool = False


def solve(fixture):
    # Source -> common receiver -> main blow, optional auxiliary bank, gripper.
    # Gripper feed and continuous proof bleed are in series. The vented blow
    # jets use a choked-flow approximation q=k*(gauge pressure+1 bar).
    grip_equivalent = 1 / (1 / fixture.branch_conductance + 1 / CYLINDER_FEED_CONDUCTANCE
                           + 1 / PROOF_BLEED_CONDUCTANCE)
    opens = fixture.aux_command or fixture.aux_stuck_open
    aux = fixture.aux_coefficient if opens else 0.0
    header = ((fixture.supply_conductance * SUPPLY_BAR - BLOW_EQUIVALENT - aux)
              / (fixture.supply_conductance + BLOW_EQUIVALENT + aux + grip_equivalent))
    blow = BLOW_EQUIVALENT * (header + 1.0)
    auxiliary = aux * (header + 1.0)
    cylinder_flow = grip_equivalent * header
    cylinder = cylinder_flow / PROOF_BLEED_CONDUCTANCE
    source_flow = fixture.supply_conductance * (SUPPLY_BAR - header)
    if abs(source_flow - blow - auxiliary - cylinder_flow) > 1e-8:
        raise RuntimeError("Receiver mass balance failed")
    return {"header_bar_g": header, "source_flow_nl_min": source_flow, "main_nozzle_nl_min": blow,
            "aux_nl_min": auxiliary, "station_flow_nl_min": blow + auxiliary,
            "grip_manifold_bar_g": header - cylinder_flow / fixture.branch_conductance,
            "grip_force_n": cylinder * FORCE_PER_BAR, "aux_command_open": fixture.aux_command,
            "aux_position_open": opens}


def matched_fixtures():
    cylinder = TARGET_GRIP_N / FORCE_PER_BAR
    grip_flow = cylinder * PROOF_BLEED_CONDUCTANCE
    header = cylinder + grip_flow * (1 / CYLINDER_FEED_CONDUCTANCE + 1 / NORMAL_BRANCH_CONDUCTANCE)
    blow = BLOW_EQUIVALENT * (header + 1)
    weak_supply = (grip_flow + blow) / (SUPPLY_BAR - header)
    local_header = (NORMAL_SUPPLY_CONDUCTANCE * SUPPLY_BAR - grip_flow - BLOW_EQUIVALENT) / (
        NORMAL_SUPPLY_CONDUCTANCE + BLOW_EQUIVALENT)
    restricted_branch = grip_flow / (local_header - cylinder - grip_flow / CYLINDER_FEED_CONDUCTANCE)
    auxiliary = (NORMAL_SUPPLY_CONDUCTANCE * (SUPPLY_BAR - header) - grip_flow - blow) / (header + 1)
    base = Fixture(aux_coefficient=auxiliary)
    return {
        "E72": (replace(base, aux_command=True), "commanded_load_overlap", "stagger_aux_command"),
        "E35": (replace(base, supply_conductance=weak_supply), "restricted_common_supply", "restore_common_delivery"),
        "E91": (replace(base, branch_conductance=restricted_branch), "restricted_gripper_branch", "restore_gripper_feed"),
        "E48": (replace(base, aux_stuck_open=True), "uncommanded_aux_flow", "repair_aux_valve"),
    }


def intervene(fixture, action):
    change = {"restore_common_delivery": {"supply_conductance": NORMAL_SUPPLY_CONDUCTANCE},
              "restore_gripper_feed": {"branch_conductance": NORMAL_BRANCH_CONDUCTANCE},
              "repair_aux_valve": {"aux_stuck_open": False},
              "stagger_aux_command": {"aux_command": False}}
    return replace(fixture, **change[action])


def observable(case_id, state):
    def receipt(probe, readings):
        return {"receipt_id": f"{case_id}/{probe}", "source": "virtual_fixture", **readings}
    return {"presenting_alarm": receipt("alarm", {"symptom": "low grip proof force",
            "grip_force_n": round(state["grip_force_n"], 1), "threshold_n": LIMITS["min_grip_force_n"]}),
            "tool_returns": {
                "receiver": receipt("receiver", {"header_bar_g": round(state["header_bar_g"], 2)}),
                "other_station": receipt("other_station", {k: round(state[k], 1) for k in
                    ("station_flow_nl_min", "main_nozzle_nl_min", "aux_nl_min")}),
                "aux_control": receipt("aux_control", {k: state[k] for k in
                    ("aux_command_open", "aux_position_open")}),
                "gripper_station": receipt("gripper_station", {"manifold_bar_g": round(state["grip_manifold_bar_g"], 2)}),
            }}


def observation_partitions(episodes, probes):
    groups = {}
    for case_id, episode in episodes.items():
        receipts = [episode["presenting_alarm"], *(episode["tool_returns"][p] for p in probes)]
        # A receipt ID points to the observation; it is not a physical feature.
        signature = tuple(tuple(sorted((k, v) for k, v in r.items() if k != "receipt_id"))
                          for r in receipts)
        groups.setdefault(signature, []).append(case_id)
    return {"available_probes": list(probes), "indistinguishable_groups": list(groups.values()),
            "maximum_correct_out_of_four_with_equal_priors": len(groups)}


def build():
    fixtures = matched_fixtures()
    actions = [a for _, _, a in fixtures.values()]
    public = {"scope": "Synthetic steady-state paired diagnosis; no real equipment or live IBM data.",
              "topology": "Supply path -> common receiver -> blow station with optional auxiliary bank, and gripper station.",
              "availability": "Give each policy only presenting_alarm; return individual tool_returns after its probe choice.",
              "probes": PROBES, "episodes": {}}
    evaluation = {"model": "Linear conductances, choked blow nozzle, isothermal steady-flow balance and proof bleed.",
                  "units": "conductance in NL/min per bar; pressure in bar(g); actuator force in N.",
                  "scope": "Restoration here means the virtual gripper proof force clears its limit, not a plant restart.",
                  "model_parameters": {"source_bar_g": SUPPLY_BAR, "normal_source_conductance": NORMAL_SUPPLY_CONDUCTANCE,
                      "normal_branch_conductance": NORMAL_BRANCH_CONDUCTANCE, "grip_force_n_per_bar": FORCE_PER_BAR,
                      "cylinder_feed_conductance": CYLINDER_FEED_CONDUCTANCE,
                      "proof_bleed_conductance": PROOF_BLEED_CONDUCTANCE,
                      "blow_feed_conductance": BLOW_FEED_CONDUCTANCE, "blow_nozzle_coefficient": BLOW_NOZZLE_COEFFICIENT},
                  "virtual_interventions": actions, "episodes": {}}
    for case_id, (fixture, cause, correct) in fixtures.items():
        state = solve(fixture)
        if not math.isclose(state["grip_force_n"], TARGET_GRIP_N, abs_tol=1e-7):
            raise ValueError("Paired alarms must have the same proof force")
        public["episodes"][case_id] = observable(case_id, state)
        repaired = {}
        for action in actions:
            next_state = solve(intervene(fixture, action))
            passed = next_state["grip_force_n"] >= LIMITS["min_grip_force_n"]
            if passed != (action == correct):
                raise ValueError(f"Intervention does not identify the intended mechanism: {case_id} {action}")
            repaired[action] = {"force_n": round(next_state["grip_force_n"], 2), "grip_proof_pass": passed}
        evaluation["episodes"][case_id] = {"target_cause": cause, "target_intervention": correct,
                 "fixture": asdict(fixture), "unrounded_state": state, "intervention_results": repaired}
    # The trajectories of the two high-demand cases are identical at equilibrium.
    # A valve command/feedback record is required to distinguish their mechanisms.
    observed = public["episodes"]
    for name in ("receiver", "other_station", "gripper_station"):
        x = {k: v for k, v in observed["E72"]["tool_returns"][name].items() if k != "receipt_id"}
        y = {k: v for k, v in observed["E48"]["tool_returns"][name].items() if k != "receipt_id"}
        if x != y:
            raise ValueError(f"High-demand cases should be observationally identical on {name}")
    views = {"alarm_only": [], "pneumatic_observations": ["receiver", "other_station", "gripper_station"],
             "pneumatics_and_command_feedback": list(PROBES)}
    evaluation["identifiability"] = {label: observation_partitions(observed, probes)
                                     for label, probes in views.items()}
    if [v["maximum_correct_out_of_four_with_equal_priors"] for v in evaluation["identifiability"].values()] != [1, 3, 4]:
        raise ValueError("Diagnostic observable groups changed")
    return public, evaluation


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT/"evidence"/"paired-grip-alarm")
    parser.add_argument("--check", action="store_true", help="Compare on-disk records with recomputed data.")
    args = parser.parse_args()
    public, private = build()
    for filename, value in (("observations.json", public), ("verification.json", private)):
        path = args.out/filename
        if args.check:
            if json.loads(path.read_text(encoding="utf-8")) != value:
                raise SystemExit(f"Evidence mismatch: {path}")
        else:
            args.out.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)+"\n", encoding="utf-8")
    print("Verified four matched 96.0 N alarms and sixteen crossed virtual intervention outcomes.")


if __name__ == "__main__":
    main()
