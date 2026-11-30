from copy import deepcopy
import unittest

from control.adapt_contract import environment
from control.adapt_planners import Step, best_step, feasible_steps, graph_catalogue, kg_plan, score_trial
from control.adapt_tools import Stand, load_capture
from tools.compare_adapt import FROZEN_SOP, apply_edits, corrected_sop


def trial(profile,cause,variant=0):
    before=load_capture(profile,cause,variant,"baseline")
    after=load_capture(profile,cause,variant,"retime") if profile=="aggregate_trial" else None
    st=Stand(profile,variant,before,after)
    trace=[]
    def send(name,args):
        result=st.call(name,args)
        trace.append(dict(name=name,arguments=args,result=result))
        return result
    dec=kg_plan(send,st.env)
    return dict(profile=profile,cause=cause,variant=variant),st.env,trace,dec,before,after


class AdaptivePlannerTests(unittest.TestCase):
    def test_paired_native_readback_and_reverse_cost(self):
        args=trial("aggregate_trial","overlap")
        score=score_trial(*args)
        self.assertTrue(score["grounded_correct"])
        self.assertEqual(score["paths"],["controlled_grip_response"])
        self.assertEqual(score["cost"],5)
        broken=deepcopy(args)
        broken[2][-1]["result"]["mean"]+=1
        self.assertFalse(score_trial(*broken)["grounded_correct"])

    def test_electrically_alive_spare_is_not_a_local_witness(self):
        spec,env,_,_,before,after=trial("position","stuck")
        st=Stand("position",0,before)
        records=graph_catalogue(env)
        names=[next(n for n,d in records.items() if d["role"]==role and d["scope"]==scope) for role,scope in
               [("command","aux"),("position","spare")]]
        events=[]
        for name in names:
            args={"operation":name,"trial":"baseline"}
            events.append({"name":"read_signal","arguments":args,"result":st.call("read_signal",args)})
        dec={"cause":"stuck","evidence_ids":[e["result"]["receipt_id"] for e in events]}
        self.assertFalse(score_trial(spec,env,events,dec,before,after)["grounded_correct"])

    def test_cost_changes_selected_measurement(self):
        steps=(Step("position","pos","baseline",1),Step("branch","meter","baseline",3),Step("command","plc","baseline",1))
        self.assertEqual(best_step(steps,{},8)[1].fact,"position")
        steps=(Step("position","pos","baseline",3),Step("branch","meter","baseline",1),steps[2])
        self.assertEqual(best_step(steps,{},8)[1].fact,"branch")

    def test_site_relations_and_sop_patch(self):
        env=environment("branch",1)
        steps=feasible_steps(graph_catalogue(env))
        plan,edits=corrected_sop(steps)
        self.assertEqual(apply_edits(FROZEN_SOP,edits),plan)
        self.assertEqual(len(edits),2)
        sm=next(s for s in env["submodels"] if s["idShort"]=="Assembly")
        rel=next(e for e in sm["submodelElements"] if e["idShort"]=="AtQA27")
        rel["second"]["keys"][-1]["value"]="header"
        with self.assertRaises(ValueError):
            graph_catalogue(env)

    def test_passive_twin_and_specific_handoff(self):
        _,_,_,a,_,_=trial("aggregate_locked","stuck")
        args=trial("aggregate_locked","overlap")
        b=args[3]
        self.assertEqual(a["choices"],b["choices"])
        self.assertTrue(score_trial(*args)["targeted_handoff"])
        b["check_code"]="none"
        b["requested_check"]="check it"
        self.assertFalse(score_trial(*args)["grounded_correct"])
