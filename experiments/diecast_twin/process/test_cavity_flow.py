import json
from pathlib import Path
import unittest

import numpy as np
from process.cavity_flow import ROOT, saturation_at, solve


class CavityFlowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.geo = ROOT / "assets/casting"
        cls.trace = json.loads((ROOT / "evidence/production/physics-trace.json").read_text(encoding="utf-8"))
        cls.flow, cls.report = solve(cls.trace, cls.geo)

    def test_volume_and_real_stroke(self):
        a, r = self.flow, self.report
        self.assertTrue(r["all_markers_wet"])
        self.assertLess(r["max_volume_balance_error_m3"], 1e-12)
        self.assertLess(r["largest_plunger_vs_shot_displacement_difference_m3"], 1e-10)
        self.assertAlmostEqual(r["final_upstream_unadmitted_m3"], 0.)
        self.assertTrue((np.diff(a["cv_saturation"], axis=0) >= -1e-6).all())
        self.assertAlmostEqual(a["volume_m3"].sum(), r["shot_volume_m3"], places=12)
        self.assertTrue(np.all(a["start_time_s"] <= a["wet_time_s"] + 1e-12))
        self.assertTrue(np.all(a["wet_time_s"] <= a["finish_time_s"] + 1e-12))
        with np.load(self.geo / "fill_samples.npz") as source:
            np.testing.assert_array_equal(source["points"], a["points"])
            np.testing.assert_array_equal(source["component"], a["component"])
        np.testing.assert_allclose(saturation_at(a, 0.), 0.)
        np.testing.assert_allclose(saturation_at(a, 20.), 1.)
        np.testing.assert_allclose(a["branch_volume_m3"][:, 0], a["branch_volume_m3"][:, 1], atol=1e-12)

    def test_restricted_and_closed_gate(self):
        a, r = solve(self.trace, self.geo, right_gate_scale=.35)
        baseline = self.flow
        mid = np.searchsorted(baseline["branch_volume_m3"][:, 0], baseline["branch_volume_m3"][-1, 0] * .5)
        t = baseline["time_s"][mid]
        volumes = [np.interp(t, a["time_s"], a["branch_volume_m3"][:, i]) for i in (0, 1)]
        self.assertLess(volumes[1], volumes[0] * .7)
        self.assertLess(r["max_mass_balance_error_kg"], 1e-8)
        shut, meta = solve(self.trace, self.geo, right_gate_scale=0.)
        self.assertTrue(np.isinf(shut["wet_time_s"][shut["component"] == 2]).all())
        self.assertAlmostEqual(meta["final_fill_fractions_runner_left_right"][2], 0.)
        self.assertGreater(meta["final_upstream_unadmitted_m3"], .00004)

    def test_zero_head_and_gravity_sensitivity(self):
        _, zero = solve(self.trace, self.geo, pressure_scale=0, g=0.)
        np.testing.assert_allclose(zero["final_fill_fractions_runner_left_right"], 0.)
        _, low = solve(self.trace, self.geo, pressure_scale=.0002)
        self.assertLess(low["final_fill_fractions_runner_left_right"][1], .5)
        no_g, report = solve(self.trace, self.geo, g=0.)
        self.assertTrue(report["all_markers_wet"])
        some = self.flow["component"] != 0
        self.assertGreater(np.mean(np.abs(self.flow["wet_time_s"][some] - no_g["wet_time_s"][some])), .0001)
        self.assertLess(report["max_volume_balance_error_m3"], 1e-12)

    def test_substeps_and_storage_mesh(self):
        base = self.flow
        finer, _ = solve(self.trace, self.geo, substep=.0001)
        sample = base["component"] != 0
        self.assertLess(np.quantile(np.abs(base["wet_time_s"][sample]-finer["wet_time_s"][sample]), .95), .002)
        dense, meta = solve(self.trace, self.geo, pitch=.008)
        self.assertGreater(meta["control_volume_count"], self.report["control_volume_count"])
        self.assertTrue(meta["all_markers_wet"])
        self.assertLess(np.quantile(np.abs(base["wet_time_s"][sample]-dense["wet_time_s"][sample]), .95), .010)


if __name__ == "__main__":
    unittest.main()
