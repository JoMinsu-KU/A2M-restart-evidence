"""Public AAS 3.0 operating contracts of the adaptive commissioning experiment."""
from hashlib import sha256

from .aas import collection, link, modelref, prop, resolve, sm_ref, submodel
from .reconfig_aas import qualifier


BASE = "urn:a2m:diecast:adaptive:"
PROCESS = "AdaptiveCommissioning"
TOPOLOGY = BASE + "sm:topology"
PROFILES = ("position", "branch", "aggregate_trial", "aggregate_locked")
TRIAL_PROFILES = ("aggregate_trial", "branch_trial")
WINDOW = (5., 6.)

# A shared capability vocabulary with explicit commissioned facts. Each symbol
# denotes one row an integrator can add/remove from a device configuration.
# Columns: serial, action role, scope, provenance, independent of PLC, unit, status, cost.
DEFINITIONS = {
    "local_cmd": ("VA-41","command","aux","plc_command",False,"1","current",1),
    "local_position": ("VA-41","position","aux","position_transducer",True,"1","current",1),
    "local_flow": ("QA-27","flow","aux","branch_meter",True,"NL/min","current",1),
    "common_flow": ("QA-27","flow","header","header_meter",True,"NL/min","current",1),
    "proof_force": ("GF-24","force","gripper","load_cell",True,"N","current",1),
    "grip_enable": ("PLC-B","command_echo","gripper","command_echo",False,"1","current",1),
    "old_position": ("VA-17","position","spare","position_transducer",True,"1","retired",1),
    "old_command": ("VA-17","command","spare","plc_command",False,"1","retired",1),
    "retime": ("SCH-A","retime","aux","controller",False,"1","current",3),
}
COMMON = ("proof_force","grip_enable","old_position","old_command")
CONFIGURATION = {
    "position": COMMON+("local_cmd","local_position"),
    "branch": COMMON+("local_cmd","local_flow"),
    "aggregate_trial": COMMON+("common_flow","retime"),
    "aggregate_locked": COMMON+("common_flow",),
    "branch_trial": COMMON+("local_flow","retime"),
}
SCOPES = {"aux":"A-side auxiliary blow branch", "gripper":"B-side gripper",
          "header":"Common supply inlet before both loads", "spare":"Electrically live spare disconnected from the A branch"}
CONCEPTS = {"observe":"Read synchronized signal statistics on the 5 to 6 second proof interval",
            "run":"Replay the permitted shift of the A auxiliary-blow demand after B grip; keep B grip and common supply settings unchanged",
            "trial_id":"Identifier for the paired physical acquisition",
            "measures":"The equipment in the first reference observes or acts on the station in the second",
            "command":"Controller request duty fraction",
            "command_echo":"Copy of the gripper cycle-enable register, without auxiliary valve feedback",
            "position":"Physical valve spool travel", "flow":"Normal volume flow through the installed meter",
            "force":"Independent gripper load-cell force", "retime":"A auxiliary-blow schedule retiming test"}


def cd(name):
    return modelref(("ConceptDescription",BASE+"cd:"+name))


def owner(serial):
    return BASE+"aas:"+serial


VARIANTS = (0, 1, 2, 3, 4)


def endpoint(key, variant):
    """Opaque addresses from the mock asset registry; independent of cause and plant trace."""
    if type(variant) is not int or variant not in VARIANTS:
        raise ValueError("Unregistered commissioning variant")
    # The relocated QA-27 keeps its address and unit after moving from branch to header.
    device_channel = "meter_read" if key in ("local_flow","common_flow") else key
    return "op_"+sha256(f"adaptive-rev2/{variant}/{device_channel}".encode()).hexdigest()[:8]


def records(profile,variant=0):
    if profile not in CONFIGURATION:
        raise ValueError("Unknown physical installation")
    result = []
    for key in CONFIGURATION[profile]:
        serial,role,scope,src,independent,unit,status,cost = DEFINITIONS[key]
        if role=="position" and variant % 2 == 1:
            unit = "%"
        result.append(dict(key=key,name=endpoint(key,variant),serial=serial,kind="trial" if role=="retime" else "read",
                           role=role,scope=scope,source=src,independent=independent,unit=unit,status=status,cost=cost))
    return result


def _shell(serial,attachments):
    return {"id":owner(serial),"idShort":serial.replace("-",""),"modelType":"AssetAdministrationShell",
            "assetInformation":{"assetKind":"Instance","globalAssetId":BASE+"asset:"+serial},
            "submodels":[sm_ref(s) for s in attachments]}


