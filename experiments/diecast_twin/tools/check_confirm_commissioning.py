"""Replay the previous and patched SOP on the held-out branch-meter configuration."""
import sys
from itertools import product
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from control.adapt_contract import environment
from control.adapt_planners import feasible_steps, graph_catalogue
from control.confirm_trial import BenchTransport, EVIDENCE, assess_result, expected_disposition
from tools.build_adapt_aas import patch, table
from tools.compare_adapt import apply_edits, edits_between, make_sop, scripted
from tools.compare_meters import save_json


def check():
    """Count applied modifications without inferring person-hours."""
    variants = []
    for variant in (2, 3, 4):
        before = environment("branch", variant)
        after = environment("branch_trial", variant)
        previous = make_sop(("force", "branch", "command"), feasible_steps(graph_catalogue(before)))
        proposed = make_sop(("force", "retime", "force_after"), feasible_steps(graph_catalogue(after)))
        edits = edits_between(previous, proposed)
        revised = apply_edits(previous, edits)
        old_operations, old_io = table("branch", variant)
        new_operations, new_io = table("branch_trial", variant)
        result = {
            "variant": variant, "original_sop": previous, "revised_sop": revised, "sop_rows": edits,
            "aas_changes": patch(old_operations, new_operations),
            "io_changes": patch(old_io, new_io),
            "episodes": [],
        }
        arms = (("new_plant_previous_sop", "branch_trial", previous),
                ("new_plant_revised_sop", "branch_trial", revised),
                ("previous_plant_previous_sop", "branch", previous))
        for (method, profile, plan), cause in product(arms, ("normal", "stuck", "overlap")):
            spec = {"profile": profile, "cause": cause, "variant": variant, "history": "source"}
            transport = BenchTransport(spec)
            with transport.client:
                env = transport.call("get_aas", {})
                decision = scripted(transport.call, env, plan)
            row = {
                "spec": spec, "decision": decision, "disposition": expected_disposition(decision["cause"]),
                "physical_trace": transport.physical, "history_trace": [], "rpc": transport.receipts, "attempts": [],
            }
            result["episodes"].append({
                "method": method, "cause": cause, "physical": assess_result(row)["physical"],
                "decision": decision, "trace": transport.physical,
            })
        variants.append(result)
    rows = [row for variant in variants for row in variant["episodes"]]
    totals = {
        method: sum(row["method"] == method and row["physical"]["grounded_correct"] for row in rows)
        for method in dict.fromkeys(row["method"] for row in rows)
    }
    if totals != {"new_plant_previous_sop": 3, "new_plant_revised_sop": 9, "previous_plant_previous_sop": 9}:
        raise ValueError(f"Unexpected commissioning replay results: {totals}")
    output = {
        "scope": "Branch meter retained, A coil-command read removed, virtual retiming enabled; same addresses otherwise.",
        "unit": "One rank-ordered SOP row or one device registration entry. No human duration was measured.",
        "totals": totals, "variants": variants,
    }
    save_json(EVIDENCE / "commissioning-changes.json", output)
    print(totals)


if __name__ == "__main__":
    check()
