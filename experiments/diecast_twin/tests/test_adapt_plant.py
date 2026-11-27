import unittest

from process.adapt_plant import channels
from tools.capture_adapt_plant import measure


class PhysicalTransducerTests(unittest.TestCase):
    def test_same_meter_serial_uses_actual_installed_tap(self):
        shared = next(s for s in channels("aggregate_trial") if s[1]=="QA-27")
        branch = next(s for s in channels("branch") if s[1]=="QA-27")
        row={"t_s":5.5,"header_bar":4.3,"aux_nl_min":0.}
        def read(sensor):
            field=sensor[3]
            return measure([row],{field:{"physical_port":sensor[2],"quantum":sensor[5]}},1.)[0][field]
        self.assertEqual(read(shared),92.)
        self.assertEqual(read(branch),0.)
        self.assertNotEqual(shared[2],branch[2])

    def test_echo_observes_gripper_not_active_valve(self):
        row={"t_s":5.5,"grip_active":True,"aux_command":False}
        calibrated=measure([row],{"command_echo":{"physical_port":"/World/Ports/BController","quantum":1.}},1.)
        self.assertEqual(calibrated[0]["command_echo"],1.)
        for layout in ("aggregate_trial","aggregate_locked"):
            self.assertFalse({"aux_command","aux_spool","aux_nl_min"} & {r[3] for r in channels(layout)})
