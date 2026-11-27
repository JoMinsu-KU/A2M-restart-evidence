"""Save chosen A2M inspection actions by role and execute them against a fresh registry."""
from .adapt_agent import AgentClient, selector


def save_procedure(catalog,trace):
    operations = {r["name"]:r for r in catalog["operations"]}
    plan = []
    for entry in trace:
        args = entry["arguments"]
        op = operations[args["operation"]]
        record = {"action":entry["name"],"capability":selector(op)}
        if entry["name"]=="run_trial":
            record["result_handle"]=entry["result"]["trial"]
        else:
            record["phase"]=args["trial"]
        plan.append(record)
    return plan


def execute_procedure(plan,send,catalog):
    """Replay a single recorded path only; an unavailable capability requires a new plan."""
    client = AgentClient("a2m_gpt",send,catalog)
    phases = {"baseline":"baseline"}
    actions = []
    for step in plan:
        args = {"operation":step["capability"]}
        if step["action"]=="read_signal":
            if step["phase"] not in phases:
                return False,actions,client.physical
            args["trial"] = phases[step["phase"]]
        result = client.call(step["action"],args)
        if not result.get("receipt_id"):
            actions.append({"intent":step["capability"],"error":result.get("error","unbound phase")})
            return False,actions,client.physical
        if step["action"]=="run_trial":
            phases[step["result_handle"]]=result["trial"]
        actions.append({"intent":step["capability"],"address":result["operation"],"receipt":result["receipt_id"]})
    return bool(actions),actions,client.physical
