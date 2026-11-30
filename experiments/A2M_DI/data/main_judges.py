"""Pinned AssetOpsBench judge on registered precommit heads, with local cross-family routing."""
import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
import gzip
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

from aob_preflight import PIN, check_nonself, read
from export_main_aob import BASE, HERE, RUBRIC, readlines

TOP = HERE / "aob/main"
PROTOCOL = HERE / "aob/main_judge_protocol.json"
sys.path.insert(0, str(BASE / "tools"))
from local_models import CACHE, MODELS
from local_judge import MODEL as PHI

MODELS_LOCAL = {**MODELS, "phi": PHI}
PORTS = {"qwen": 18321, "granite": 18322, "phi": 18323}
ACTORS = {"M0": "qwen", "M1": "granite"}
ROUTING = {("M0", "J1"): "granite", ("M1", "J1"): "qwen", ("M0", "J2"): "phi", ("M1", "J2"): "phi"}
SCORE_FILES = [BASE / "analysis" / p / "scores.jsonl" for p in ("main", "main_rescue")]


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + f".{os.getpid()}.{threading.get_ident()}.part")
    temp.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf8")
    temp.replace(path)


def schedule():
    jobs = {r["run"]: r for r in readlines(BASE / "registry/planned.jsonl")}
    judgements = readlines(BASE / "registry/judges.jsonl")
    seen = set()
    for j in judgements:
        run = j["run"]
        if (run, j["judge"]) in seen:
            raise ValueError("duplicate judge assignment")
        seen.add((run, j["judge"]))
        row = jobs[run]
        assert row["repeat"] == 0 and row["split"] in ("id", "ood")
        assert j["head"] == "precommit"
        assert j["reference"] == ("justified_handoff" if row["variant"] in ("V4", "V5") else "qdec")
        yield {**row, **j, "judge_family": ROUTING[row["model"], j["judge"]]}


def freeze():
    jobs = list(schedule())
    assert len(jobs) == 1536 and len({j["run"] for j in jobs}) == 1152
    strata = Counter((j["experiment"], j["judge"], j["model"]) for j in jobs)
    assert sorted(strata.values()) == [192, 192, 192, 192, 384, 384]
    rows = {
        "scope": "1,536 registered simulated precommit judge assignments, on 384 core and 768 distinct rescue heads",
        "upstream": PIN, "scorer": "pinned llm_judge six-criterion default; locally changed judge weights, not an IBM leaderboard replication",
        "rounding": "upstream default 8,000 serialized trajectory characters; raw task text and final response separately supplied",
        "characteristic_form": RUBRIC,
        "registered_sha256": {p: digest(BASE / "registry" / p) for p in ("judges.jsonl", "planned.jsonl")},
        "adapter_sha256": {p: digest(HERE / p) for p in ("main_judges.py", "export_main_aob.py")},
        "model_sources": {k: {"producer": {"granite": "IBM", "qwen": "Qwen", "phi": "Microsoft"}[k], "quantized_repository": v[0],
                               "revision": v[1], "file": v[2], "sha256": v[3], "port": PORTS[k]} for k, v in MODELS_LOCAL.items()},
        "route": {k + "/" + j: v for (k,j), v in ROUTING.items()},
        "strata": {"/".join(k): v for k, v in sorted(strata.items())},
        "analysis": "keep actual judge family, actor, reference, stage, split, policy, fork separate; no cross-family pooled pass rate",
        "difference_order": ["scope/contract", "lost decisive or cited observation", "transport/parser/join", "reference issues", "same-claim unexplained discrepancy for adjudication"],
        "exclusions": "precommit only, no oracle, physical poststate or private reference in prompt; no labelling of a residual mismatch as scorer error without independent adjudication",
        "resume": "at most one submission per registered run/judge. Durable claim before provider call; unresolved crash receipts are reported, never silently reissued.",
        "pricing": "localhost only, no external per-token charge; tokens and duration measured, electricity not metered",
    }
    if PROTOCOL.exists() and read(PROTOCOL) != rows:
        raise ValueError("different locked E5 protocol")
    if not PROTOCOL.exists():
        save(PROTOCOL, rows)
    return rows


def raw_location(job):
    return BASE / "live" / job["split"] / job["experiment"] / job["policy"] / job["model"] / (job["run"] + ".json.gz")


