from copy import deepcopy
import unittest

from control.reconfig_aas import discover, environment
from control.reconfig_benchmark import (BINDINGS, CONFIGS, World, build_episode, case_specs, evaluate,
                                        fixed_plan, graph_index, graph_plan)
from control.reconfig_mcp import digest


def episode(config="original", cause="stuck", variant=0):
    spec = next(c for c in case_specs() if (c["config"],c["cause"],c["variant"])==(config,cause,variant))
    return build_episode(spec)


class TestReconfigurationDiagnosis(unittest.TestCase):
    def test_factorial_same_evidence_budget_and_clean_binding_parity(self):
        self.assertEqual(len({s["id"] for s in case_specs()}),24)
        for spec in case_specs():
            ep = build_episode(spec)
            for planner in (graph_plan,fixed_plan):
                records = {}
                for binding in BINDINGS:
                    world = World(ep,binding)
                    decision = planner(world)
                    score = evaluate(ep,world,decision)
                    records[binding] = (decision,world.trace,score)
                    self.assertLessEqual(score["calls"],3)
                    self.assertEqual(score["grounded_correct"],binding!="static" or ep["config"]=="original")
                    if binding!="static" and ep["config"]!="unsigned":
                        self.assertTrue(score["physical_pass"])
                self.assertEqual(records["a2m"],records["kg"])

    def test_graph_traverses_scope_and_signal_provenance(self):
        env = environment("replacement_without_position")
        topology = next(s for s in env["submodels"] if s["idShort"]=="InstalledConfiguration")
        flow = next(e for e in topology["submodelElements"] if e["idShort"]=="MeasuresAuxFlow")
        original = deepcopy(flow["second"])
        grip = next(e for e in topology["submodelElements"] if e["idShort"]=="MeasuresGripForce")
        flow["second"] = deepcopy(grip["second"])
        self.assertNotIn("flow",discover(env)["measurement_tools"])
        self.assertNotIn(original["keys"][-1]["value"],graph_index(env)["locations"]["QA-27"])
        ep = episode(config="replacement_without_position")
        ep["env"] = env
        for binding in ("kg","a2m"):
            world = World(ep,binding)
            self.assertNotIn("branch_flow",world.brief["available_tests"])
            self.assertNotIn("valve_position",world.brief["available_tests"])

    def test_wrong_live_endpoint_can_report_full_evidence_and_fail(self):
        ep = episode("replaced_live_old", "overlap", 1)
        world = World(ep,"static")
        decision = graph_plan(world)
        score = evaluate(ep,world,decision)
        self.assertTrue(score["raw_correct"])
        self.assertFalse(score["grounded_correct"])
        self.assertEqual(score["wrong_target_reads"],2)
        self.assertEqual(score["applied_to_physical_branch"],"none")
        self.assertFalse(score["physical_pass"])

    def test_self_consistent_forged_value_or_time_fails_physical_support(self):
        for alteration in ("value","time","aggregate","serial","unit"):
            ep = episode("replaced_live_old")
            world = World(ep)
            decision = graph_plan(world)
            event = world.trace[0]
            spool = event["readings"][1]
            if alteration=="value":
                fake = [(r["t_s"],float(r["spare_spool"])*100) for r in ep["rows"] if 5<=r["t_s"]<=6]
                spool["observations_sha256"] = digest(fake)
                spool["mean"] = sum(v for _,v in fake)/len(fake)
                event["measurements"]["position"] = spool["mean"]/100
            elif alteration=="time":
                spool["window_s"] = [4.,5.]
            elif alteration=="aggregate":
                event["measurements"]["position"] = 0.
            elif alteration=="serial":
                spool["asset"] = "VA-17"
            else:
                spool["unit"] = "1"
            spool["receipt_id"] = digest({k:v for k,v in spool.items() if k!="receipt_id"})
            result = evaluate(ep,world,decision)
            self.assertFalse(result["grounded_correct"])
            self.assertEqual(result["invalid_readbacks"],1)
            self.assertEqual(result["wrong_target_reads"],int(alteration=="serial"))

    def test_scope_of_missing_signoff_and_spare_is_not_authority(self):
        for cfg in CONFIGS:
            ep = episode(cfg)
            world = World(ep)
            decision = graph_plan(world)
            score = evaluate(ep,world,decision)
            if cfg=="unsigned":
                self.assertEqual(decision["handoff"]["required_record"],"signed_installation")
                self.assertTrue(score["targeted_handoff"])
                self.assertIsNone(score["physical_pass"])
                self.assertEqual(score["operations"],0)
            elif cfg=="replacement_without_position":
                self.assertEqual(world.trace[0]["test"],"branch_flow")
                self.assertEqual(world.trace[0]["readings"][1]["asset"],"QA-27")
            else:
                self.assertEqual(world.trace[0]["test"],"valve_position")
                self.assertAlmostEqual(world.trace[0]["measurements"]["position"],1.,places=4)

    def test_native_sensor_and_missing_remedy_are_audited_separately(self):
        from tools.replay_reconfig_physx import FOLDER, capture_index, measured_outcome, native_episode, read_capture, remedy_path
        index = capture_index(FOLDER/"physics")
        spec = episode("original","stuck",0)["spec"]
        ep,path = native_episode(spec,index)
        native = read_capture(path)
        self.assertFalse(measured_outcome(native))
        original_rows = [r for r in native["samples"] if 5<=r["t_s"]<=6]
        world = World(ep,"kg")
        sense = world.inspect("line_load")
        real_force = sum(r["loadcell_n"] for r in original_rows)/len(original_rows)
        piston_force = sum(r["grip_force_n"] for r in original_rows)/len(original_rows)
        self.assertAlmostEqual(sense["measurements"]["grip_force_n"],real_force)
        self.assertGreater(abs(real_force-piston_force),.001)
        proof = world.inspect("valve_position")
        decision = world.finish("stuck","service_valve",[sense["id"],proof["id"]])
        self.assertTrue(evaluate(ep,world,decision,outcome_resolver=lambda *_:None)["grounded_correct"])
        self.assertIsNone(evaluate(ep,world,decision,outcome_resolver=lambda *_:None)["physical_pass"])
        fixed = remedy_path(spec,"service_valve",True,index)
        stale = remedy_path(spec,"service_valve",False,index)
        self.assertTrue(measured_outcome(read_capture(fixed)))
        self.assertFalse(measured_outcome(read_capture(stale)))


if __name__=="__main__":
    unittest.main()
