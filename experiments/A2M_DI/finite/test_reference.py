import math
import unittest
from itertools import product
from model import FAMILIES, catalog, compile_witness
from plant import DiscretePlant
from policies import Candidate, PublicModel, exact_reference, greedy_query, next_step
from run_study import checked_vote


class ReferenceTests(unittest.TestCase):
    def test_one_complete_test_and_two_partial_tests(self):
        # left/right each establishes one action on 1/3 of worlds. Combined
        # they identify all worlds. The expensive single assay costs 3.
        m = PublicModel(("a","b","full"),(1,1,3), (
            Candidate("p","resume",1,(0,0,1)),
            Candidate("n1","reject",1,(1,0,0)),
            Candidate("n2","reject",1,(0,1,0))))
        s = m.support([])
        one = exact_reference(m,s,m.tests,1)
        self.assertTrue(math.isinf(one["expected"]))
        self.assertAlmostEqual(1/3, one["resolution_probability"])
        full = exact_reference(m,s,m.tests,3)
        self.assertAlmostEqual(5/3, full["expected"])
        self.assertEqual(2, full["worst"])
        self.assertEqual(1, full["resolution_probability"])

    def test_information_gain_and_ec2_can_disagree(self):
        # Uniform 8 hypotheses. qA reveals a nuisance and qB the action.
        h = tuple(Candidate(str(i),"resume" if i==7 else "reject",1,(i//4,int(i==7)))
                  for i in range(8))
        m = PublicModel(("nuisance","qualification"),(1,1),h)
        self.assertEqual(greedy_query(m,m.support([]),m.tests,False),"nuisance")
        self.assertEqual(greedy_query(m,m.support([]),m.tests,True),"qualification")

    def test_separate_world_and_public_response_implementations(self):
        for family,v in product(FAMILIES,range(8)):
            dev = DiscretePlant.initialize(family,"19a15f100000002e",v)
            m,p = catalog(family,dev.base,v in (0,1,6,7),v not in (4,5),v==6)
            hist = [(q,dev.measure(q)) for q in ("read",*p["permitted"])]
            group = m.support(hist)
            self.assertTrue(group)
            if v in (4,5):
                self.assertIsNone(m.decision(group))
            else:
                self.assertEqual(m.decision(group),"resume" if dev.qualify() else "reject")

    def test_empty_model_and_enforcement(self):
        m,p=catalog("F2","19a15f100000002e",False,True)
        self.assertFalse(m.support([("read",-999)]))
        for policy in ("B0","B1","B2","B3","B4","B5","C0","C1"):
            self.assertEqual(next_step(policy,m,[("read",-999)],p["permitted"],p["maintained_order"],8),
                             "handoff")
        alias = DiscretePlant.initialize("F2","19a15f100000002e",3)
        hist=[("read",alias.measure("read"))]
        self.assertEqual(checked_vote("B5","resume",m,hist),"handoff")
        raw=hist+[("local",alias.measure("local"))]
        self.assertGreater(len(compile_witness(m,hist)["compatible_hypotheses"]),
                           len(compile_witness(m,raw)["compatible_hypotheses"]))
        self.assertNotIn("reject",str(compile_witness(m,raw)))


if __name__ == "__main__":
    unittest.main()
