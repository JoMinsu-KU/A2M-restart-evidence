"""Hardware configuration and acquisition units for the change-of-instrument study."""
LAYOUTS = ("position", "branch", "aggregate_trial", "aggregate_locked")
CONFIRMATORY_LAYOUTS = (*LAYOUTS, "branch_trial")
RETIME_LAYOUTS = ("aggregate_trial", "branch_trial")
CAUSES = ("normal", "stuck", "overlap")
PROFILES = ((.955, 1.035), (1.035, 1.015))


def channels(layout):
    """Entries describe the mounted instrument, the physical tap and its native measurand."""
    if layout not in CONFIRMATORY_LAYOUTS:
        raise ValueError("Unknown instrument layout")
    instruments = [
        ("GF24","GF-24","/World/ProofRig/LoadCell","loadcell_n","N",1.0),
        ("VA17Position","VA-17","/World/ProofRig/SpareSpool","spare_spool","1",.01),
        ("VA17Demand","VA-17","/World/Ports/SpareCoil","spare_command","1",1.),
        ("PLCB","PLC-B","/World/Ports/BController","command_echo","1",1.),
    ]
    if layout in ("position", "branch"):
        instruments.append(("VA41Demand","VA-41","/World/Ports/AuxCoil","aux_command","1",1.))
    if layout=="position":
        instruments.append(("VA41Position","VA-41","/World/ProofRig/ActiveSpool","aux_spool","1",.01))
    elif layout in ("branch", "branch_trial"):
        instruments.append(("QA27","QA-27","/World/Ports/AuxOutlet","aux_nl_min","NL/min",1.))
    else:
        instruments.append(("QA27","QA-27","/World/Ports/HeaderSupply","common_nl_min","NL/min",1.))
    return instruments


def displayed(raw, quantum):
    return round(round(float(raw)/quantum)*quantum,6)


def proof_rows(samples):
    result = [r for r in samples if 5. <= r["t_s"] <= 6.]
    if len(result)!=21:
        raise ValueError("Incomplete 5–6 s physical proof window")
    return result
