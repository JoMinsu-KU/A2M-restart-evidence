import unittest

from process.reconfig_physics import WINDOW, metrics, simulate


class ReconfigurationPhysicsTest(unittest.TestCase):
    def test_addressed_challenge_and_seized_positive_control(self):
        plain=simulate("overlap")
        spare=simulate("overlap",challenge_target="spare",challenge_pattern=(0,1,1,0))
        for left,right in zip(plain,spare):
            self.assertEqual(left["aux_nl_min"],right["aux_nl_min"])
            self.assertEqual(left["grip_force_n"],right["grip_force_n"])
        working=simulate("overlap",challenge_target="active")
        blocked=simulate("stuck",challenge_target="active")
        idx=[round(t*20) for t in (5.15,5.65,6.15,6.65)]
        self.assertEqual([working[i]["aux_command"] for i in idx],[False,True,False,True])
        self.assertEqual([working[i]["aux_nl_min"]>20 for i in idx],[False,True,False,True])
        self.assertTrue(all(blocked[i]["aux_nl_min"]>20 for i in idx))

    def test_equal_underlying_pressure_but_distinct_active_command(self):
        stuck = simulate("stuck")
        scheduled = simulate("overlap")
        for a,b in zip(stuck,scheduled):
            if WINDOW[0]<=a["t_s"]<=WINDOW[1]:
                for key in ("header_bar","grip_force_n","aux_nl_min","aux_spool"):
                    self.assertEqual(a[key],b[key])
                self.assertNotEqual(a["aux_command"],b["aux_command"])
        self.assertTrue(94. < metrics(stuck)["min_force_n"] < 98.)

    def test_crossed_interventions_at_target(self):
        for cause,correct,wrong in (("stuck","service_valve","retime_load"),("overlap","retime_load","service_valve")):
            self.assertTrue(metrics(simulate(cause,correct))["passes_proof"])
            self.assertFalse(metrics(simulate(cause,wrong))["passes_proof"])
        self.assertGreater(metrics(simulate("stuck",probe_close=True))["mean_aux_nl_min"],50.)
        self.assertLess(metrics(simulate("overlap",probe_close=True))["mean_aux_nl_min"],1.)

    def test_unconnected_spare_and_closed_network_balance(self):
        a,b=simulate("stuck",spare_phase=0),simulate("stuck",spare_phase=1)
        self.assertNotEqual(a[110]["spare_spool"],b[110]["spare_spool"])
        self.assertEqual([r["grip_force_n"] for r in a],[r["grip_force_n"] for r in b])
        for load,source in ((.8,1.2),(1.2,.8),(1.,1.)):
            self.assertLess(metrics(simulate("overlap",load_scale=load,source_scale=source))["max_residual_nl"],1e-8)
        errors=[abs(metrics(simulate("overlap",hz=hz))["mean_force_n"]-metrics(simulate("overlap",hz=960))["mean_force_n"])
                for hz in (120,240,480)]
        self.assertGreater(errors[0],errors[1])
        self.assertGreater(errors[1],errors[2])


if __name__=="__main__":
    unittest.main()
