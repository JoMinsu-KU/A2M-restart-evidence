"""Enumerated, noiseless development reference. Units are integer instrument bins.

Candidate responses are specified by truth tables. The separate discrete plant
implements its measurement operators procedurally in plant.py. This is a formal
instrument fixture, not a substitute for Isaac captures or a manufacturing rig.
"""
import hashlib
import itertools
import json
from policies import Candidate, PublicModel


TERMINALS = ("resume", "reject", "handoff")
METHODS = ("B0", "B1", "B2", "B3", "B4", "B5", "C0", "C1")
QUERIES = ("read", "inspect", "challenge", "local")
FAMILIES = ("F1", "F2", "F3")


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode()).hexdigest()


def opaque(*parts, n=16):
    material = "|".join(map(str, (20261125, *parts)))
    return hashlib.sha256(material.encode()).hexdigest()[:n]


def calibrated(family, adjustment):
    # F1 and F2 in units of 0.1 litre/minute. F3 position bins in 0.1 mm.
    if family == "F1":
        return 4 + adjustment, 20 + adjustment, 12 + adjustment
    if family == "F2":
        return 4 + adjustment, 16 + adjustment, 10 + adjustment
    return 31 + adjustment, 2 + adjustment, 13 + adjustment


def catalog(family, base, commissioning, permitted, nuisance_change=False):
    shift = int(base[-4:], 16) % 3 - 1
    low, high, limit = calibrated(family, shift)
    measures = (low, high)
    expected = {
        "F1": {0: measures, 1: (high, high)},
        "F2": {0: measures, 1: (20 + 2 * shift, 20 + 2 * shift)},
        "F3": {0: measures, 1: (0, 0)},
    }
    # The nuisance state changes the response sign and dimensionless connector
    # inspection reading. Direct local measurement resolves either nuisance.
    candidates = []
    mounts = (0,) if commissioning else (0, 1)
    for state, mount, orientation in itertools.product(range(2), mounts, range(2)):
        value = measures[state]
        qualifies = value < limit if family == "F3" else value > limit
        pulse = ((-1, 1), (1, -1))[state][orientation]
        candidate = Candidate(f"route{mount}_value{value}_axis{orientation}",
                              "resume" if qualifies else "reject", 1,
                              (expected[family][mount][state], orientation, pulse, value))
        candidates.append(candidate)
    # Independent local instrumentation can be available at different costs.
    # The costs are configuration facts and depend on the base only.
    local_cost = 2 + int(base[:2], 16) % 3
    model = PublicModel(QUERIES, (1, 1, 1, local_cost), tuple(candidates))
    order = ("local", "inspect", "challenge") if local_cost <= 2 else ("inspect", "challenge", "local")
    public = {"family": family, "measurement_unit": "0.1 mm" if family == "F3" else "0.1 L/min",
              "known_commissioning": commissioning, "pending_action": "resume",
              "unrelated_service": nuisance_change, "queries": QUERIES, "costs": model.costs,
              "permitted": order if permitted else (), "maintained_order": order,
              "candidates": [dict(key=c.key, expected_action=c.decisive_action,
                                  predicted=dict(zip(QUERIES, c.predictions)), prior_weight=c.weight)
                             for c in candidates]}
    return model, public


def compile_witness(model, history):
    # Public candidate IDs encode hypothetical physical measurements, not the
    # privately selected row or its eligibility. No terminal decision labels.
    worlds = model.support(history)
    return {"compatible_hypotheses": [model.candidates[i].key for i in worlds],
            "observed_record_ids": [digest([q, v])[:16] for q, v in history],
            "model_coverage": "covered" if worlds else "out_of_model"}
