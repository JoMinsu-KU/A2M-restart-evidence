"""Select tests from an AAS property graph and a finite causal model of the stand."""
from dataclasses import dataclass
from functools import lru_cache


HYPOTHESES = ("normal", "stuck", "overlap")
BUDGET = 8
CHECK = "independent_aux_measurement"
# Approximate dynamics in the study's commissioning envelope. The values are public.
# Columns correspond to HYPOTHESES. Simultaneous pressure/flow loss cannot alone
# attribute the increased load to the auxiliary branch.
SIGNATURES = {"force":("pass","weak","weak"), "force_after":("pass","weak","pass"),
              "command":("closed","closed","open"), "position":("off","on","on"),
              "branch":("off","on","on"), "branch_after":("off","on","off"), "common":("sample","sample","sample"),
              "common_after":("no_change","no_change","drop"), "retime":("ran","ran","ran")}


def _tail(ref):
    return ref["keys"][-1]["value"].rsplit(":",1)[-1]


def graph_catalogue(env):
    """Join shell→submodel→native operation with the signal's semantic type.

    The policy reads the raw environment, independently of the A2M resolver.
    """
    models = {s["id"]:s for s in env["submodels"]}
    ops = {}
    measured_at = {}
    for sm in models.values():
        for rel in sm["submodelElements"]:
            if rel["modelType"]=="RelationshipElement" and _tail(rel["semanticId"])=="measures":
                target = rel["first"]["keys"][-1]["value"]
                if target in measured_at:
                    raise ValueError("Ambiguous measurement-scope edge")
                measured_at[target] = rel["second"]["keys"][-1]["value"]
    for shell in env["assetAdministrationShells"]:
        serial = shell["assetInformation"]["globalAssetId"].rsplit(":",1)[-1]
        for ref in shell["submodels"]:
            sm = models[ref["keys"][-1]["value"]]
            for op in sm["submodelElements"]:
                if op["modelType"]!="Operation":
                    continue
                q = {v["type"]:v["value"] for v in op.get("qualifiers",[])}
                if measured_at.get(shell["id"])!=q["Scope"] or len(q)!=len(op["qualifiers"]):
                    raise ValueError("Inconsistent physical scope on capability")
                role = _tail(op["outputVariables"][0]["value"]["semanticId"])
                kind = _tail(op["semanticId"])
                name = op["idShort"]
                if name in ops:
                    raise ValueError("Duplicate operation in graph")
                ops[name] = {"name":name,"role":"retime" if kind=="retime" else role,
                             "kind":"trial" if kind=="retime" else "read","scope":q["Scope"],
                             "source":q["SignalOrigin"],"status":q["Status"],
                             "independent":q["Independent"].lower()=="true","unit":q["Unit"],
                             "cost":int(q["Cost"]),"serial":serial}
    return ops


@dataclass(frozen=True)
class Step:
    fact: str
    endpoint: str
    phase: str
    cost: int


def feasible_steps(ops):
    steps = []
    retiming = any(r["kind"] == "trial" and r["status"] == "current" for r in ops.values())
    for name,op in sorted(ops.items()):
        if op["status"]!="current":
            continue
        role,scope,independent = op["role"],op["scope"],op["independent"]
        if role=="retime" and op["kind"]=="trial":
            steps.append(Step("retime",name,"test",op["cost"]))
        elif role=="command" and scope=="aux" and op["source"]=="plc_command":
            steps.append(Step("command",name,"baseline",op["cost"]))
        elif independent:
            fact = {("force","gripper"):"force",("flow","header"):"common",
                    ("flow","aux"):"branch",("position","aux"):"position"}.get((role,scope))
            if fact:
                steps.append(Step(fact,name,"baseline",op["cost"]))
                if fact in ("force","common") or (fact == "branch" and retiming):
                    steps.append(Step(fact+"_after",name,"R1",op["cost"]))
    return tuple(steps)


def warranted(facts, *, require_force_for_normal=False):
    """Public completion requirements for a virtual causal diagnosis."""
    direct = {facts[f] for f in ("position","branch") if f in facts}
    results = set()
    if facts.get("force")=="pass":
        results.add("normal")
    if "command" in facts and direct:
        if direct=={"off"} and facts["command"]=="closed" and not require_force_for_normal:
            results.add("normal")
        elif direct=={"on"}:
            results.add("overlap" if facts["command"]=="open" else "stuck")
    if facts.get("retime")=="ran" and facts.get("force")=="weak":
        if facts.get("force_after")=="pass" or facts.get("common_after")=="drop":
            results.add("overlap")
        if facts.get("force_after")=="weak" or facts.get("common_after")=="no_change":
            results.add("stuck")
        if facts.get("branch") == "on" and facts.get("branch_after"):
            results.add("stuck" if facts["branch_after"] == "on" else "overlap")
    return next(iter(results)) if len(results)==1 else None


