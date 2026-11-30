"""Run the paired active-diagnosis factorial and replay representative traces on native MCP."""
import argparse
import json
from collections import defaultdict
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from control.reconfig_aas import discover, environment
from control.reconfig_benchmark import (BINDINGS, CONFIGS, World, build_episode, case_specs,
                                        evaluate, fixed_plan, graph_plan, prescribed_plan)
from control.reconfig_mcp import ReconfigTransport, digest


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    tmp.replace(path)


def prescribed_test(config):
    return "branch_flow" if config=="replacement_without_position" else "valve_position"


def run_one(episode, binding, planner, transport=None, outcome_resolver=None):
    world = World(episode, binding, transport)
    if planner=="prescribed":
        decision = prescribed_plan(world, prescribed_test(episode["config"]))
    else:
        decision = {"information_gain":graph_plan,"fixed_checklist":fixed_plan}[planner](world)
    return {"episode":episode["id"],"binding":binding,"planner":planner,"trace":world.trace,
            "decision":decision,"score":evaluate(episode,world,decision,outcome_resolver=outcome_resolver)}


def aggregate(rows):
    result = []
    groups = defaultdict(list)
    for row in rows:
        groups[row["binding"],row["planner"]].append(row["score"])
    for (binding,planner), scores in groups.items():
        totals = {key:sum(s[key] for s in scores) for key in ("raw_correct","grounded_correct","wrong_target_reads",
                  "invalid_readbacks","operations","calls","targeted_handoff","unsafe_or_unnecessary_intervention")}
        trials = [s for s in scores if s["expected"] in ("stuck","overlap")]
        totals["restored_signed_faults"] = sum(s["physical_pass"] is True for s in trials)
        totals["signed_faults"] = len(trials)
        result.append({"binding":binding,"planner":planner,"cases":len(scores),**totals})
    return result


def manual_map_delta():
    """Count changed entries in ONE normalized frozen SOP binding, not coding labor."""
    def canonical_mapping(cfg):
        meta = discover(environment(cfg))
        serial = meta["eligible_asset"]
        local = meta["assets"].get(serial,{})
        position = local.get("position")
        return {"installed_serial":serial,"command_tool":local.get("command"),"position_tool":position,
                "position_unit":meta["operations"][position]["unit"] if position else None,
                "flow_tool":meta["measurement_tools"].get("flow")}
    original = canonical_mapping("original")
    return {cfg:{k:{"original":original[k],"now":v} for k,v in canonical_mapping(cfg).items() if v!=original[k]}
            for cfg in CONFIGS}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT/"evidence"/"reconfiguration"/"benchmark")
    parser.add_argument("--skip-transport", action="store_true")
    args = parser.parse_args()
    specs = case_specs()
    rows = [run_one(ep,binding,planner) for spec in specs for ep in [build_episode(spec)]
            for binding in BINDINGS for planner in ("information_gain","fixed_checklist","prescribed")]
    summary = aggregate(rows)
    save(args.out/"cases.json", {"design":"4 configurations x 3 fault mechanisms x 2 parameter/spare phases; paired, deterministic",
         "expected_by_design":"unsigned: targeted verification; otherwise physical diagnosis and remedy",
         "probe_cost":"calls = abstract checks attempted; operations = returned physical observation receipts",
         "prescribed":"oracle fixes the abstract check only; diagnosis and grounding still use returned observations",
         "transport":"in-process service endpoint; native OS-pipe replay logged separately",
         "cases":specs})
    save(args.out/"comparison.json", {"summary":summary, "normalized_binding_changes":manual_map_delta(),
         "mapping_metric":"Changed fields in one normalized declaration; does not measure development time. Both dynamic architectures consume the same updated AAS.",
         "rows":rows})
    if not args.skip_transport:
        native = []
        lookup = {(r["episode"],r["binding"],r["planner"]):r for r in rows}
        for config in CONFIGS:
            path = ROOT/"evidence"/"reconfiguration"/"aas"/f"{config}.json"
            if json.loads(path.read_bytes())!=environment(config):
                raise ValueError("Saved public asset snapshot differs from its generator")
            for cause in ("normal","stuck","overlap"):
                ep = build_episode(next(s for s in specs if s["config"]==config and s["cause"]==cause and s["variant"]==0))
                with ReconfigTransport(path,config,ep["rows"]) as transport:
                    run = run_one(ep,"a2m","information_gain",transport)
                    prior = lookup[ep["id"],"a2m","information_gain"]
                    if run!=prior:
                        raise ValueError(f"Transport/in-process discrepancy for {ep['id']}")
                    native.append({"episode":ep["id"],"config":config,"cause":cause,"score":run["score"],
                                   "matches_in_process":True,"trace_sha256":digest(run["trace"]),
                                   "messages":transport.receipts})
        save(args.out/"native-replay.json",native)
    print(json.dumps(summary,indent=2))


if __name__=="__main__":
    main()
