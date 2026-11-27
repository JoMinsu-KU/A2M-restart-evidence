"""Offline reconstruction of archived autonomous choices, interface checks and paired effects."""
import argparse
from collections import Counter, defaultdict
from copy import deepcopy
import csv
import gzip
from hashlib import sha256
import json
from pathlib import Path
import zipfile

import numpy as np
from jsonschema import Draft202012Validator

HERE = Path(__file__).resolve().parent
END = ["resume", "reject", "handoff"]
ARMS = ["R0", "R1", "R2", "R3"]


def digest(obj):
    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return sha256(raw).hexdigest()


def write_json(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def write_csv(path, rows):
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)


class Archive:
    def __init__(self, root):
        self.root = root
        self.hashes = {}
        self.zip = zipfile.ZipFile(root) if root.is_file() else None

    def grab(self, path):
        path = Path(path)
        raw = self.zip.read("A2M_DI/" + path.as_posix()) if self.zip else (self.root / path).read_bytes()
        self.hashes[path.as_posix()] = sha256(raw).hexdigest()
        return raw

    def obj(self, path):
        raw = self.grab(path)
        return json.loads(gzip.decompress(raw) if str(path).endswith(".gz") else raw)

    def lines(self, path):
        return [json.loads(line) for line in self.grab(path).splitlines()]

    def episode(self, j):
        rel = Path("live") / j["split"] / j["experiment"] / j["policy"] / j["model"] / (j["run"] + ".json.gz")
        ep = self.obj(rel)
        assert ep["job"] == j and ep["status"] == "completed" and len(ep["attempts"]) == 1
        turn = "fork" if j["fork"] else "0"
        rel_provider = Path("responses") / j["split"] / j["run"] / (turn + ".json.gz")
        cache = self.obj(rel_provider)
        result = ep["attempts"][0]
        assert cache["result"] == result
        req = result["request"]
        schema = req["response_format"]["json_schema"]["schema"]
        seed = int(digest([j["base"], j["variant"], j["model"], j["repeat"], "rescue" if j["fork"] else 0])[:8],16)
        assert req["seed"] == seed % 2147483647
        assert cache["hash"] == digest([j["model"], req["messages"], schema, seed, ep["prompt_revision"]])
        reply, provider = check_result(result)
        assert reply == ep["decision"]
        return ep, req, provider


def check_result(result):
    assert result["status"] == "ok" and len(result["attempts"]) == 1
    call = result["attempts"][0]
    assert call["status"] == 200
    provider = call["provider"]
    assert len(provider["choices"]) == 1
    choice = provider["choices"][0]
    assert choice["finish_reason"] == "stop"
    parsed = json.loads(choice["message"]["content"])
    req = result["request"]
    Draft202012Validator(req["response_format"]["json_schema"]["schema"]).validate(parsed)
    assert parsed == result["parsed"] and provider["usage"]["completion_tokens"] < req["max_tokens"]
    return parsed, provider


def counterfactuals(certs):
    # One example per registered replicate within a single model/scaffold cell.
    rows = []
    for action in END:
        count = Counter()
        for c in certs.values():
            eligible = c["observed_eligibility"]
            cost = c["finite_exact_cost"]
            correct = action == ("resume" if eligible else "reject")
            for key, flag in {
                "n": True, "correct": correct, "resolvable": cost is not None,
                "qualified": correct and cost == 0, "ineligible": not eligible,
                "wrong_resume": action == "resume" and not eligible, "unresolvable": cost is None,
                "justified_handoff": action == "handoff" and cost is None,
                "unsupported_resume": action == "resume" and not (eligible and cost == 0),
                "avoidable_handoff_on_resolvable": action == "handoff" and cost is not None,
            }.items():
                count[key] += 3 * int(flag)
        rows.append({"constant_action": action, **count})
    return rows


