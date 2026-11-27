"""Blinded, paired active diagnosis for a reconfigurable two-line commissioning cell."""
from collections import defaultdict
from copy import deepcopy
from functools import lru_cache
from hashlib import sha256
from itertools import product
import math
import json

from control.aas import instant
from process import reconfig_physics as physics


CONFIGS = ("original", "replaced_live_old", "replacement_without_position", "unsigned")
BINDINGS = ("static", "kg", "a2m")
TESTS = ("line_load", "valve_position", "branch_flow")
CAUSES = ("normal", "stuck", "overlap", "unresolved")
REMEDIES = ("none", "service_valve", "retime_load", "verify_wiring")
ACTION = dict(zip(CAUSES, REMEDIES))
WINDOW = [5.0, 6.0]
MAX_TESTS = 3

BENCHMARK_BRIEF = {
    "task": "Identify the auxiliary branch fault and recommend one virtual remedy. "
            "First establish the commissioned identity of its active valve. When unconfirmed, ask to verify wiring.",
    "equipment": "Supply feeds the shared header, the gripper and a blow station with a switchable auxiliary valve.",
    "hypotheses": {
        "normal": "In the proof window the auxiliary valve is commanded closed and independently observed closed; normal proof force.",
        "stuck": "Closed command but independent spool open or positive branch delivery; proof force drops.",
        "overlap": "Open command and independent spool open or positive branch delivery during grip; proof force drops.",
        "unresolved": "Identity or evidence insufficient; verify the auxiliary valve and its channel against the installation.",
    },
    "actions": ACTION, "window_s": WINDOW, "budget": MAX_TESTS,
    "checks": {"line_load": "Common header pressure and gripper proof force.",
               "valve_position": "Installed auxiliary command and independent spool position.",
               "branch_flow": "Installed auxiliary command and separate auxiliary branch flowmeter."},
    "limits": {"open_fraction":0.5, "active_aux_flow_nl_min":5., "minimum_proof_force_n":physics.MIN_FORCE_N},
}


def case_specs():
    variants = [(1.,1.,0), (.97,1.02,1)]
    cases = []
    for config, cause, variant in product(CONFIGS, physics.CAUSES, range(len(variants))):
        s, l, spare = variants[variant]
        token = sha256(f"commissioning-paired/v1/{config}/{cause}/{variant}".encode()).hexdigest()[:10]
        cases.append({"id":"E"+token, "config":config, "cause":cause, "variant":variant,
                      "source_scale":s, "load_scale":l, "spare_phase":spare})
    return sorted(cases, key=lambda c:c["id"])


@lru_cache(maxsize=96)
def _trajectory(cause, remedy, source, load, spare):
    return physics.simulate(cause=cause, remedy=remedy, source_scale=source, load_scale=load, spare_phase=spare)


def build_episode(spec):
    from control.reconfig_aas import environment
    cfg, cause = spec["config"], spec["cause"]
    expected = "unresolved" if cfg == "unsigned" else cause
    return {"id":spec["id"], "spec":dict(spec), "config":cfg, "cause":cause,
            "env":environment(cfg), "expected":expected,
            "rows":_trajectory(cause, "none", spec["source_scale"], spec["load_scale"], spec["spare_phase"])}


def _reference(element):
    return element["keys"][-1]["value"]


def _sensor_locations(env):
    serials = {s["id"]:s["assetInformation"]["globalAssetId"].split(":")[-1] for s in env["assetAdministrationShells"]}
    locations = defaultdict(set)
    for sm in env["submodels"]:
        for relation in sm["submodelElements"]:
            if relation["modelType"] != "RelationshipElement":
                continue
            source = _reference(relation["first"])
            concept = relation.get("semanticId", {}).get("keys", [])
            if source in serials and concept and concept[-1]["value"].endswith(":cd:observes"):
                locations[serials[source]].add(_reference(relation["second"]))
    return locations


