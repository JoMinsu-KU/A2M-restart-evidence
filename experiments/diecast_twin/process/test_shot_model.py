import unittest

from process.shot_model import ShotCycle


# Independent fixture for conservation/refusal tests, not an installed mold.
GEOMETRY = {"cavity_volume_m3": 9.22e-5, "runner_volume_m3": 3.2e-5,
            "projected_area_m2": 0.0108, "gate_area_m2": 0.00006}


def stroke(shot, t):
    return shot.pack_command_m * min(t / 0.45, 1.0)


def simulate(dt, *, flow=2, until=6, shot=None):
    shot = shot or ShotCycle(GEOMETRY)
    n = round(until / dt)
    for i in range(1, n + 1):
        s = shot.step(dt, stroke(shot, i * dt), 2.45e6, 0, flow, 69.7)
    return shot, s


class ShotTests(unittest.TestCase):
    def test_displacement_mass_volume_and_temperature_conservation(self):
        shot = ShotCycle(GEOMETRY)
        for i in range(450):
            t = (i + 1) / 100
            pos = stroke(shot, t)
            s = shot.step(.01, pos, 2.45e6, 0, 2.0, 69.7)
            self.assertIsNone(s["fault"])
            swept = max(0, pos - shot.takeup_m) * shot.bore_area_m2
            expect_fill = min(1.0, max(0, swept - shot.runner_m3) / shot.cavity_m3)
            self.assertAlmostEqual(s["fill_fraction"], expect_fill, places=8)
            self.assertLess(abs(s["mass_balance_residual_kg"]), 1e-10)
            self.assertLess(abs(s["thermal_pool_mass_residual_kg"]), 1e-10)
            self.assertLess(abs(s["thermal_balance_residual_j"]), 1e-5)
            self.assertGreaterEqual(s["water_heat_j"], 0)
            self.assertGreaterEqual(s["metal_temp_c"], s["die_temp_c"])
            self.assertAlmostEqual(s["water_removal_w"],
                (s["coolant_outlet_c"] - 69.7) * shot._cap_rate(2), places=8)
        self.assertEqual(s["fill_fraction"], 1)

    def test_liquid_mushy_solid_phase_enthalpy(self):
        shot = ShotCycle(GEOMETRY)
        shot.thermal_metal_kg = 0.3
        for t, solid in [(680, 0), (580, 0), (547.5, .5), (515, 1), (400, 1)]:
            shot.metal_energy_j = .3 * shot._h(t)
            recovered = shot._metal_state()
            self.assertAlmostEqual(recovered[0], t)
            self.assertAlmostEqual(recovered[1], solid)
        self.assertAlmostEqual(shot._h(580)-shot._h(515), 65 * shot.mat["cp_j_kg_k"] + shot.mat["latent_j_kg"])

    def test_clamp_and_invalid_open_refusal(self):
        weak = ShotCycle(GEOMETRY)
        s = weak.step(.25, weak.pack_command_m, 1000, 0, 2, 69.7)
        self.assertEqual(s["fault"], "INSUFFICIENT_CLAMP_CAPACITY")
        self.assertFalse(weak.request_eject())
        open_die = ShotCycle(GEOMETRY)
        s = open_die.step(.25, open_die.pack_command_m, 2.45e6, .03, 2, 69.7)
        self.assertEqual(s["fault"], "OPEN_DIE_DURING_INJECTION")
        hot, s = simulate(.01, until=.5)
        self.assertFalse(s["open_permitted"])
        s = hot.step(.01, hot.pack_command_m, 2.45e6, .01, 2, 69.7)
        self.assertEqual(s["fault"], "PREMATURE_DIE_OPENING")
        self.assertFalse(hot.request_eject())

    def test_actual_coolant_evidence_controls_heat_and_ejection(self):
        shot, normal = simulate(.02, until=25)
        _, restricted = simulate(.02, until=25, flow=.5)
        self.assertGreater(normal["water_heat_j"], restricted["water_heat_j"])
        self.assertGreater(restricted["die_temp_c"], normal["die_temp_c"])
        self.assertTrue(normal["open_permitted"])
        self.assertFalse(normal["eject_permitted"])
        s = shot.step(.1, 0, 0, .25, 2, 69.7)
        self.assertTrue(s["eject_permitted"])
        self.assertTrue(shot.request_eject())
        self.assertFalse(shot.request_eject())
        self.assertAlmostEqual(shot.snapshot()["ejected_mass_kg"], shot.charge_kg)
        self.assertLess(abs(shot.snapshot()["thermal_balance_residual_j"]), 1e-5)
        unknown, noflow = simulate(.02, until=25, flow=None)
        self.assertTrue(noflow["thermal_ready"])
        self.assertFalse(noflow["open_permitted"])
        self.assertEqual(noflow["water_heat_j"], 0)
        _, stagnant = simulate(.02, until=25, flow=0)
        self.assertTrue(stagnant["coolant_boundary_known"])
        self.assertFalse(stagnant["coolant_flowing"])
        self.assertFalse(stagnant["open_permitted"])

    def test_measured_biscuit_is_counted_once(self):
        geometry = dict(GEOMETRY, biscuit_region_volume_m3=0.000009)
        shot = ShotCycle(geometry)
        self.assertAlmostEqual(shot.runner_m3 + shot.biscuit_m3, geometry["runner_volume_m3"])
        self.assertAlmostEqual(shot.charge_m3, geometry["cavity_volume_m3"] + geometry["runner_volume_m3"])

    def test_installed_shot_geometry_real_cycle(self):
        shot = ShotCycle()
        self.assertEqual(shot.cavity_count, 2)
        self.assertAlmostEqual(shot.charge_m3, shot.geometry["shot_volume_m3"], places=12)
        self.assertAlmostEqual(shot.charge_kg, shot.geometry["shot_mass_kg"], places=10)
        self.assertAlmostEqual(shot.projected_m2, shot.geometry["shot_projected_area_m2"], places=12)
        self.assertGreater(shot.full_stroke_m, shot.takeup_m)
        self.assertLess(shot.pack_command_m, .42)
        position = max_pressure = 0
        for i in range(1500):
            speed = .16 if position < shot.takeup_m * .92 else min(.95, shot.fast_shot_speed_m_s)
            position = min(shot.pack_command_m, position + speed * .02)
            s = shot.step(.02, position, 2.45e6, 0, 2.0, 69.7)
            self.assertIsNone(s["fault"])
            self.assertLess(abs(s["thermal_balance_residual_j"]), 1e-5)
            max_pressure = max(max_pressure, s["cavity_pressure_pa"])
            if s["open_permitted"]:
                break
        self.assertTrue(s["open_permitted"])
        self.assertGreater(max_pressure, 10e6)
        self.assertLessEqual(max_pressure, shot.mech["pack_pressure_pa"])
        shot.step(.2, 0., 2.45e6, 0., 2, 69.7)
        shot.step(.5, 0., 0, .46, 2, 69.7)
        self.assertTrue(shot.request_eject())
        self.assertAlmostEqual(shot.snapshot()["ejected_mass_kg"], shot.geometry["shot_mass_kg"], places=10)

    def test_timestep_convergence_and_short_shot(self):
        _, coarse = simulate(.02, until=3.0)
        _, fine = simulate(.002, until=3.0)
        self.assertAlmostEqual(coarse["fill_fraction"], fine["fill_fraction"], places=8)
        self.assertLess(abs(coarse["metal_temp_c"] - fine["metal_temp_c"]), 1.5)
        self.assertLess(abs(coarse["solid_fraction"] - fine["solid_fraction"]), .025)
        shot = ShotCycle(GEOMETRY)
        target = shot.takeup_m + (shot.runner_m3 + shot.cavity_m3 * .5) / shot.bore_area_m2
        shot.step(.5, target, 2.45e6, 0., 2, 69.7)
        s = shot.step(15, 0, 2.45e6, 0., 2, 69.7)
        self.assertAlmostEqual(s["fill_fraction"], .5)
        self.assertFalse(s["open_permitted"])
        self.assertFalse(shot.request_eject())
        s = shot.step(1, shot.pack_command_m, 2.45e6, 0., 2, 69.7)
        self.assertEqual(s["fault"], "FLOW_PATH_SOLIDIFIED")


if __name__ == "__main__":
    unittest.main()
