"""Explain and actively query the hydraulic pilot's additive single-fault reference model.

Components can be healthy or take any severity actually represented for that
component in calibration. Each component set is represented by its best-fitting
combination of observed severities. No transition timestamps, profile IDs, or
held-out labels enter this calculation.
"""
from itertools import combinations, product

import numpy as np

from tools.hydraulic_pilot import PANELS, PARTS, vector


def rank_candidates(healthy, references, panels, measurements):
    """Rank component sets using only acquired measurements and labelled calibration."""
    panels = tuple(panels)
    if not panels or len(set(panels)) != len(panels) or not set(panels).issubset(PANELS):
        raise ValueError("Supply at least one distinct, known hydraulic panel")
    names = tuple(PANELS)
    indices = {}
    feature_names = []
    for panel in names:
        start = len(feature_names)
        feature_names.extend(PANELS[panel])
        indices[panel] = np.arange(start, len(feature_names))
    normal = vector(healthy, names)
    observed = vector(measurements, panels)
    if not np.all(np.isfinite(observed)) or not np.all(np.isfinite(normal)):
        raise ValueError("Calibration and acquired measurements must be finite")

    variants = {part: [np.zeros_like(normal)] for part in PARTS}
    differences = []
    for ref in sorted(references, key=lambda row: row["id"]):
        components = ref["components"]
        if len(components) != 1 or components[0] not in variants:
            raise ValueError("Single-component calibration references required")
        shift = vector(ref["measurements"], names) - normal
        if not np.all(np.isfinite(shift)):
            raise ValueError("Non-finite calibration measurement")
        variants[components[0]].append(shift)
        differences.append(shift)
    if any(len(levels) < 2 for levels in variants.values()):
        raise ValueError("Every component requires at least one independent reference")

    # Identical channel scaling and equal panel weighting to conventional().
    scales = np.maximum(np.max(np.abs(differences), axis=0), 1e-6)
    acquired = np.concatenate([indices[panel] for panel in panels])
    weights = np.concatenate([np.full(len(indices[panel]), 1 / len(indices[panel])) for panel in panels])
    observed_features = [feature_names[i] for i in acquired]
    best_by_set = {}
    for levels in product(*(range(len(variants[part])) for part in PARTS)):
        components = tuple(part for part, level in zip(PARTS, levels) if level)
        expected = normal + sum((variants[part][level] for part, level in zip(PARTS, levels)),
                                np.zeros_like(normal))
        squared = ((observed - expected[acquired]) / scales[acquired]) ** 2
        residual = float(np.average(squared, weights=weights))
        if components not in best_by_set or residual < best_by_set[components][0]:
            best_by_set[components] = (residual, expected, squared)
    ordered = sorted(best_by_set, key=lambda c: (best_by_set[c][0], len(c), c))
    finalists = ordered[:3]
    best_errors = best_by_set[finalists[0]][2]
    ranked = []
    for components in finalists:
        residual, _, errors = best_by_set[components]
        error_delta = dict(zip(observed_features, errors - best_errors))
        panel_delta = {panel: float(np.mean([error_delta[c] for c in PANELS[panel]])) for panel in panels}
        strongest = max(observed_features, key=lambda k: abs(error_delta[k]))
        ranked.append({"components": list(components), "residual": residual,
                       "panel_excess_vs_best": panel_delta,
                       "largest_sensor_difference": {"sensor": strongest,
                           "squared_error_delta": float(error_delta[strongest])} if components != finalists[0] else None})

    # A prospective contrast uses only the calibrated candidate signatures. No
    # observation from an unread panel is available when choosing this action.
    separation = {}
    for panel in names:
        if panel in panels:
            continue
        idx = indices[panel]
        distances = []
        for a, b in combinations(finalists, 2):
            delta = (best_by_set[a][1][idx] - best_by_set[b][1][idx]) / scales[idx]
            distances.append(float(np.mean(delta**2)))
        separation[panel] = float(np.mean(distances))
    return {"ranked": ranked, "runner_up_residual": ranked[1]["residual"],
            "margin": ranked[1]["residual"] - ranked[0]["residual"],
            "next_panel": max(separation, key=separation.get) if separation else None,
            "unread_panel_separation": separation}


def numerical_policy(healthy, references, measurements, adaptive=True):
    """Acquire three panels; the fixed and adaptive policies both start with pressure."""
    panels = ["pressure"]
    fixed = ("pressure", "flow", "temperature")
    while True:
        assessment = rank_candidates(healthy, references, panels, measurements)
        if len(panels) == len(fixed):
            return {"predicted": assessment["ranked"][0]["components"], "panels": panels}
        panels.append(assessment["next_panel"] if adaptive else fixed[len(panels)])