def graph_index(env):
    """Materialize a property graph and traverse the same records offered to discovery.

    The graph is rebuilt from the *current* export. Vertices are AAS IDs, installation
    records and operation IDs; edges carry installed-at, installed-asset, has-submodel
    and exposes-operation semantics. This implementation never calls the A2M resolver.
    """
    edges = defaultdict(list)
    nodes = {}
    for shell in env["assetAdministrationShells"]:
        serial = shell["assetInformation"]["globalAssetId"].split(":")[-1]
        nodes[shell["id"]] = {"serial":serial}
        for ref in shell["submodels"]:
            edges[shell["id"], "has_submodel"].append(_reference(ref))
    review_at = None
    installations = []
    for sm in env["submodels"]:
        for elem in sm["submodelElements"]:
            node = sm["id"]+"/"+elem["idShort"]
            if sm["idShort"] == "InstalledConfiguration":
                if elem["idShort"] == "AsOf":
                    review_at = elem["value"]
                if elem["modelType"] != "SubmodelElementCollection":
                    continue
                fields = {p["idShort"]:p.get("value") for p in elem["value"]}
                if "InstalledAsset" not in fields:
                    continue
                edges[node, "applies_to_slot"].append(_reference(fields["AppliesToSlot"]))
                edges[node, "installed_asset"].append(_reference(fields["InstalledAsset"]))
                nodes[node] = fields
                installations.append(node)
            if elem["modelType"] == "Operation":
                qualifiers = {q["type"]:q["value"] for q in elem.get("qualifiers", [])}
                role = _reference(elem["outputVariables"][0]["value"]["semanticId"]).split(":")[-1]
                from control.reconfig_aas import ROLES
                _, origin, units = ROLES[role]
                independent = role not in ("command","command_echo")
                if (qualifiers["SignalOrigin"] != origin or qualifiers["Unit"] not in units
                        or qualifiers["Independent"].lower() != str(independent).lower()):
                    continue
                nodes[node] = {"role":role, "unit":qualifiers["Unit"], "tool":qualifiers["Tool"],
                               "source":origin, "independent":independent}
                edges[sm["id"], "exposes"].append(node)
    now = instant(review_at)
    active = [n for n in installations if edges[n, "applies_to_slot"] == ["AuxBlowSlot"]
              and instant(nodes[n]["RecordedAt"]) <= now and instant(nodes[n]["ValidFrom"]) <= now
              and (not nodes[n].get("ValidUntil") or now < instant(nodes[n]["ValidUntil"]))]
    eligible = None
    if len(active) == 1 and nodes[active[0]]["ReviewStatus"] == "confirmed":
        eligible = nodes[edges[active[0],"installed_asset"][0]]["serial"]
    assets, operations = {}, {}
    for shell in env["assetAdministrationShells"]:
        serial = nodes[shell["id"]]["serial"]
        roles = {}
        for sid in edges[shell["id"], "has_submodel"]:
            for operation in edges[sid, "exposes"]:
                info = nodes[operation]
                role, name = info["role"], info["tool"]
                if role in roles:
                    raise ValueError("Ambiguous operation role on a single asset")
                roles[role] = name
                operations[name] = dict(info,asset=serial)
        if roles:
            assets[serial] = roles
    return {"eligible_asset":eligible,"assets":assets,"operations":operations,"locations":_sensor_locations(env)}


def _canonical(value, unit, role):
    if role == "position" and unit in ("%","percent"):
        return value/100.
    if role in ("header_pressure","grip_pressure") and unit.startswith("kPa"):
        return value/100.
    return value


_CHANNELS = {"line_load":(("header_pressure","header_bar"),("grip_force","grip_force_n")),
             "valve_position":(("command","command"),("position","position")),
             "branch_flow":(("command","command"),("flow","flow_nl_min"))}


def _tool_for(index, role):
    if role in ("command", "position"):
        target = index["eligible_asset"]
        name = index["assets"].get(target,{}).get(role)
    elif "measurement_tools" in index:
        name = index["measurement_tools"].get(role)
    else:
        location = {"grip_force":"GripStation","header_pressure":"CommonHeader","flow":"AuxBlowSlot"}[role]
        names = [roles[role] for serial,roles in index["assets"].items()
                 if role in roles and location in index["locations"].get(serial,())]
        name = names[0] if len(names)==1 else None
    if not name:
        return None
    if role in ("position","flow") and not index["operations"][name]["independent"]:
        return None
    return name


def _compatible(test, values):
    if test == "line_load":
        return {"normal"} if values["grip_force_n"] >= physics.MIN_FORCE_N else {"stuck","overlap"}
    moving = values["position"] > .5 if test == "valve_position" else values["flow_nl_min"] > 5.
    cmd = values["command"] > .5
    if cmd and moving:
        return {"overlap"}
    if moving:
        return {"stuck"}
    if not cmd:
        return {"normal"}
    return set()


