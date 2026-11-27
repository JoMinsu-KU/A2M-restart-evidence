from copy import deepcopy

import pytest

from control.adapt_contract import PROFILES, catalogue, endpoint, environment
from control.adapt_tools import Stand


def rows():
    return [{"t_s":5+i/20,"loadcell_n":100.2,"spare_spool":0.,"spare_command":0.,
             "command_echo":1.,"aux_command":0.,"aux_spool":.73,"aux_nl_min":37.2,"common_nl_min":62.8}
            for i in range(21)]


def test_relocated_meter_preserves_address_but_changes_scope():
    def flow(p):
        return next(r for r in catalogue(environment(p)) if r["role"]=="flow")
    local,shared = flow("branch"),flow("aggregate_trial")
    assert (local["name"],local["serial"])==(shared["name"],shared["serial"])
    assert (local["scope"],shared["scope"])==("aux","header")
    assert not any(r["role"]=="command" and r["scope"]=="aux" for r in catalogue(environment("aggregate_locked")))


def test_native_scope_conflict_and_unregistered_change():
    env = environment("aggregate_trial")
    altered = deepcopy(env)
    for sm in altered["submodels"]:
        for op in sm["submodelElements"]:
            if op["idShort"]==endpoint("common_flow",0):
                next(q for q in op["qualifiers"] if q["type"]=="Scope")["value"]="aux"
    with pytest.raises(ValueError):
        catalogue(altered)
    locked = Stand("aggregate_locked",0,rows())
    with pytest.raises(ValueError):
        locked.call("run_trial",{"operation":endpoint("retime",0)})


def test_position_conversion_and_retired_channel_provenance():
    for v,unit,mean in ((0,"1",.73),(1,"%",73.)):
        service = Stand("position",v,rows())
        current = service.call("read_signal",{"operation":endpoint("local_position",v),"trial":"baseline"})
        old = service.call("read_signal",{"operation":endpoint("old_position",v),"trial":"baseline"})
        echo = service.call("read_signal",{"operation":endpoint("grip_enable",v),"trial":"baseline"})
        assert (current["unit"],current["mean"])==(unit,mean)
        assert (old["scope"],old["status"],old["mean"])==("spare","retired",0.)
        assert (echo["independent"],echo["scope"])==(False,"gripper")


def test_trial_is_acquired_before_read_and_has_own_digest():
    after = [{**r,"loadcell_n":119.} for r in rows()]
    stand = Stand("aggregate_trial",0,rows(),after)
    query = {"operation":endpoint("proof_force",0),"trial":"R1"}
    with pytest.raises(ValueError):
        stand.call("read_signal",query)
    before = stand.call("read_signal",{**query,"trial":"baseline"})
    issued = stand.call("run_trial",{"operation":endpoint("retime",0)})
    observed = stand.call("read_signal",query)
    assert issued["trial"]==observed["trial"]=="R1"
    assert len({r["receipt_id"] for r in (before,issued,observed)})==3
    assert (before["min"],observed["min"])==(100.,119.)


def test_missing_timepoint_and_equal_catalogue_between_native_interfaces():
    for config in PROFILES:
        service = Stand(config,0,rows()[:-1])
        compact = service.call("get_catalogue",{})
        assert compact["operations"]==catalogue(service.call("get_submodels",{"value":"AdaptiveCommissioning"}))
        assert service.call("get_aas",{})==service.call("get_submodels",{"process_name":"AdaptiveCommissioning"})
        with pytest.raises(ValueError):
            service.call("read_signal",{"operation":endpoint("proof_force",0),"trial":"baseline"})