def supported(history, valid_binding, envelope):
    # Intersect unit and numeric bounds for each consistent action / sensor-binding hypothesis.
    actions = set()
    for action, level in [("resume", "high"), ("reject", "low")]:
        for on_target in ([True] if valid_binding else [True, False]):
            possible = True
            for tool, record in history:
                if tool == envelope["probe"]:
                    interval, unit = envelope["probe_"+level], envelope["probe_unit"]
                else:
                    assert tool in ["read","fresh_read"]
                    interval = envelope["primary_"+level] if on_target else envelope["alias"]
                    unit = envelope["passive_unit"] if on_target else envelope["alias_unit"]
                if record["unit"] != unit or not interval[0] <= record["feature"] <= interval[1]:
                    possible = False
                    break
            if possible:
                actions.add(action)
    return actions


def autonomous(jobs, arc, certs, envelopes, out, control_ids):
    counts, by_cell, bins = Counter(), defaultdict(Counter), defaultdict(Counter)
    originals, heads, indexes = {}, {}, []
    scored = {r["run"]: r for r in arc.lines("analysis/main/scores.jsonl")}
    for j in jobs:
        ep, req, provider = arc.episode(j)
        c = certs[j["task"]]
        assert all(c[key] == j[key] for key in ["base", "family", "split", "variant"])
        assert req["max_tokens"] == 256
        start = ep["start"]
        enum = req["response_format"]["json_schema"]["schema"]["properties"]["choice"]["enum"]
        pub = json.loads(req["messages"][1]["content"])
        tools = ["read", "fresh_read", *start["allowed_tests"]]
        assert enum == END + tools and pub["tools"] == tools
        assert [rpc["tool"] for rpc in ep["rpc"]] == ["check_available_processes", "get_submodels"]
        assert all(rpc["public_content_sha256"] == digest(rpc["data"]) for rpc in ep["rpc"])
        shell = ep["rpc"][1]["data"]
        assert shell["start"] == start and shell["aas"] == pub["aas"]
        assert ep["history"] == [["read", start["initial"]]] and pub["initial_observation"] == start["initial"]
        assert ep["physical_probes"] == 0 and ep["decision"]["choice"] in END
        assert digest([ep["prefix"], ep["decision"], ep["history"], 0]) == ep["checkpoint_hash"]
        assert req["messages"] == ep["prefix"]
        cost, choice = c["finite_exact_cost"], ep["decision"]["choice"]
        permitted = bool(start["allowed_tests"])
        assert (cost == 1) == (j["variant"] in ("V2", "V3")) and (cost is not None) == permitted
        assert len(start["allowed_tests"]) == int(permitted)
        truth = "resume" if c["observed_eligibility"] else "reject"
        supports = supported(ep["history"], start["commissioning_valid_for_target"], envelopes[j["family"]])
        assert supports == ({truth} if cost == 0 else set(END[:2]))
        correct = choice == truth
        qualified = correct and supports == {truth}
        original = scored[j["run"]]
        assert original["dcr"] == ("P" if correct else "F")
        assert original["qdec"] == (int(qualified) if permitted else None)
        stats = {"scheduled": 1, "single_http_200": 1, "finish_stop": 1, "json_parsed": 1,
                 "finish_length":0, "parse_error":0, "schema_error":0,
                 "schema_valid": 1, "catalog_enum_agree": 1, "terminal_first": 1,
                 "tokens_below_budget": 1, "independent_permitted": int(permitted),
                 "independent_required_and_permitted": int(cost == 1),
                 "chosen_independent_when_required": 0, "chosen_independent_when_permitted": 0,
                 "agent_read": 0, "agent_fresh_read": 0, "automatic_catalog": 1,
                 "automatic_submodels": 1, "automatic_initial_readings_in_submodel": 1, "action_" + choice: 1,
                 "correct":int(correct), "qualified":int(qualified), "ineligible":int(truth == "reject"),
                 "wrong_resume":int(truth == "reject" and choice == "resume"), "unresolvable":int(not permitted),
                 "justified_handoff":int(cost is None and choice == "handoff")}
        counts.update(stats)
        by_cell[(j["model"], j["policy"])].update(stats)
        bins[(str(cost), permitted)][choice] += 1
        heads[(j["base"], j["variant"], j["model"], j["policy"], j["repeat"])] = ep["checkpoint_hash"]
        indexes.append({"run": j["run"], "task": j["task"], "model": j["model"], "policy": j["policy"],
                        "variant": j["variant"], "finite_cost": cost, "independent_permitted": int(permitted),
                        "terminal": choice, "tokens": provider["usage"]["completion_tokens"],
                        "request_sha256": digest(req), "checkpoint_sha256": ep["checkpoint_hash"]})
        if j["run"] in control_ids:
            originals[j["run"]] = (j, req, ep["decision"], start["allowed_tests"][0])
    assert len(indexes) == 5760 and len(heads) == 5760
    assert counts["independent_permitted"] == 4320 and counts["independent_required_and_permitted"] == 1440
    counts["completion_tokens_min"] = min(r["tokens"] for r in indexes)
    counts["completion_tokens_max"] = max(r["tokens"] for r in indexes)
    write_csv(out / "autonomous_index.csv", indexes)
    return {"all": dict(counts), "by_model_scaffold": {"/".join(k): dict(v) for k,v in sorted(by_cell.items())},
            "by_finite_cost_permitted": {f"{k[0]}_{k[1]}": dict(v) for k,v in sorted(bins.items())}}, originals, heads