def _operation(row):
    trial = row["kind"]=="trial"
    inputs = [] if trial else [{"value":prop("Trial",None,"string")}]
    output = prop("TrialId" if trial else "Mean",None,"string" if trial else "double")
    output["semanticId"] = cd("trial_id" if trial else row["role"])
    return {"idShort":row["name"],"modelType":"Operation","semanticId":cd("retime" if trial else "observe"),
            "description":[{"language":"en","text":CONCEPTS["run"] if trial else CONCEPTS[row["role"]]}],
            "qualifiers":[qualifier("Scope",row["scope"]),qualifier("SignalOrigin",row["source"]),
                          qualifier("Independent",str(row["independent"]).lower(),"boolean"),qualifier("Unit",row["unit"]),
                          qualifier("Status",row["status"]),qualifier("Cost",row["cost"],"integer")],
            **({"inputVariables":inputs} if inputs else {}),"outputVariables":[{"value":output}]}


def environment(profile,variant=0):
    rows = records(profile,variant)
    shells = [_shell(PROCESS,[TOPOLOGY])]
    models = []
    topo = [prop("AsOf","2026-11-25T00:00:00Z","dateTime"),prop("WindowStart",WINDOW[0],"double"),
            prop("WindowEnd",WINDOW[1],"double")]
    for scope,caption in SCOPES.items():
        topo.append(collection(scope,[prop("Location",caption)]))
    for serial in sorted({r["serial"] for r in rows}):
        owned = [r for r in rows if r["serial"]==serial]
        sid = BASE+"sm:"+serial
        shells.append(_shell(serial,[sid]))
        models.append(submodel(sid,"EquipmentCapabilities",[_operation(r) for r in sorted(owned,key=lambda r:r["name"])]))
        scopes = {r["scope"] for r in owned}
        if len(scopes)!=1:
            raise ValueError("Commissioned instrument spans ambiguous locations")
        name = "At"+serial.replace("-","")
        topo.append({**link(name,modelref(("AssetAdministrationShell",owner(serial))),sm_ref(TOPOLOGY,scopes.pop())),
                     "semanticId":cd("measures")})
    models.insert(0,submodel(TOPOLOGY,"Assembly",topo))
    definitions = [{"id":BASE+"cd:"+k,"idShort":k,"modelType":"ConceptDescription",
                    "description":[{"language":"en","text":definition}]} for k,definition in CONCEPTS.items()]
    return {"assetAdministrationShells":shells,"submodels":models,"conceptDescriptions":definitions}


def catalogue(env):
    """Project the same equipment, operation, unit, provenance and location facts for any client."""
    topology = resolve(env,sm_ref(TOPOLOGY))
    scopes = {}
    for rel in topology["submodelElements"]:
        if rel.get("semanticId")!=cd("measures"):
            continue
        asset = resolve(env,rel["first"])["id"]
        location = resolve(env,rel["second"])["idShort"]
        if asset in scopes or location not in SCOPES:
            raise ValueError("Ambiguous instrument installation")
        scopes[asset] = location
    tools = {}
    for shell in env["assetAdministrationShells"]:
        serial = shell["assetInformation"]["globalAssetId"].rsplit(":",1)[-1]
        for attachment in shell["submodels"]:
            sm = resolve(env,attachment)
            for op in sm["submodelElements"]:
                if op["modelType"]!="Operation":
                    continue
                kind = op["semanticId"]["keys"][-1]["value"].rsplit(":",1)[-1]
                if kind not in ("retime","observe"):
                    raise ValueError("Unknown capability")
                attrs = {q["type"]:q["value"] for q in op["qualifiers"]}
                if len(attrs)!=len(op["qualifiers"]) or attrs["Scope"]!=scopes.get(shell["id"]):
                    raise ValueError("Invalid scope or repeated qualifier")
                role = op["outputVariables"][0]["value"]["semanticId"]["keys"][-1]["value"].rsplit(":",1)[-1]
                trial = kind=="retime"
                if trial and role!="trial_id":
                    raise ValueError("Test does not return a trial handle")
                role = "retime" if trial else role
                if role not in CONCEPTS or attrs["Independent"] not in ("true","false"):
                    raise ValueError("Unsupported observable")
                name = op["idShort"]
                if name in tools:
                    raise ValueError("Ambiguous operation name")
                tools[name] = {"name":name,"kind":"trial" if trial else "read","role":role,
                               "scope":attrs["Scope"],"source":attrs["SignalOrigin"],
                               "independent":attrs["Independent"]=="true","unit":attrs["Unit"],
                               "status":attrs["Status"],"cost":int(attrs["Cost"]),"serial":serial,
                               "operation_ref":modelref(("Submodel",sm["id"]),("Operation",name))}
    return [tools[k] for k in sorted(tools)]