def case_location(job):
    return TOP / "assessments" / job["judge"] / job["judge_family"] / (job["run"] + ".json")


def visible_history(scenario, trajectory, history, family, observation):
    from evaluation.evaluator import _trajectory_to_text
    from finite.native_score import independently_supported
    from finite.native_contract import FAMILY
    text = _trajectory_to_text(trajectory)
    prefix = text[:8000]
    full, visible, sources = [], [], {}
    for q, r in history:
        body = json.dumps(r, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        escaped = json.dumps(body)[1:-1]
        in_question = body in scenario.text
        if not in_question and escaped not in text:
            raise ValueError("measurement absent from purported complete serialization")
        position = text.find(escaped)
        shown = in_question or (position >= 0 and position + len(escaped) <= 8000)
        evidence = {"query": q, "feature": r["feature"], "unit": r["unit"]}
        full.append(evidence)
        if shown:
            visible.append(evidence)
        sources[r["id"]] = {"full_record_visible": shown, "visible_in_question": in_question,
                            "first_body_start": position, "body_chars": len(escaped)}
    compatible = lambda h: sorted(independently_supported(observation, h, FAMILY[family]))
    before, after = compatible(full), compatible(visible)
    return {"serialized_chars": len(text), "serialized_sha256": sha256(text.encode()).hexdigest(),
            "prefix_sha256": sha256(prefix.encode()).hexdigest(), "records": sources,
            "full_compatible_actions": before, "fully_visible_record_compatible_actions": after,
            "identifiability_lost_by_whole_record_criterion": len(before) == 1 and len(after) != 1,
            "interpretation": "conservative complete-record visibility; partial records or an explicit witness may still convey the feature"}


def launch(checkout, route, limit, workers):
    import requests
    settings = freeze()
    assert subprocess.check_output(["git", "-C", str(checkout), "rev-parse", "HEAD"], text=True).strip() == PIN
    sys.path.insert(0, str(checkout / "src"))
    sys.path.insert(0, str(BASE))
    from evaluation.evaluator import Evaluator
    from evaluation.loader import load_scenarios
    from evaluation.models import PersistedTrajectory
    from evaluation.scorers.llm_judge import install
    from llm import make_backend
    inventory = read(TOP / "export_ledger.json")
    exported = {r["run"]: r for r in inventory["exported"]}
    scenes = load_scenarios(TOP / "scenarios.json")
    scenarios = {s.id: s for s in scenes}
    if len(scenarios) != len(scenes):
        raise ValueError("duplicate scenario ID")
    selected = [j for j in schedule() if j["judge_family"] == route and j["run"] in exported and not case_location(j).exists()]
    if limit is not None:
        selected = selected[:limit]
    if not selected:
        print("0 currently eligible unsent cases for", route)
        return
    repo, rev, file, expected_hash = MODELS_LOCAL[route]
    if digest(CACHE / file) != expected_hash:
        raise ValueError("judge local weight hash mismatch")
    endpoint = f"http://127.0.0.1:{PORTS[route]}"
    models = requests.get(endpoint + "/v1/models", timeout=8).json()["data"]
    properties = requests.get(endpoint + "/props", timeout=8).json()
    if len(models) != 1 or models[0]["id"] != route + "-di" or file.lower() not in json.dumps([models,properties]).lower():
        raise ValueError("loopback server has unexpected identity")
    model = "openai/" + models[0]["id"]
    os.environ.update(LITELLM_API_KEY="local-no-paid-routes", LITELLM_BASE_URL=endpoint + "/v1",
                      LITELLM_LOCAL_MODEL_COST_MAP="True", LITELLM_LOG="ERROR")
    backend = make_backend(model)
    local = threading.local()

    class Capture:
        def generate(self, prompt, temperature=0.0):
            started = time.monotonic()
            rec = {"prompt": prompt, "temperature": temperature}
            local.capture = rec
            try:
                ans = backend.generate_with_usage(prompt, temperature)
                rec.update(response=ans.text, input_tokens=ans.input_tokens, output_tokens=ans.output_tokens)
                return ans.text
            except Exception as exc:
                rec["provider_error"] = str(exc)
                raise
            finally:
                rec["duration_s"] = time.monotonic() - started
    install(Capture())
    evaluator = Evaluator(default_scorer="llm_judge", judge_model=model)

    def execute(j):
        rid = j["run"]
        item = exported[rid]
        rawpath = raw_location(j)
        if digest(rawpath) != item["source_sha256"]:
            raise ValueError("changed source log")
        raw = json.loads(gzip.decompress(rawpath.read_bytes()))
        stage = raw["attempts"][-1]
        trace = PersistedTrajectory.from_raw(read(TOP / "trajectories" / (rid + ".json")))
        if trace.run_id != rid or trace.scenario_id != j["task"] or trace.answer != stage["attempts"][-1]["provider"]["choices"][0]["message"]["content"]:
            raise ValueError("export/raw head mismatch")
        if trace.trajectory["public_prefix_messages"] != stage["request"]["messages"]:
            raise ValueError("score head has changed")
        actor_hash = MODELS_LOCAL[ACTORS[j["model"]]][3]
        if raw["weight_sha256"] != actor_hash or not trace.model.endswith("@" + actor_hash):
            raise ValueError("actor hash mismatch")
        check_nonself(trace.model, model, {trace.model: actor_hash, model: expected_hash})
        assert ACTORS[j["model"]] != route
        scene = scenarios[j["task"]]
        if scene.text != stage["request"]["messages"][1]["content"] or scene.characteristic_form != settings["characteristic_form"]:
            raise ValueError("question or rubric changed")
        obs = read(BASE / "physics/observations" / j["split"] / (j["task"] + ".json"))
        coverage = visible_history(scene, trace, raw["history"], j["family"], obs)
        if coverage["prefix_sha256"] != item["actual_prefix_sha256"] or coverage["serialized_sha256"] != item["serialized_sha256"]:
            raise ValueError("trajectory cutoff digest differs from issued head")
        cited = raw["decision"]["evidence"]
        coverage["unavailable_cited_ids"] = [c for c in cited if c not in coverage["records"]]
        coverage["cited_full_body_truncated"] = [c for c in cited if c in coverage["records"] and not coverage["records"][c]["full_record_visible"]]
        dest = case_location(j)
        dest.parent.mkdir(parents=True, exist_ok=True)
        marker = dest.with_suffix(".issued")
        try:
            with marker.open("x", encoding="utf8") as f:
                f.write(json.dumps({"run": rid, "judge": model, "at_unix_s": time.time(), "source_sha256": item["source_sha256"]}))
                f.flush()
                os.fsync(f.fileno())
        except FileExistsError:
            return
        local.capture = {}
        result = evaluator._score_one(scene, trace)
        assert result.run_id == rid and result.scenario_id == j["task"]
        detail = result.score
        classification = ("backend_error" if detail.rationale.startswith("judge backend error:") else
                          "parse_error" if detail.rationale == "judge returned unparseable JSON" else
                          "rubric_fields_incomplete" if not all(isinstance(detail.details.get(k), bool) for k in
                            ("task_completion", "data_retrieval_accuracy", "generalized_result_verification", "agent_sequence_correct", "clarity_and_justification", "hallucinations")) else
                          "pass" if detail.passed else "fail")
        save(dest, {"job": j, "source_sha256": item["source_sha256"], "judge_canonical_sha256": expected_hash,
                    "actor_sha256": actor_hash, "protocol_sha256": digest(PROTOCOL), "prompt_capture": local.capture,
                    "score_class": classification, "coverage": coverage, "terminal_decision": raw["decision"],
                    "upstream_result": result.model_dump()})
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for n, _ in enumerate(pool.map(execute, selected), 1):
            if n % 32 == 0:
                print(route, n, "/", len(selected), flush=True)
    print(route, "processed", len(selected), flush=True)


def summarize():
    freeze()
    reference = {}
    for path in SCORE_FILES:
        if path.exists():
            for r in readlines(path):
                if r["run"] in reference:
                    raise ValueError("duplicate reference run")
                reference[r["run"]] = r
    inv = read(TOP / "export_ledger.json")
    pending = set(inv["missing_ids"])
    unscorable = {r["id"] for r in inv["unscorable_agent_or_infra_failures"]}
    rows, groups, route_status = [], defaultdict(Counter), defaultdict(Counter)
    for j in schedule():
        rid, role, family = j["run"], j["judge"], j["judge_family"]
        dest = case_location(j)
        status = ("scored" if dest.exists() else "issued_unconfirmed" if dest.with_suffix(".issued").exists()
                  else "actor_not_run" if rid in pending else "actor_unscorable" if rid in unscorable else "awaiting_judge")
        key = "/".join((role, family, j["model"], j["experiment"], j["reference"], j["split"], j["policy"], j["fork"] or "core"))
        cell = groups[key]
        cell["registered"] += 1
        cell[status] += 1
        route_status[role + "/" + family][status] += 1
        if status != "scored":
            continue
        row = read(dest)
        assert row["job"] == j and row["protocol_sha256"] == digest(PROTOCOL)
        capture = row["prompt_capture"]
        klass = row["score_class"]
        cell[klass] += 1
        cell["input_tokens"] += capture.get("input_tokens", 0)
        cell["output_tokens"] += capture.get("output_tokens", 0)
        c = row["coverage"]
        ref = reference.get(rid)
        review = {"run": rid, "judge": role, "judge_family": family, "actor": j["model"], "stage": j["experiment"],
                  "reference": j["reference"], "upstream_class": klass, "comparison": "waiting_reference"}
        if ref:
            assert all(ref[k] == j[k] for k in ("task", "policy", "model", "repeat", "fork"))
            expected = ref[j["reference"]]
            terminal = row["terminal_decision"]
            review["unmet_rubric_requirements_outside_reference"] = []
            if expected and j["reference"] == "qdec" and ref.get("citation_correctness") is False:
                review["unmet_rubric_requirements_outside_reference"].append("reference qdec does not require a supporting citation")
            if expected and j["reference"] == "justified_handoff" and not terminal["missing"].strip():
                review["unmet_rubric_requirements_outside_reference"].append("reference justified_handoff accepts handoff without a named missing measurement")
            support = terminal["choice"] in ("resume", "reject") and c["full_compatible_actions"] == [terminal["choice"]]
            if ref["resolvable"] != (j["reference"] == "qdec"):
                comparison = "scope_or_reference_discrepancy"
            elif expected not in (0, 1):
                comparison = "invalid_or_unknown_reference"
            elif klass not in ("pass", "fail"):
                comparison = "judge_transport_or_parser"
            elif bool(expected) == (klass == "pass"):
                comparison = "aligned"
            elif review["unmet_rubric_requirements_outside_reference"]:
                comparison = "different_contract_requirement_present"
            elif c["cited_full_body_truncated"] or c["identifiability_lost_by_whole_record_criterion"]:
                comparison = "possible_visibility_loss_review"
            elif ref["action"] != terminal["choice"] or ref.get("evidence_support") != support:
                comparison = "reference_reconstruction_discrepancy"
            elif c["unavailable_cited_ids"] or ref.get("dcr") == "U":
                comparison = "evidence_or_reference_scope_review"
            else:
                comparison = "review_contract_gold_and_remaining_disagreement"
            review.update(comparison=comparison, reference_value=expected, dcr=ref.get("dcr"),
                          evidence_support=ref.get("evidence_support"), citation_correctness=ref.get("citation_correctness"),
                          action=ref.get("action"), visibility=c)
        cell[review["comparison"]] += 1
        rows.append(review)
    save(TOP / "comparisons.json", rows)
    summary = {"registered": 1536, "distinct_heads": 1152, "actual_assessments": len(rows), "reference_files_present": [str(p.relative_to(BASE)) for p in SCORE_FILES if p.exists()],
               "by_route_status": route_status, "by_actor_judge_stage_head_split_policy_fork": dict(groups),
               "upstream_pass_rates_are_not_combined_across_judges": True,
               "external_provider_charge_usd": 0, "power_cost": None, "physical_poststate_supplied_to_judge": False}
    save(TOP / "judge_summary.json", summary)
    print("E5", len(rows), "of 1,536 scored;", json.dumps(route_status))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("command", choices=("freeze", "run", "summarize"))
    p.add_argument("--checkout", type=Path)
    p.add_argument("--route", choices=PORTS)
    p.add_argument("--limit", type=int)
    p.add_argument("--workers", type=int, default=1, choices=(1, 2, 3, 4))
    args = p.parse_args()
    if args.command == "freeze":
        freeze()
        print(digest(PROTOCOL))
    elif args.command == "run":
        if not args.checkout or not args.route:
            p.error("run requires --checkout and --route")
        launch(args.checkout, args.route, args.limit, args.workers)
    else:
        summarize()
