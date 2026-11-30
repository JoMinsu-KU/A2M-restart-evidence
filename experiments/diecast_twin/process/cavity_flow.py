"""Offline, conservative front tracking on the sampled HPDC tool.

Boundary inputs are the time-resolved displaced runner/cavity volumes and
metal pressure from the PhysX/shot-model trace. Connected CAD samples are
coarsened into finite storage volumes. A least-resistance inlet tree supplies
the moving front in each region. Parallel fronts share pressure through the
two measured gates. The model resolves neither Navier–Stokes nor air,
turbulence, local freezing or shrinkage. See output JSON for assumptions.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path

import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra
from scipy.spatial import cKDTree


ROOT = Path(__file__).resolve().parents[1]


class Region:
    def __init__(self, points, weights, seeds, side, section, pitch, rho, gate):
        local = points.copy()
        if side == 1:
            local[:, 1] *= -1  # identical discretization axes for mirror twins
        cells, cv = np.unique(np.floor(local / pitch + 1e-6).astype(int), axis=0, return_inverse=True)
        n = len(cells)
        self.cv = cv
        self.volume = np.bincount(cv, weights, n)
        self.xyz = np.array([np.bincount(cv, weights * p, n) / self.volume for p in points.T]).T
        self.cap = self.volume.copy()
        self.active = np.zeros(n, bool)
        self.started = np.unique(cv[seeds])
        if not len(self.started):
            raise ValueError(f"No geometric gate/entry connection for component {side}")
        self.active[self.started] = True
        self.gate = gate
        self.rho = rho
        self.side = side
        # Local aperture from occupied sample-column volume. Distinct X bins
        # remain distinct where a line intersects both walls of a hollow part.
        yz_pitch = .003 if side == 0 else .0028
        key = np.column_stack((cv, np.round(points[:, 1:] / yz_pitch).astype(int)))
        projected_cells = np.bincount(np.unique(key, axis=0)[:, 0], minlength=n)
        height = self.volume / (projected_cells * yz_pitch ** 2)
        if side == 0:
            ij = np.rint((points[:, 1:] * 1000 - section["low"]) / float(section["step"])).astype(int)
            mm_gap = section["fixed"][ij[:, 1], ij[:, 0]] - section["moving"][ij[:, 1], ij[:, 0]]
            physical = np.isfinite(mm_gap) & (mm_gap > 0)
            weight = np.bincount(cv[physical], weights[physical], n)
            fitted = np.bincount(cv[physical], weights[physical] * mm_gap[physical] * .001, n)
            local_gap = np.divide(fitted, weight, out=height.copy(), where=weight > 0)
            height = np.minimum(height, local_gap)
        h = np.clip(height, .0003, pitch)
        section_area = pitch * h
        dh = 2 * pitch * h / (pitch + h)
        # Links can only arise from original neighbouring occupied samples.
        pairs = cKDTree(points).query_pairs(.0065, output_type="ndarray")
        edges = np.unique(np.sort(cv[pairs], axis=1), axis=0)
        i, j = edges[edges[:, 0] != edges[:, 1]].T
        distance = np.linalg.norm(self.xyz[i] - self.xyz[j], axis=1)
        area = np.minimum(section_area[i], section_area[j])
        # Darcy-Weisbach length loss, plus a local mesh-turn loss. These
        # coefficients are modelling assumptions rather than measured losses.
        k = .028 * distance / np.minimum(dh[i], dh[j]) + .05
        resistance = .5 * rho * k / area**2
        gr = csr_matrix((np.r_[resistance, resistance], (np.r_[i, j], np.r_[j, i])), shape=(n, n))
        path, parent, _ = dijkstra(gr, indices=self.started, directed=False, min_only=True, return_predecessors=True)
        if not np.isfinite(path).all():
            raise ValueError(f"Disconnected control volumes in component {side}")
        entry_r = .5 * rho * (.028 * pitch / dh + .05) / section_area**2
        self.conductance = 1 / np.sqrt(path + entry_r)
        self.children = [[] for _ in self.volume]
        for idx in np.flatnonzero(parent >= 0):
            self.children[parent[idx]].append(idx)
        self.parent = parent
        self.head_z = self.xyz[:, 2] - float(np.average(self.xyz[self.started, 2], weights=self.volume[self.started]))
        self.active_indices = np.empty(0, int)
        self.total = float(self.volume.sum())
        self.filled = 0.
        self.gate_r = .5 * rho * 1.8 / gate**2 if gate is not None and gate > 0 else 0.
        self.closed_gate = gate is not None and gate <= 0
        # Sub-cell coordinates only place markers for display. The computed
        # saturation/history belongs to each control volume.
        flow_axis = np.zeros((n, 3))
        regular = parent >= 0
        flow_axis[regular] = self.xyz[regular] - self.xyz[parent[regular]]
        flow_axis[~regular] = [0, 0, 1] if side == 0 else [0, (-1 if side == 1 else 1), 0]
        marker = np.sum((points - self.xyz[cv]) * flow_axis[cv], axis=1)
        ix = np.lexsort((marker, cv))
        running = np.cumsum(weights[ix])
        group_start = np.r_[True, cv[ix][1:] != cv[ix][:-1]]
        preceding = np.zeros(n)
        preceding[cv[ix][group_start]] = running[group_start] - weights[ix][group_start]
        self.marker_level = np.zeros(len(cv))
        self.marker_level[ix] = (running - preceding[cv[ix]] - .5 * weights[ix]) / self.volume[cv[ix]]

    def front(self, g):
        self.active_indices = np.flatnonzero(self.active)
        idx = self.active_indices
        self.head = self.rho * g * self.head_z[idx]
        self.c = self.conductance[idx]
        self.csum = float(np.sum(self.c))
        self.mean_head = float(np.dot(self.c, self.head) / self.csum) if self.csum else 0.
        # Equivalent quadratic gate and front path losses in series.
        self.net_c = 1 / math.sqrt(self.gate_r + self.csum**-2) if self.csum and not self.closed_gate else 0.

    def rate(self, p):
        return self.net_c * math.sqrt(max(0., p - self.mean_head))

    def admit(self, volume, supply_p, g):
        idx = self.active_indices
        if not len(idx) or volume <= 0:
            return 0.
        branch_rate = self.rate(supply_p)
        p_local = supply_p - self.gate_r * branch_rate**2
        ability = self.c * np.sqrt(np.maximum(0., p_local - self.head))
        total = ability.sum()
        if total <= 0:
            return 0.
        add = np.minimum(self.cap[idx], volume * ability / total)
        self.cap[idx] -= add
        self.filled += float(add.sum())
        finished = idx[self.cap[idx] <= 1e-18]
        self.active[finished] = False
        for parent in finished:
            self.active[self.children[parent]] = True
        return float(add.sum())


def dispatch(regions, request, p_limit, dt, g):
    if request <= 1e-18 or dt <= 0:
        return 0., 0.
    for region in regions:
        region.front(g)
    lo, hi = 0., max(p_limit, 0.)
    want = request / dt
    total = sum(r.rate(hi) for r in regions)
    if total <= 0:
        return 0., hi
    if total > want:
        for _ in range(25):
            mid = (lo + hi) * .5
            if sum(r.rate(mid) for r in regions) > want:
                hi = mid
            else:
                lo = mid
    rates = np.array([r.rate(hi) for r in regions])
    if rates.sum() == 0:
        return 0., hi
    limited = min(request, float(rates.sum()) * dt)
    return sum(r.admit(limited * rate / rates.sum(), hi, g) for r, rate in zip(regions, rates)), hi


class Geometry:
    def __init__(self, directory, pitch, right_gate_scale):
        path = Path(directory)
        shot = json.loads((path / "shot.json").read_text(encoding="utf-8"))
        self.shot = shot
        with np.load(path / "fill_samples.npz") as f:
            self.xyz = f["points"].astype(float)
            self.comp = f["component"].copy()
            self.weights = f["volume_m3"].astype(float)
        self.rho = shot["assumed_aluminium_density_kg_m3"]
        p = self.xyz
        self.biscuit = (self.comp == 0) & (np.hypot(p[:, 1], p[:, 2] + .1275) <= .0375)
        self.indices = [np.flatnonzero((self.comp == 0) & ~self.biscuit),
                        np.flatnonzero(self.comp == 1), np.flatnonzero(self.comp == 2)]
        self.biscuit_vol = shot["biscuit_region_volume_m3"]
        self.weights[self.biscuit] *= self.biscuit_vol / self.weights[self.biscuit].sum()
        cap = [shot["runner_volume_m3"] - self.biscuit_vol, shot["per_part_volume_m3"], shot["per_part_volume_m3"]]
        for ids, volume in zip(self.indices, cap):
            self.weights[ids] *= volume / self.weights[ids].sum()
        self.regions = []
        self.sample_cv = np.zeros(len(p), dtype=int)
        self.level = np.full(len(p), .5)
        self.volumes = [self.biscuit_vol]
        biscuit_tree = cKDTree(p[self.biscuit])
        runner_tree = cKDTree(p[self.indices[0]])
        with np.load(path / "parting-section.npz") as section:
            for side, ids in enumerate(self.indices):
                pts = p[ids]
                if side == 0:
                    seeds = biscuit_tree.query(pts)[0] <= .0065
                    gate = None
                else:
                    seam = (np.abs(pts[:, 0]) < .0035) & (np.abs(pts[:, 1]) < .108) & (pts[:, 2] > -.046) & (pts[:, 2] < .048)
                    seeds = seam & (runner_tree.query(pts)[0] <= .0065)
                    gate = shot["gate_area_by_side_m2"]["-1" if side == 1 else "1"]
                    if side == 2:
                        gate *= right_gate_scale
                reg = Region(pts, self.weights[ids], seeds, side, section, pitch, self.rho, gate)
                self.sample_cv[ids] = len(self.volumes) + reg.cv
                self.level[ids] = reg.marker_level
                self.volumes.extend(reg.volume)
                self.regions.append(reg)
        self.volumes = np.array(self.volumes)


def solve(trace, geometry_dir, *, g=9.80665, right_gate_scale=1., pressure_scale=1., pitch=.01, substep=.0002, tail_s=.15):
    if min(g, right_gate_scale, pressure_scale) < 0 or pitch <= 0 or substep <= 0:
        raise ValueError("Nonnegative gravity/scale and positive pitch/substep required")
    geo = Geometry(geometry_dir, pitch, right_gate_scale)
    rows = trace["rows"]
    times = np.array([r["t"] for r in rows], dtype=float)
    if np.any(np.diff(times) <= 0):
        raise ValueError("Trace time must increase")
    runner, left, right = geo.regions
    recorded = np.column_stack([np.maximum.accumulate([r["thermal"][field] for r in rows]) * vol for field, vol in
        [("runner_fill_fraction", runner.total), ("fill_fraction", left.total + right.total)]])
    if not np.isfinite(recorded).all() or np.any(recorded < 0):
        raise ValueError("Invalid trace volume")
    parameters = json.loads((ROOT / "process/parameters.json").read_text(encoding="utf-8"))["geometry"]
    bore = math.pi * parameters["designed_shot_bore_m"] ** 2 / 4
    plunger = np.array([r["mechanical"]["plunger_m"] for r in rows])
    if not np.isfinite(plunger).all():
        raise ValueError("Missing measured plunger displacement")
    swept = np.maximum.accumulate(np.maximum(0., plunger-parameters["front_travel_to_runner_m"]) * bore)
    swept = np.minimum(swept, sum(r.total for r in geo.regions))
    # Never accept an imagined stroke, or a stroke the upstream clamp/temperature
    # model rejected. For the validated run the two independent measures agree.
    permitted = np.minimum(swept, recorded.sum(axis=1))
    available = np.column_stack((np.minimum(permitted, runner.total), np.maximum(0., permitted-runner.total)))
    active = np.flatnonzero(np.any(np.diff(available, axis=0) > 1e-15, axis=1))
    if len(active) == 0:
        raise ValueError("No displaced liquid volume in supplied trace")
    start = int(active[0])
    end = int(min(len(rows) - 1, np.searchsorted(times, times[active[-1]+1] + tail_s)))
    history_t = [times[start] - .000001, times[start]]
    sat = np.zeros(len(geo.volumes))
    history_s = [sat.copy()]
    sat[0] = 1.  # pre-existing sleeve inventory at the time inflow begins
    history_s.append(sat.copy())
    sample_target = [0., 0.]
    mass_error = pressure_high = 0.
    pressure_curve = [0., 0.]
    branch_curve = [[0., 0.], [0., 0.]]
    max_pending = 0.
    for i in range(start, end):
        interval = times[i + 1] - times[i]
        steps = max(1, math.ceil(interval / substep))
        dt = interval / steps
        pressure = max(0., rows[i+1]["thermal"]["cavity_pressure_pa"] * pressure_scale)
        if pressure == 0 and not np.any(available[i+1] - available[i]):
            continue
        for j in range(1, steps + 1):
            sample_target = available[i] + (available[i+1] - available[i]) * (j / steps)
            _, pr = dispatch([runner], max(0., sample_target[0]-runner.filled), pressure, dt, g)
            pc = 0.
            if runner.total - runner.filled < 1e-13:
                _, pc = dispatch([left, right], max(0., sample_target[1]-left.filled-right.filled), pressure, dt, g)
            history_t.append(times[i] + j * dt)
            for_s = np.concatenate(([1.], *(1. - r.cap / r.volume for r in geo.regions)))
            history_s.append(for_s)
            branch_curve.append([left.filled, right.filled])
            pressure_curve.append(max(pr, pc))
            pressure_high = max(pressure_high, pr, pc)
            pending = max(0., float(sample_target.sum()) - sum(r.filled for r in geo.regions))
            max_pending = max(max_pending, pending)
            balance = abs(float(sample_target.sum()) + geo.biscuit_vol - float(for_s @ geo.volumes) - pending)
            mass_error = max(mass_error, balance)
            if sum(r.total-r.filled for r in geo.regions) < 1e-14 and sample_target.sum() > 0:
                break
        if sum(r.total-r.filled for r in geo.regions) < 1e-14 and np.any(sample_target):
            break
    hist = np.array(history_s)
    time = np.array(history_t)
    branches = np.array(branch_curve)
    finish = np.clip([r.filled / r.total for r in geo.regions], 0., 1.)
    per_sample = []
    for fraction in (0., .5, 1.):
        marks = np.full(len(geo.xyz), np.inf)
        for cid in range(len(geo.volumes)):
            ids = np.flatnonzero(geo.sample_cv == cid)
            if not len(ids):
                continue
            # Each marker has a subcell volume with a start/mid/end threshold.
            level = np.clip(geo.level[ids] + (fraction - .5) * geo.weights[ids] / geo.volumes[cid], 1e-12, 1)
            column = np.maximum.accumulate(hist[:, cid])
            ix = np.searchsorted(column, level - 1e-13, side="left")
            valid = ix < len(time)
            h = np.maximum(1, ix[valid])
            a, b = column[h-1], column[h]
            lam = np.divide(level[valid] - a, b-a, out=np.zeros(len(h)), where=b>a)
            marks[ids[valid]] = time[h-1] + np.clip(lam, 0, 1) * (time[h]-time[h-1])
        per_sample.append(marks)
    wet_t = per_sample[1]
    total = float(np.sum(geo.weights))
    report = {"method": "CAD-connected finite-volume storage with a moving hydraulic front",
        "inputs": {"trace_dt_s": trace.get("dt"), "cv_pitch_m": pitch, "substep_max_s": substep,
            "density_kg_m3": geo.rho, "gravity_m_s2": g, "right_gate_scale": right_gate_scale,
            "supply_pressure_scale": pressure_scale, "gate_areas_m2": [left.gate, right.gate],
            "source_nominal_gate_areas_m2": geo.shot["gate_area_by_side_m2"]},
        "sample_count": len(geo.xyz), "control_volume_count": len(geo.volumes),
        "connected_gate_seeds": [len(r.started) for r in geo.regions],
        "max_volume_balance_error_m3": mass_error, "max_mass_balance_error_kg": mass_error * geo.rho,
        "max_replay_quantization_error_m3": float(np.max(np.abs((hist.astype("f4").astype(float) - hist) @ geo.volumes))),
        "max_upstream_unadmitted_m3": max_pending, "final_upstream_unadmitted_m3": max(0., float(np.sum(sample_target)) - sum(r.filled for r in geo.regions)),
        "largest_plunger_vs_shot_displacement_difference_m3": float(np.max(np.abs(swept - recorded.sum(axis=1)))),
        "peak_required_or_available_pressure_pa": pressure_high, "shot_volume_m3": total,
        "final_fill_fractions_runner_left_right": finish.tolist(), "all_markers_wet": bool(np.isfinite(wet_t).all()),
        "first_cavity_wet_s": [float(wet_t[ids][np.isfinite(wet_t[ids])].min()) if np.isfinite(wet_t[ids]).any() else None for ids in geo.indices[1:]],
        "methods_source": "https://doi.org/10.1016/S0924-0136(99)00409-4",
        "assumptions": ["Single incompressible phase at fixed density; supplied metal follows the measured plunger trace.",
            "Volume not admitted under the supplied head is accounted upstream. Actual piston motion is not re-solved in these counterfactuals.",
            "Precharged biscuit is included once at flow start. Begin cavity admission only after the runner has filled.",
            "Thin path apertures derive from occupied CAD sample columns. Runner apertures are additionally bounded by the measured parting-plane gap.",
            "Parallel fronts in each least-resistance tree use a conductance-weighted mean elevation for common gate demand; local front flux uses individual hydrostatic head. Shared upstream paths beyond the gate are approximated.",
            "Darcy factor 0.028, local element loss 0.05 and gate loss 1.8 are declared assumptions. Fixed vent reference pressure.",
            "No resolved free-surface turbulence, entrained air, local freezing, or experimental validation of arrival times. Within-cell marker order visualizes subcell saturation."]}
    arrays = {"points": geo.xyz.astype("f4"), "component": geo.comp, "volume_m3": geo.weights,
              "sample_cv": geo.sample_cv, "cv_volume_m3": geo.volumes, "time_s": time, "cv_saturation": hist.astype("f4"),
              "start_time_s": per_sample[0], "wet_time_s": wet_t, "finish_time_s": per_sample[2],
              "branch_volume_m3": branches, "driving_pressure_pa": np.array(pressure_curve)}
    return arrays, report


def saturation_at(data, t):
    """Per-sample control-volume saturation interpolated at virtual time t."""
    time = data["time_s"]
    k = int(np.searchsorted(time, t))
    if k == 0:
        sat = data["cv_saturation"][0]
    elif k >= len(time):
        sat = data["cv_saturation"][-1]
    else:
        a = (t - time[k-1]) / (time[k]-time[k-1])
        sat = (1-a) * data["cv_saturation"][k-1] + a * data["cv_saturation"][k]
    return sat[data["sample_cv"]]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trace", type=Path, required=True)
    parser.add_argument("--geometry", type=Path, default=ROOT / "assets/casting")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    trace_bytes = args.trace.read_bytes()
    trace = json.loads(trace_bytes)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    arrays, report = solve(trace, args.geometry)
    report["input_sha256"] = {f: hashlib.sha256((args.geometry / f).read_bytes()).hexdigest()
                               for f in ("shot.json", "fill_samples.npz", "parting-section.npz")}
    trace_hash = hashlib.sha256(trace_bytes).hexdigest()
    report["input_sha256"]["physics-trace.json"] = trace_hash
    arrays["trace_sha256"] = np.array(trace_hash)
    np.savez_compressed(args.out, **arrays)
    if args.compare:
        compare = {}
        mid_index = int(np.searchsorted(arrays["branch_volume_m3"].sum(axis=1),
                                       float(arrays["branch_volume_m3"][-1].sum()) * .5))
        mid_time = float(arrays["time_s"][mid_index])
        report["half_cavity_volume_time_s"] = mid_time
        for name, condition in [("reduced_right_gate", {"right_gate_scale": .35}),
                                ("low_pressure", {"pressure_scale": .0002}), ("no_gravity", {"g": 0.}),
                                ("smaller_time_step", {"substep": .0001}), ("finer_cells", {"pitch": .008})]:
            alt, meta = solve(trace, args.geometry, **condition)
            finite = np.isfinite(alt["wet_time_s"]) & np.isfinite(arrays["wet_time_s"])
            meta["mean_abs_marker_shift_s"] = float(np.mean(np.abs(alt["wet_time_s"][finite]-arrays["wet_time_s"][finite]))) if finite.any() else None
            cavity = finite & (alt["component"] != 0)
            meta["p95_abs_cavity_marker_shift_s"] = float(np.quantile(np.abs(alt["wet_time_s"][cavity]-arrays["wet_time_s"][cavity]), .95)) if cavity.any() else None
            meta["left_right_volume_at_baseline_half_fill_m3"] = [float(np.interp(mid_time, alt["time_s"], alt["branch_volume_m3"][:, k])) for k in (0, 1)]
            compare[name] = meta
        report["comparisons"] = compare
    args.out.with_suffix(".json").write_text(json.dumps(report, indent=2, allow_nan=False), encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("sample_count","control_volume_count","max_volume_balance_error_m3","all_markers_wet","final_fill_fractions_runner_left_right")}))


if __name__ == "__main__":
    main()