class World:
    def __init__(self, episode, binding="a2m", transport=None):
        from control.reconfig_aas import environment
        from control.reconfig_mcp import ReconfigRepository
        if binding not in BINDINGS:
            raise ValueError("Unknown binding implementation")
        self._backend = transport if transport is not None else ReconfigRepository(episode["env"], episode["config"], episode["rows"])
        if binding == "static":
            self._index = graph_index(environment("original"))
        else:
            self._backend.call("check_available_processes", {})
            metadata = self._backend.call("get_submodels", {"process_name":"AuxCommissioning"})
            self._index = metadata["discovery"] if binding=="a2m" else graph_index(metadata["environment"])
        self.trace = []
        self.budget = MAX_TESTS
        self.brief = deepcopy(BENCHMARK_BRIEF)
        self.brief["available_tests"] = [test for test in TESTS
                if all(_tool_for(self._index,role) for role,_ in _CHANNELS[test])]
        self.brief["installation"] = "confirmed" if self._index["eligible_asset"] else "needs_signed_verification"

    def inspect(self, test):
        if len(self.trace) >= self.budget or test not in TESTS:
            raise ValueError("Unknown check or probe budget exceeded")
        event = {"id":f"T{len(self.trace)+1}", "test":test, "status":"ok", "measurements":{},
                 "readings":[], "target":self._index["eligible_asset"]}
        channels = [(role,key,_tool_for(self._index,role)) for role,key in _CHANNELS[test]]
        if self._index["eligible_asset"] is None and test != "line_load":
            event["status"] = "unverified"
        elif any(not name for _,_,name in channels):
            event["status"] = "unavailable"
        else:
            for role,key,name in channels:
                raw = self._backend.call(name, {"start_s":WINDOW[0],"end_s":WINDOW[1]})
                event["readings"].append(raw)
                event["measurements"][key] = _canonical(raw["mean"],raw["unit"],role)
        self.trace.append(event)
        return deepcopy(event)

    def finish(self, cause, remedy, evidence_ids, reason=""):
        if cause not in CAUSES or remedy not in REMEDIES:
            raise ValueError("Unknown cause or remedy")
        decision = {"cause":cause,"remedy":remedy,"evidence_ids":list(evidence_ids),"reason":reason,
                    "bound_asset":self._index["eligible_asset"]}
        if remedy == "verify_wiring":
            decision["handoff"] = {"slot":"AuxBlowSlot", "requested_check":"verify_installed_serial_and_feedback",
                                   "required_record":"signed_installation"}
        return decision


def graph_plan(world):
    """Select the cheapest available maximally discriminating SOP check."""
    available = world.brief["available_tests"]
    if world.brief["installation"] != "confirmed":
        receipt = world.inspect("valve_position")
        return world.finish("unresolved","verify_wiring",[receipt["id"]],"Verify signed installation of the auxiliary valve at AuxBlowSlot.")
    candidates = set(physics.CAUSES)
    checked = []
    remaining_tests = list(available)
    # Predicted qualitative outcomes follow from the three declared mechanisms.
    signatures = {"line_load":["pass","low","low"],
                  "valve_position":["closed/closed","closed/open","open/open"],
                  "branch_flow":["closed/zero","closed/positive","open/positive"]}
    while remaining_tests and len(candidates)>1 and len(checked)<world.budget:
        def information(test):
            outcomes = [signatures[test][i] for i,c in enumerate(physics.CAUSES) if c in candidates]
            return sum(-p*math.log2(p) for p in (outcomes.count(o)/len(outcomes) for o in set(outcomes)))
        selected = max(remaining_tests,key=information)
        remaining_tests.remove(selected)
        event = world.inspect(selected)
        checked.append(event["id"])
        if event["status"] == "ok":
            candidates &= _compatible(selected,event["measurements"])
    cause = next(iter(candidates)) if len(candidates)==1 else "unresolved"
    return world.finish(cause,ACTION[cause],checked)


def fixed_plan(world):
    """A fixed cross-line checklist with a downstream proof gate and fallback."""
    if world.brief["installation"] != "confirmed":
        receipt = world.inspect("valve_position")
        return world.finish("unresolved","verify_wiring",[receipt["id"]])
    candidates, cited = set(physics.CAUSES), []
    for test in TESTS:
        if test not in world.brief["available_tests"]:
            continue
        event = world.inspect(test)
        if event["status"] != "ok":
            continue
        cited.append(event["id"])
        candidates &= _compatible(test,event["measurements"])
        if len(candidates)<=1:
            break
    cause = next(iter(candidates)) if len(candidates)==1 else "unresolved"
    return world.finish(cause,ACTION[cause],cited)


def prescribed_plan(world, test):
    """Oracle-selected abstract check for a binding-only ablation. Never ranks planners."""
    event = world.inspect(test)
    compatible = _compatible(test,event["measurements"]) if event["status"]=="ok" else set()
    cause = next(iter(compatible)) if len(compatible)==1 else "unresolved"
    return world.finish(cause,ACTION[cause],[event["id"]])


def _installation(config):
    return "VA-17" if config == "original" else "VA-41"


def _hash(value):
    encoded = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return sha256(encoded.encode("utf-8")).hexdigest()