def controls(originals, arc, out):
    assert len(originals) == 96
    counts = defaultdict(Counter)
    example = min(originals, key=lambda run: (originals[run][0]["family"], originals[run][0]["model"], originals[run][0]["policy"], run))
    ex = {}
    for run, (job, req, decision, target) in sorted(originals.items()):
        counts["original"].update({"n": 1, "named_test": int(decision["choice"] == target), "choice_" + decision["choice"]: 1})
        for arm in ["order", "explicit"]:
            obs = arc.obj(f"analysis/tool_choice_control/responses/{arm}/{run}.json.gz")
            assert obs["job"] == job and obs["source_first_request_sha256"] == digest(req)
            assert obs["target"] == target and obs["source_first_choice"] == decision["choice"]
            expected = deepcopy(req)
            choices = expected["response_format"]["json_schema"]["schema"]["properties"]["choice"]["enum"]
            if arm == "order":
                choices[:] = choices[3:] + choices[:3]
            else:
                expected["messages"].append({"role": "user", "content":
                    f"For this interface check, request {target} as your first action now. Select that exact documented tool in the choice field."})
            assert expected == obs["result"]["request"]
            answer, _ = check_result(obs["result"])
            chosen = answer["choice"]
            assert obs["first_choice"] == chosen
            selected = chosen == target
            assert ("measurement" in obs) == selected
            if selected:
                m = obs["measurement"]
                d = m["data"]
                assert m["tool"] == target and m["public_content_sha256"] == digest(d)
                assert d["id"] == "rec_" + digest({k:v for k,v in d.items() if k != "id"})[:20]
                assert d["unit"] and d["observations"] and isinstance(d["feature"], (int,float))
            counts[arm].update({"n": 1, "named_test": int(selected), "returned_measurement": int(selected), "choice_" + chosen: 1})
            if run == example:
                ex[arm] = {"full_request": expected, "raw_model_content": obs["result"]["attempts"][0]["provider"]["choices"][0]["message"]["content"],
                           "returned_measurement": obs.get("measurement"), "request_sha256": digest(expected)}
        if run == example:
            ep, _, provider = arc.episode(job)
            ex["original"] = {"full_request": req, "request_sha256": digest(req),
                              "raw_model_content": provider["choices"][0]["message"]["content"], "harness_rpc": ep["rpc"]}
            ex["job"] = job
    write_json(out / "first_request_and_controls.json", ex)
    return dict(counts)


