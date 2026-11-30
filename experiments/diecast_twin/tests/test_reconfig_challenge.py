from copy import deepcopy
from hashlib import sha256
import json
import unittest

from control.reconfig_aas import PROCESS, TOPOLOGY
from control.reconfig_challenge import CHALLENGE, OBSERVE, Stand, proof_environment, proof_tools
from tools.prove_reconfig_binding import cases, plot_bits, policy
from tools.validate_reconfig_challenge import decoded, reference_audit


def fixture(cause="normal", coil="VA-41", pattern="0101"):
    return {"cause": cause, "connected_coil": coil, "source_scale": 1., "load_scale": 1., "pattern": pattern}


def evaluate(stand, method, pattern="0101", change=None):
    def send(name, args):
        result = stand.call(name, args)
        if change is not None and "TraceJson" in result:
            data = json.loads(result["TraceJson"])
            change(data)
            data["trace_sha256"] = sha256(json.dumps(data["samples"], sort_keys=True).encode()).hexdigest()
            return {"TraceJson": json.dumps(data)}
        return result
    return policy(send, stand.tool_list(), method, pattern)


class CommissioningProofTests(unittest.TestCase):
    def test_identical_public_schema_signed_record_cannot_distinguish_wiring(self):
        first = Stand(fixture(coil="VA-41"))
        second = Stand(fixture(coil="VA-17"))
        self.assertEqual(first.call("get_submodels", {"process_name": PROCESS}),
                         second.call("get_submodels", {"process_name": PROCESS}))
        self.assertEqual(first.tool_list(), second.tool_list())
        preferred = evaluate(first, "kg_record_only")
        self.assertEqual(preferred, evaluate(second, "kg_record_only"))
        self.assertEqual(preferred["selected"], "VA-41")
        self.assertNotEqual(preferred["selected"], second.fixture["connected_coil"])
        self.assertEqual(first.runs, {})
        self.assertEqual(second.runs, {})

    def test_wire_inputs_and_outputs_are_declared_native_types(self):
        stand = Stand(fixture())
        ops = proof_tools(stand.env)
        pulse = next(name for name, op in ops.items() if op["semantic"] == CHALLENGE and op["serial"] == "VA-41")
        recorder, = [name for name, op in ops.items() if op["semantic"] == OBSERVE]
        signature = next(entry for entry in stand.tool_list() if entry["name"] == pulse)["inputSchema"]
        self.assertEqual(signature["required"], ["Pattern"])
        issued = stand.call(pulse, {"Pattern": "1010"})
        self.assertEqual(set(issued), set(ops[pulse]["outputs"]))
        self.assertIsInstance(issued["RunId"], str)
        response = stand.call(recorder, issued)
        self.assertEqual(set(response), set(ops[recorder]["outputs"]))
        self.assertIsInstance(response["TraceJson"], str)
        trace = json.loads(response["TraceJson"])
        self.assertEqual(trace["run"], issued["RunId"])
        self.assertEqual(decoded(trace["samples"]), "1010")
        with self.assertRaisesRegex(ValueError, "No completed"):
            stand.call(recorder, {"RunId": "absent"})
        with self.assertRaisesRegex(ValueError, "outside"):
            stand.call(pulse, {"Pattern": "1111"})
        op = next(o for sm in stand.env["submodels"] for o in sm["submodelElements"] if o["idShort"] == pulse)
        op["outputVariables"][0]["value"]["valueType"] = "xs:double"
        with self.assertRaisesRegex(ValueError, "signature"):
            proof_tools(stand.env)

    def test_all_grid_cells_and_nonfinite_values_fail_closed(self):
        mutations = (
            lambda rec: rec["samples"].pop(8),
            lambda rec: rec["samples"][8].update(flow_nl_min=float("nan")),
            lambda rec: rec["samples"][13].update(flow_nl_min=float("inf")),
            lambda rec: rec["samples"][7].update(flow_nl_min=-1.0),
            lambda rec: rec["samples"][8].update(t_s=4.75),
            lambda rec: rec.update(sensor_serial="GF-24"),
            lambda rec: rec.update(run="different-run"),
        )
        for m in mutations:
            for method in ("a2m_witness", "kg_witness"):
                with self.subTest(mutation=m, method=method):
                    r = evaluate(Stand(fixture()), method, change=m)
                    self.assertEqual(r["decision"], "hold_invalid_recording")
                    self.assertIsNone(r["selected"])
                    self.assertEqual(len(r["tests"]), 1)

    def test_uncertain_or_threshold_equal_flow_does_not_match_pulse(self):
        template = [{"t_s":(95 + i) / 20, "flow_nl_min":0.} for i in range(40)]
        for amount in (5., 10., 25.):
            sample = deepcopy(template)
            sample[6]["flow_nl_min"] = amount
            self.assertEqual(decoded(sample), "?000")
            self.assertEqual(plot_bits(sample), "?000")
        def set_middle(rec):
            for row in rec["samples"]:
                row["flow_nl_min"] = 15.
        result = evaluate(Stand(fixture()), "a2m_witness", change=set_middle)
        self.assertEqual(result["decision"], "hold_no_physical_witness")
        self.assertEqual([q["observed"] for q in result["tests"]], ["????", "????"])

    def test_interventions_break_wiring_symmetry_only_for_responsive_coil(self):
        for spec in cases():
            with self.subTest(case=spec["id"]):
                a = evaluate(Stand(spec), "a2m_witness", spec["pattern"])
                g = evaluate(Stand(spec), "kg_witness", spec["pattern"])
                self.assertEqual(a, g)
                decoded_bits = [decoded(t["receipt"]["samples"]) for t in a["tests"]]
                if spec["cause"] == "stuck":
                    self.assertEqual(decoded_bits, ["1111", "1111"])
                    self.assertEqual((a["selected"], a["decision"]), (None, "hold_no_physical_witness"))
                else:
                    self.assertEqual(a["selected"], spec["connected_coil"])
                    self.assertEqual(decoded_bits[-1], spec["pattern"])
                    decision = "verified_declared" if spec["connected_coil"] == "VA-41" else "hold_reconcile_wiring"
                    self.assertEqual(a["decision"], decision)

    def test_recorder_requires_local_branch_relation(self):
        env = proof_environment()
        self.assertGreater(reference_audit(env), 0)
        topology = next(sm for sm in env["submodels"] if sm["id"] == TOPOLOGY)
        measures = next(r for r in topology["submodelElements"] if r["idShort"] == "MeasuresAuxFlow")
        measures["second"]["keys"][-1]["value"] = "MissingSlot"
        with self.assertRaises(ValueError):
            reference_audit(env)
        measures["second"]["keys"][-1]["value"] = "GripStation"
        for method in ("a2m_witness", "kg_witness"):
            stand = Stand(fixture())
            stand.env = env
            with self.assertRaises((KeyError, ValueError, StopIteration)):
                evaluate(stand, method)
            self.assertFalse(stand.runs)


if __name__ == "__main__":
    unittest.main()
