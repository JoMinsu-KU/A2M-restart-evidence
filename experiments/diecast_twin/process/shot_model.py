"""Displacement-driven cold-chamber shot model with two thermal control volumes.

The charged metal flows irreversibly from the sleeve into the runner then the
cavity. Filling follows swept volume, while gate pressure loss and pack force
are checked against the available clamp. A lumped enthalpy balance includes
latent heat; it exchanges heat with a finite die mass, which rejects heat to
one water branch. Spatial casting defects and air entrainment are unresolved.
All lengths in metres, force in newtons, time in seconds.
"""
import json
import math
from pathlib import Path


HERE = Path(__file__).resolve().parent


def _finite(name, value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number")
    return float(value)


class ShotCycle:
    def __init__(self, geometry=None, parameters=None):
        self.params = parameters or json.loads((HERE / "parameters.json").read_text(encoding="utf-8"))
        self.mat = self.params["material"]
        self.th = self.params["thermal"]
        self.mech = self.params["mechanical"]
        g = self.params["geometry"]
        if geometry is None:
            geometry = json.loads((HERE / g["source"]).read_text(encoding="utf-8-sig"))
        self.geometry = geometry
        self.cavity_count = geometry.get("cavity_count", 1)
        if not isinstance(self.cavity_count, int) or self.cavity_count < 1:
            raise ValueError("cavity_count must be a positive integer")
        self.geometry_sources = {}
        def dimension(key, default_key=None):
            proposed = geometry.get(key)
            if default_key is not None and (proposed is None or proposed == 0):
                self.geometry_sources[key] = "local design assumption"
                proposed = g[default_key]
            else:
                self.geometry_sources[key] = "casting geometry manifest"
            if proposed is None or _finite(key, proposed) <= 0:
                raise ValueError(f"A positive geometry measurement is required: {key}")
            return float(proposed)

        self.cavity_m3 = dimension("cavity_volume_m3")
        all_feed_m3 = dimension("runner_volume_m3", "default_runner_volume_m3")
        self.gate_m2 = dimension("gate_area_m2", "default_gate_area_m2")
        projected_key = "shot_projected_area_m2" if geometry.get("shot_projected_area_m2") else "projected_area_m2"
        self.projected_m2 = dimension(projected_key)
        if projected_key == "projected_area_m2" and not geometry.get("projected_area_includes_runner", False):
            self.projected_m2 += dimension("runner_projected_area_m2", "default_runner_projected_area_m2")
        self.density_kg_m3 = geometry.get("assumed_aluminium_density_kg_m3", self.mat["density_kg_m3"])
        if _finite("density_kg_m3", self.density_kg_m3) <= 0:
            raise ValueError("Metal density must be positive")
        self.bore_area_m2 = math.pi * g["designed_shot_bore_m"] ** 2 / 4
        self.fast_shot_speed_m_s = self.mech["target_gate_velocity_m_s"] * self.gate_m2 / self.bore_area_m2
        self.biscuit_m3 = self.bore_area_m2 * g["residual_biscuit_length_m"]
        self.runner_m3 = all_feed_m3
        if geometry.get("biscuit_region_volume_m3") is not None:
            self.biscuit_m3 = dimension("biscuit_region_volume_m3")
            # The CAD-derived feeding-system volume includes its slug region.
            self.runner_m3 -= self.biscuit_m3
            if self.runner_m3 <= 0:
                raise ValueError("Shot runner volume must exceed its included biscuit region")
        self.takeup_m = g["front_travel_to_runner_m"]
        self.full_stroke_m = self.takeup_m + (self.cavity_m3 + self.runner_m3) / self.bore_area_m2
        self.pack_command_m = self.full_stroke_m + self.mech["pack_stroke_m"]
        self.charge_m3 = self.cavity_m3 + self.runner_m3 + self.biscuit_m3
        self.charge_kg = self.charge_m3 * self.density_kg_m3
        self.required_pack_clamp_n = self.mech["pack_pressure_pa"] * self.projected_m2 * self.mech["clamp_factor"]
        self.volume_m3 = self.thermal_metal_kg = self.metal_energy_j = self.water_heat_j = self.t = 0.0
        self.die_c = self.th["initial_die_c"]
        self.previous_plunger = 0.0
        self.gap = self.pressure = self.pressure_demand = 0.0
        self.clamp_force = 0.0
        self.fault = None
        self.ejected = self.biscuit_joined = self.coolant_known = False
        self.coolant_flowing = False
        self.coolant_outlet = None
        self.coolant_w = self.metal_die_w = 0.0
        self.h_pour = self._h(self.th["pour_c"])
        self.initial_j = self.charge_kg * self.h_pour + self.th["die_effective_heat_capacity_j_k"] * self.die_c
        cap_rate = self._cap_rate(self.th["reference_flow_lpm"])
        effectiveness = (self.th["reference_outlet_c"] - self.th["reference_inlet_c"]) / (
            self.th["reference_tip_c"] - self.th["reference_inlet_c"])
        self.ua_reference = -cap_rate * math.log1p(-effectiveness)

    def _h(self, temperature):
        m = self.mat
        liquid = min(1.0, max(0.0, (temperature - m["solidus_c"]) / (m["liquidus_c"] - m["solidus_c"])))
        return m["cp_j_kg_k"] * temperature + m["latent_j_kg"] * liquid

    def _metal_state(self):
        if self.thermal_metal_kg <= 0:
            return self.th["pour_c"], 0.0
        h = self.metal_energy_j / self.thermal_metal_kg
        m = self.mat
        hs = m["cp_j_kg_k"] * m["solidus_c"]
        hl = m["cp_j_kg_k"] * m["liquidus_c"] + m["latent_j_kg"]
        if h < hs:
            return h / m["cp_j_kg_k"], 1.0
        if h > hl:
            return (h - m["latent_j_kg"]) / m["cp_j_kg_k"], 0.0
        fraction_liquid = (h - hs) / (hl - hs)
        return m["solidus_c"] + fraction_liquid * (m["liquidus_c"] - m["solidus_c"]), 1.0 - fraction_liquid

    def _cap_rate(self, lpm):
        return lpm / 60000 * self.th["water_density_kg_m3"] * self.th["water_cp_j_kg_k"]

    def _thermal(self, dt, flow, inlet):
        t_metal, _ = self._metal_state()
        die_capacity = self.th["die_effective_heat_capacity_j_k"]
        self.metal_die_w = 0.0
        if self.thermal_metal_kg > 0 and not self.ejected:
            covered = min(1.0, self.volume_m3 / (self.runner_m3 + self.cavity_m3))
            area = self.projected_m2 * self.th["contact_area_over_projected_area"] * covered
            q = self.th["metal_die_htc_w_m2_k"] * area * (t_metal - self.die_c) * dt
            # No reversal in one explicit exchange, including early fill.
            potential = abs(self.metal_energy_j - self.thermal_metal_kg * self._h(self.die_c))
            limit = 0.5 * min(potential, die_capacity * abs(t_metal - self.die_c))
            q = math.copysign(min(abs(q), limit), q)
            self.metal_energy_j -= q
            self.die_c += q / die_capacity
            self.metal_die_w = q / dt
        self.coolant_outlet = None
        self.coolant_w = 0.0
        if self.coolant_known and flow > 0:
            c_dot = self._cap_rate(flow)
            ua = self.ua_reference * (flow / self.th["reference_flow_lpm"]) ** self.th["coolant_ua_flow_exponent"]
            effectiveness = -math.expm1(-ua / c_dot)
            # Analytic cooling of the lumped die against a fixed inlet over dt.
            delta = (self.die_c - inlet) * (-math.expm1(-c_dot * effectiveness * dt / die_capacity))
            q = die_capacity * delta
            self.die_c -= delta
            self.water_heat_j += q
            self.coolant_w = q / dt
            self.coolant_outlet = inlet + self.coolant_w / c_dot

    def _ready(self):
        temp, solid = self._metal_state()
        return (self.biscuit_joined and solid >= self.th["eject_solid_fraction"]
                and temp <= self.th["eject_temperature_limit_c"]
                and self.pressure <= self.mech["max_eject_pressure_pa"])

    def _integrate(self, dt, position, velocity, clamp, gap, flow, inlet):
        limit = self.runner_m3 + self.cavity_m3
        swept = self.bore_area_m2 * max(0.0, position - self.takeup_m)
        push = max(0.0, min(limit, swept) - self.volume_m3)
        _, solid = self._metal_state()
        packing = min(1.0, max(0.0, (position - self.full_stroke_m) / self.mech["pack_stroke_m"]))
        self.pressure_demand = 0.0
        if push > 1.0e-15:
            v_gate = max(0.0, velocity) * self.bore_area_m2 / self.gate_m2
            self.pressure_demand = self.mech["filling_base_pressure_pa"] + 0.5 * self.density_kg_m3 * self.mech["gate_loss_coefficient"] * v_gate ** 2
        elif self.biscuit_joined and not self.ejected:
            # Solidification of the gate isolates residual liquid from packing.
            transmission = max(0.0, 1.0 - solid / self.mech["gate_freeze_fraction"])
            self.pressure_demand = self.mech["pack_pressure_pa"] * packing * transmission
        capacity_pressure = clamp / (self.mech["clamp_factor"] * self.projected_m2)
        if not self.fault:
            if push > 1e-15 and gap > self.mech["max_gap_for_filling_m"]:
                self.fault = "OPEN_DIE_DURING_INJECTION"
            elif (push > 1e-15 and not self.biscuit_joined and self.volume_m3 > 1e-8
                  and solid >= self.mech["flow_path_freeze_fraction"]):
                self.fault = "FLOW_PATH_SOLIDIFIED"
            elif self.pressure_demand > capacity_pressure + 1 and not self.ejected:
                self.fault = "INSUFFICIENT_CLAMP_CAPACITY"
            elif self.volume_m3 > 0 and not self.ejected and gap > self.mech["max_gap_for_filling_m"] and not self._ready():
                self.fault = "PREMATURE_DIE_OPENING"
        self.pressure = 0.0 if self.ejected or gap > self.mech["max_gap_for_filling_m"] else min(capacity_pressure, self.pressure_demand)
        if not self.fault and not self.ejected:
            added_mass = push * self.density_kg_m3
            self.volume_m3 += push
            if self.volume_m3 >= limit - 1.0e-14 and not self.biscuit_joined:
                self.biscuit_joined = True
                added_mass += (self.charge_m3 - limit) * self.density_kg_m3
            self.thermal_metal_kg += added_mass
            self.metal_energy_j += added_mass * self.h_pour
        self._thermal(dt, flow, inlet)
        self.t += dt

    def step(self, dt, plunger_m, clamp_force_n, die_gap_m, coolant_flow_lpm, coolant_inlet_c):
        step = _finite("dt", dt)
        position = _finite("plunger_m", plunger_m)
        clamp = _finite("clamp_force_n", clamp_force_n)
        gap = _finite("die_gap_m", die_gap_m)
        if step <= 0 or min(position, clamp, gap) < 0:
            raise ValueError("dt must be positive; actuator position, clamp and gap must be non-negative")
        flow = None if coolant_flow_lpm is None else _finite("coolant_flow_lpm", coolant_flow_lpm)
        inlet = None if coolant_inlet_c is None else _finite("coolant_inlet_c", coolant_inlet_c)
        if flow is not None and flow < 0:
            raise ValueError("Coolant flow must be non-negative")
        self.coolant_known = flow is not None and inlet is not None
        self.coolant_flowing = self.coolant_known and flow > 0
        count = max(1, math.ceil(step / self.th["integration_step_s"]))
        distance = position - self.previous_plunger
        for i in range(count):
            interpolated = self.previous_plunger + (i + 1) / count * distance
            self._integrate(step / count, interpolated, distance / step, clamp, gap, flow, inlet)
        self.previous_plunger, self.gap, self.clamp_force = position, gap, clamp
        return self.snapshot()

    def request_eject(self):
        if self.ejected or not self.snapshot()["eject_permitted"]:
            return False
        self.ejected = True
        return True

    def snapshot(self):
        temp, solid = self._metal_state()
        runner = min(self.volume_m3, self.runner_m3)
        cavity = min(self.cavity_m3, max(0.0, self.volume_m3 - runner))
        fill = cavity / self.cavity_m3
        sleeve = self.charge_m3 - self.volume_m3
        rho = self.density_kg_m3
        retained = (self.charge_kg - self.thermal_metal_kg) * self.h_pour
        thermal_balance = self.initial_j - (self.metal_energy_j + retained
            + self.th["die_effective_heat_capacity_j_k"] * self.die_c + self.water_heat_j)
        open_ok = not self.fault and self._ready() and self.coolant_flowing
        eject_ok = open_ok and not self.ejected and self.gap >= self.mech["min_gap_for_eject_m"]
        if self.fault:
            state = "FAULT"
        elif self.ejected:
            state = "EJECTED"
        elif eject_ok:
            state = "READY_TO_EJECT"
        elif open_ok:
            state = "READY_TO_OPEN"
        elif self.biscuit_joined:
            state = "SOLIDIFYING"
        elif self.volume_m3:
            state = "FILLING_CAVITY" if cavity > 0 else "FILLING_RUNNER"
        else:
            state = "CHARGED_SLEEVE"
        return {
            "time_s": self.t, "state": state, "fault": self.fault, "fill_fraction": fill,
            "cavity_count": self.cavity_count, "volume_per_cavity_m3": cavity / self.cavity_count,
            "runner_fill_fraction": runner / self.runner_m3, "solid_fraction": solid,
            "metal_temp_c": temp, "die_temp_c": self.die_c,
            "cavity_pressure_pa": self.pressure, "demand_pressure_pa": self.pressure_demand,
            "clamp_force_n": self.clamp_force, "required_clamp_n": self.pressure_demand * self.projected_m2 * self.mech["clamp_factor"],
            "separating_force_n": self.pressure * self.projected_m2,
            "thermal_ready": self._ready(), "coolant_boundary_known": self.coolant_known, "coolant_flowing": self.coolant_flowing,
            "coolant_outlet_c": self.coolant_outlet, "water_removal_w": self.coolant_w,
            "metal_to_die_w": self.metal_die_w, "water_heat_j": self.water_heat_j,
            "open_permitted": open_ok, "eject_permitted": eject_ok, "ejected": self.ejected,
            "charge_mass_kg": self.charge_kg, "mass_in_sleeve_kg": 0 if self.ejected else sleeve * rho,
            "mass_in_runner_kg": 0 if self.ejected else runner * rho,
            "mass_in_cavity_kg": 0 if self.ejected else cavity * rho,
            "ejected_mass_kg": self.charge_kg if self.ejected else 0,
            "mass_balance_residual_kg": self.charge_kg - ((0 if self.ejected else (sleeve + runner + cavity) * rho) + (self.charge_kg if self.ejected else 0)),
            "thermal_pool_mass_residual_kg": self.thermal_metal_kg - (self.charge_kg if self.biscuit_joined else (runner + cavity) * rho),
            "thermal_balance_residual_j": thermal_balance,
        }