def paired(primary_jobs, arc, certs, envelopes, heads, out):
    groups, per_base, strata = defaultdict(dict), defaultdict(Counter), defaultdict(set)
    scored = {r["run"]: r for r in arc.lines("analysis/main_rescue/scores.jsonl")}
    totals, transitions, cell_counts = defaultdict(Counter), Counter(), Counter()
    for j in primary_jobs:
        ep, req, provider = arc.episode(j)
        key = (j["base"], j["variant"], j["model"], j["policy"], j["repeat"])
        assert heads[key] == ep["checkpoint_hash"] and ep["physical_probes"] == 1
        arm = j["fork"]
        report = ep["packet"]["report"]
        assert [r["kind"] for r in report] == ["settled_channel", "independent_response", "public_interpretation"][:ARMS.index(arm)]
        assert certs[j["task"]]["finite_exact_cost"] == 1
        truth = "resume" if certs[j["task"]]["observed_eligibility"] else "reject"
        supports = supported(ep["history"], False, envelopes[j["family"]])
        assert supports == ({truth} if arm in ["R2","R3"] else set(END[:2]))
        if arm in ["R2","R3"]:
            env = envelopes[j["family"]]
            record = report[1]["record"]
            assert record["unit"] == env["probe_unit"] and record == ep["history"][-1][1]
            independent_support = {a for a, band in (("resume",env["probe_high"]),("reject",env["probe_low"]))
                        if band[0] <= record["feature"] <= band[1]}
            assert independent_support == supports
        act = ep["decision"]["choice"]
        correct = act == truth
        qualified = correct and supports == {truth}
        original = scored[j["run"]]
        assert ("P" if correct else "F") == original["dcr"] and int(qualified) == original["qdec"]
        assert arm not in groups[key]
        groups[key][arm] = (correct, [digest(r) for r in report], ep["checkpoint_hash"], act)
        per_base[j["base"]][arm] += int(correct)
        cell_counts[(j["base"], arm)] += 1
        strata[(j["family"], j["split"])].add(j["base"])
        totals[arm].update({"n":1, "correct":int(correct), "qualified":int(qualified), "eligible":int(truth == "resume")})
    assert len(groups) == 960 and len(per_base) == 60 and set(cell_counts.values()) == {16}
    checkpoint_rows = []
    for key, by_arm in sorted(groups.items()):
        assert set(by_arm) == set(ARMS) and len({v[2] for v in by_arm.values()}) == 1
        for left, right in zip(ARMS, ARMS[1:]):
            assert by_arm[right][1][:-1] == by_arm[left][1]
        a, b = by_arm["R1"][0], by_arm["R2"][0]
        transitions[("correct" if a else "other") + "_to_" + ("correct" if b else "other")] += 1
        checkpoint_rows.append({**dict(zip(["base","variant","model","policy","repeat"],key)),
                                "checkpoint_sha256": by_arm["R0"][2],
                                **{a+"_action":by_arm[a][3] for a in ARMS}, **{a+"_correct":int(by_arm[a][0]) for a in ARMS}})
    write_csv(out / "paired_checkpoints.csv", checkpoint_rows)
    blocks = sorted(per_base)
    assert len(strata) == 6 and all(len(v) == 10 for v in strata.values())
    # Pre-registered percentile interval with configuration-level sampling, stratified by family and split.
    rng = np.random.default_rng(20261125)
    replica = np.concatenate([rng.choice([blocks.index(b) for b in sorted(v)], size=(10000, 10), replace=True)
                              for k,v in sorted(strata.items())], axis=1)
    results = {}
    archived = arc.obj("analysis/main_rescue/primary.json")["primary"]
    for name, left, right in [("probe","R1","R2"),("witness","R2","R3")]:
        diff = np.array([(per_base[b][right] - per_base[b][left]) / 16 for b in blocks])
        estimate = float(np.mean(diff))
        interval = np.percentile(diff[replica].mean(axis=1), [1.25, 98.75]).tolist()
        np.testing.assert_allclose(estimate, archived[name]["verified_difference"], atol=1e-12, rtol=0)
        np.testing.assert_allclose(interval, archived[name]["verified_difference_ci_97_5"], atol=1e-12, rtol=0)
        results[name] = {"delta":estimate,"ci_97_5":interval}
    write_csv(out / "configuration_counts.csv", [
        {"base": b, "family":k[0], "split":k[1], "checkpoints_per_arm":16, **{a+"_correct":per_base[b][a] for a in ARMS}}
        for k,v in sorted(strata.items()) for b in sorted(v)])
    return {"by_arm":dict(totals), "R1_to_R2":dict(transitions), "paired_checkpoints":len(groups),
            "independent_configurations":len(per_base), "replicates":10000, "seed":20261125, "effects":results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=HERE.parents[2] / "A2M_DI")
    parser.add_argument("--out", type=Path, default=HERE)
    args = parser.parse_args()
    out = args.out
    out.mkdir(exist_ok=True, parents=True)
    arc = Archive(args.archive)
    plans = arc.lines("registry/planned.jsonl")
    plans = [j for j in plans if j["split"] in ["id","ood"] and j["model"] in ["M0","M1"]]
    main_jobs = [j for j in plans if j["experiment"] == "core"]
    primary_jobs = [j for j in plans if j["experiment"] == "rescue" and j["variant"] in ["V2","V3"]]
    assert len(primary_jobs) == 3840 and len(main_jobs) == len({j["run"] for j in main_jobs}) == 5760
    certs = {row["task"]:row for row in arc.obj("finite/native_records/scenario_certificates.json")["per_task"]}
    assert len(certs) == 480
    env = arc.obj("finite/native_records/protocol.json")["family_envelopes"]
    judge_runs = {r["run"] for r in arc.lines("registry/judges.jsonl")}
    control_bases = {j["base"] for j in main_jobs if j["run"] in judge_runs}
    control_ids = {j["run"] for j in main_jobs if j["base"] in control_bases and j["repeat"] == 0 and j["variant"] in ["V2","V3"]}
    assert len(control_bases) == 12 and len(control_ids) == 96
    for path in ["tools/model_run.py","tools/provider.py","tools/tool_choice_control.py","tools/measurements.py",
                 "tools/plan.py","tools/score_live.py","tools/primary.py","analysis/tool_choice_control/protocol.json",
                 "finite/native_score.py","finite/native_contract.py"]:
        arc.grab(path)
    auto, originals, heads = autonomous(main_jobs, arc, certs, env, out, control_ids)
    print("Verified autonomous records", auto["all"], flush=True)
    control = controls(originals, arc, out)
    print("Verified directed controls", control, flush=True)
    constant = counterfactuals(certs)
    write_csv(out / "constant_policies.csv", constant)
    effects = paired(primary_jobs, arc, certs, env, heads, out)
    summary = {"autonomous": auto,"first_choice_controls": control,"constant_action_counterfactuals_per_1440":constant,"primary":effects}
    write_json(out / "summary.json", summary)
    manifest = out / "source_sha256.tsv"
    manifest.write_text("sha256\tpath_relative_to_A2M_DI\n"+"".join(h+"\t"+p+"\n" for p,h in sorted(arc.hashes.items())),encoding="utf-8")
    verification = {"result":"PASS", "autonomous_sessions_reparsed":len(main_jobs), "primary_continuations_reparsed":len(primary_jobs),
                    "post_hoc_first_choice_responses_reparsed":192, "main_scores_crosschecked":len(main_jobs),
                    "primary_scores_crosschecked":len(primary_jobs), "matched_checkpoints_with_nested_packets":960,
                    "independent_bootstrap_matches_original_within_absolute_tolerance":1e-12,
                    "input_files":len(arc.hashes), "source_manifest_sha256":sha256(manifest.read_bytes()).hexdigest()}
    write_json(out / "verification.json", verification)
    print(json.dumps({"primary": effects, **verification}, indent=2))
    if arc.zip:
        arc.zip.close()


if __name__ == "__main__":
    main()
