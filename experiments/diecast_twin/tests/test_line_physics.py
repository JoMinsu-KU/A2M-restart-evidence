import unittest

from process.line_physics import CHECK_WINDOW, LIMITS, REGISTERED, meter_evidence, simulate


class LineUtilityModelTest(unittest.TestCase):
    def test_air_loss_appears_only_under_load_and_does_not_change_water(self):
        normal, restricted = simulate(), simulate(header="low")
        self.assertEqual(normal[:30], restricted[:30])
        self.assertEqual(len(normal), 121)
        for good, bad in zip(normal, restricted):
            for line in ("A", "B"):
                for prop in ("flow_lpm", "die_c", "outlet_c"):
                    self.assertEqual(good["lines"][line][prop], bad["lines"][line][prop])
            if CHECK_WINDOW[0] <= good["t_s"] <= CHECK_WINDOW[1]:
                self.assertGreater(good["header_bar"], LIMITS["min_header_bar"])
                self.assertLess(bad["header_bar"], LIMITS["min_header_bar"])
                for line,prop,minimum in (("A","blow_nl_min",LIMITS["min_blow_nl_min"]),
                                          ("B","grip_force_n",LIMITS["min_grip_force_n"])):
                    self.assertGreater(good["lines"][line][prop],minimum)
                    self.assertLess(bad["lines"][line][prop],minimum)
        self.assertGreater(restricted[-1]["header_bar"],restricted[75]["header_bar"])

    def test_pulse_cooling_and_local_air_fault_are_line_specific(self):
        normal = simulate()
        self.assertFalse(normal[55]["lines"]["B"]["valve_open"])
        self.assertLess(normal[55]["lines"]["B"]["flow_lpm"],.01)
        self.assertGreater(normal[55]["lines"]["A"]["flow_lpm"],1.9)
        self.assertGreater(normal[75]["lines"]["B"]["flow_lpm"],1.9)
        restricted = simulate(restriction="A",air_restriction="B")
        self.assertLess(restricted[75]["lines"]["A"]["flow_lpm"],1.01)
        self.assertGreater(restricted[75]["lines"]["A"]["air_bar"],LIMITS["min_air_bar"])
        self.assertLess(restricted[75]["lines"]["B"]["grip_force_n"],LIMITS["min_grip_force_n"])
        self.assertGreater(restricted[75]["header_bar"],LIMITS["min_header_bar"])

    def test_profile_transfer_and_meter_receipts_are_independent(self):
        normal = simulate()
        swapped = simulate(meter="swapped",swap_profiles=True,record_missing=True)
        self.assertEqual(swapped[75]["lines"]["A"]["profile"],"pulse")
        self.assertEqual(swapped[75]["lines"]["A"]["grip_force_n"],normal[75]["lines"]["B"]["grip_force_n"])
        self.assertEqual(swapped,simulate(meter="swapped",swap_profiles=True,record_missing=False))
        evidence = meter_evidence(swapped)
        self.assertEqual(evidence["registered"],REGISTERED)
        self.assertEqual(evidence["receipt"]["A"],"FT-B")
        self.assertIsNone(meter_evidence(swapped,True)["receipt"])
        self.assertEqual(evidence["readings"]["FT-B"][55]["flow_lpm"],swapped[55]["lines"]["A"]["flow_lpm"])


if __name__ == "__main__":
    unittest.main()