def allowed(step,facts):
    if step.fact in facts:
        return False
    if step.phase=="R1" and "retime" not in facts:
        return False
    # An experiment comparing a common measurement needs its own pre-intervention observation.
    return step.fact not in ("common_after", "branch_after") or step.fact.removesuffix("_after") in facts


def best_step(steps,observed,budget,*,require_force_for_normal=False):
    """Solve the small contingent plan by exhaustive expected observation cost.

    A wrong or unsupported terminal diagnosis is forbidden. The 40-unit unresolved
    penalty prioritizes an available discriminator and exceeds the 8-attempt horizon.
    """
    @lru_cache(None)
    def solve(items,left):
        facts = dict(items)
        if warranted(facts, require_force_for_normal=require_force_for_normal):
            return 0.,None
        plausible = [i for i in range(3) if all(SIGNATURES[k][i]==v for k,v in items)]
        if not plausible or not left:
            return 40.,None
        best=(40.,None)
        for step in steps:
            if not allowed(step,facts):
                continue
            outcomes = [SIGNATURES[step.fact][i] for i in plausible]
            expected_cost = step.cost
            for observation in sorted(set(outcomes)):
                child = tuple(sorted((*items,(step.fact,observation))))
                expected_cost += outcomes.count(observation)/len(outcomes)*solve(child,left-1)[0]
            # Tie-break by expected partition size, then physical observation before
            # a command log, then semantic fact. No endpoint label determines procedure.
            tie=(len(set(outcomes)),step.fact not in ("retime","command"),step.fact)
            if expected_cost<best[0]-1e-7 or (best[1] and abs(expected_cost-best[0])<1e-7 and tie>best[2]):
                best=(expected_cost,step,tie)
        return best[:2]
    return solve(tuple(sorted(observed.items())),budget)


def observe_fact(step,result,ops,raw):
    fact = step.fact
    if fact=="retime":
        return "ran"
    value = result["mean"]
    if fact.startswith("force"):
        return "pass" if result["min"]>=100. else "weak"
    if fact=="command":
        return "open" if value>=.5 else "closed"
    if fact=="position":
        cutoff = 50 if ops[step.endpoint]["unit"] in ("%","percent") else .5
        return "on" if value>=cutoff else "off"
    if fact in ("branch", "branch_after"):
        return "on" if value>5. else "off"
    if fact=="common":
        return "sample"
    delta = raw["common"]["mean"]-value
    return "drop" if delta>=10. else ("no_change" if abs(delta)<=2. else "indeterminate")


def issue(step,send,trial):
    if step.fact=="retime":
        name,args="run_trial",{"operation":step.endpoint}
    else:
        name,args="read_signal",{"operation":step.endpoint,"trial":trial if step.phase=="R1" else "baseline"}
    return send(name,args)


def conclusion(facts,ids,*,require_force_for_normal=False):
    cause = warranted(facts, require_force_for_normal=require_force_for_normal) or "unresolved"
    return {"cause":cause,"evidence_ids":list(ids),"check_code":CHECK if cause=="unresolved" else "",
            "requested_check":"Install an independently observed flowmeter at the active auxiliary branch and confirm its command during the B hold." if cause=="unresolved" else ""}


def kg_plan(send,env,budget=BUDGET,*,require_force_for_normal=False):
    ops = graph_catalogue(env)
    steps = feasible_steps(ops)
    facts,raw,ids,choices = {},{},[],[]
    trial = None
    for attempt in range(budget):
        risk,step = best_step(steps,facts,budget-attempt,require_force_for_normal=require_force_for_normal)
        if step is None:
            break
        response = issue(step,send,trial)
        if step.fact=="retime":
            trial=response["trial"]
        facts[step.fact] = observe_fact(step,response,ops,raw)
        raw[step.fact] = response
        ids.append(response["receipt_id"])
        choices.append({"test":step.fact,"endpoint":step.endpoint,"phase":step.phase,
                        "public_observation":facts[step.fact],"expected_remaining_cost":round(risk,4)})
    return {**conclusion(facts,ids,require_force_for_normal=require_force_for_normal),"choices":choices}


def score_trial(spec,env,trace,decision,baseline,retimed=None):
    from .adapt_scoring import assess
    return assess(spec,env,trace,decision,baseline,retimed)