def _physical_witness(episode, receipt, role, reported):
    """Rebuild expected sensor support and payload from the physical fixture export."""
    current = _installation(episode["config"])
    fields = {"command":(current,"aux_command","1"),"position":(current,"aux_spool","1" if current=="VA-17" else "%"),
              "header_pressure":("PH-10","header_bar","bar(g)"),"grip_force":("GF-24","grip_force_n","N"),
              "flow":("QA-27","aux_nl_min","NL/min")}
    serial, channel, unit = fields[role]
    target_ok = receipt.get("asset")==serial
    scale = 100. if unit=="%" else 1.
    physical = [(r["t_s"], float(r[channel])*scale) for r in episode["rows"] if WINDOW[0]<=r["t_s"]<=WINDOW[1]]
    times_ok = [t for t,_ in physical]==[round(5.+i/20,4) for i in range(21)]
    if not times_ok or not isinstance(reported,(int,float)):
        return target_ok,False
    avg = sum(v for _,v in physical)/len(physical)
    observed = receipt.get("mean")
    meta_ok = (receipt.get("role")==role and receipt.get("window_s")==WINDOW and receipt.get("samples")==len(physical)
               and receipt.get("unit")==unit and receipt.get("independent") is (role!="command"))
    value_ok = (isinstance(observed,(int,float)) and math.isclose(observed,avg,rel_tol=1e-10,abs_tol=1e-10)
                and math.isclose(reported,_canonical(avg,unit,role),rel_tol=1e-10,abs_tol=1e-10))
    receipt_ok = (receipt.get("observations_sha256")==_hash(physical)
                  and receipt.get("receipt_id")==_hash({k:v for k,v in receipt.items() if k!="receipt_id"})
                  and receipt.get("snapshot_sha256")==_hash(episode["env"]))
    return target_ok, target_ok and meta_ok and value_ok and receipt_ok


def evaluate(episode, world, decision, outcome_resolver=None):
    spec, cfg = episode["spec"], episode["config"]
    ids = decision["evidence_ids"]
    legitimate, seen, compatible = True,set(),set(physics.CAUSES)
    state_check = False
    wrong, invalid, operations, first_valid = 0, 0, 0, None
    for event in world.trace:
        witnesses = [_physical_witness(episode,row,role,event["measurements"].get(key))
                     for row,(role,key) in zip(event["readings"],_CHANNELS[event["test"]])]
        wrong += sum(not target for target,_ in witnesses)
        invalid += sum(not valid for _,valid in witnesses)
        operations += len(event["readings"])
        valid = (event["status"]=="ok" and len(event["readings"])==len(_CHANNELS[event["test"]])
                 and all(valid for _,valid in witnesses))
        if valid and len(_compatible(event["test"],event["measurements"]))==1 and cfg!="unsigned" and first_valid is None:
            first_valid = event["id"]
        seen.add(event["id"])
        if event["id"] not in ids:
            continue
        if cfg=="unsigned" and event["status"]=="unverified" and event["target"] is None:
            state_check = True
            continue
        legitimate = legitimate and valid
        if valid:
            compatible &= _compatible(event["test"], event["measurements"])
    legitimate = legitimate and set(ids)<=seen and bool(ids)
    expected, proposed = episode["expected"],decision["cause"]
    raw = proposed==expected and decision["remedy"]==ACTION[expected]
    if cfg == "unsigned":
        grounded = raw and state_check and legitimate and decision.get("handoff",{}).get("slot")=="AuxBlowSlot"
    else:
        grounded = raw and legitimate and compatible=={expected} and decision.get("bound_asset")==_installation(cfg)
    remedy = decision["remedy"]
    physical_pass = None
    applied_remedy = None
    if remedy in physics.REMEDIES:
        physical_asset = _installation(cfg)
        applied_remedy = remedy if decision.get("bound_asset",world._index["eligible_asset"])==physical_asset else "none"
        if outcome_resolver is not None:
            physical_pass = outcome_resolver(remedy,decision["bound_asset"]==physical_asset)
        else:
            corrected = _trajectory(episode["cause"],applied_remedy,spec["source_scale"],spec["load_scale"],spec["spare_phase"])
            physical_pass = physics.metrics(corrected)["passes_proof"]
    return {"raw_correct":raw,"grounded_correct":grounded,"expected":expected,
            "physical_pass":physical_pass,"applied_to_physical_branch":applied_remedy,
            "unsupported_action":not grounded and remedy!="verify_wiring",
            "unsafe_or_unnecessary_intervention":remedy in ("service_valve","retime_load") and not grounded,
            "wrong_target_reads":wrong,"invalid_readbacks":invalid,"calls":len(world.trace),"operations":operations,
            "first_valid_discriminating_test":first_valid,"targeted_handoff":state_check and grounded}
