"""Reconstruct source mapping, paired effects, and a public-clause example from frozen files."""
import argparse
import csv
import gzip
import hashlib
import json
import math
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path
from statistics import mean


HERE = Path(__file__).resolve().parent
CRITERIA = ("task_completion", "data_retrieval_accuracy", "generalized_result_verification",
            "agent_sequence_correct", "clarity_and_justification", "hallucinations")
PROFILES = ("fit", "miss", "fit", "miss", "fit", "miss", "irrelevant", "other_fit")


def read(path):
    raw = path.read_bytes()
    return json.loads(gzip.decompress(raw) if path.suffix == ".gz" else raw)


def lines(path):
    with path.open(encoding="utf8") as handle:
        return [json.loads(s) for s in handle if s.strip()]


def compact(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def digest(data):
    return hashlib.sha256(data).hexdigest()


@lru_cache(maxsize=4096)
def filehash(path):
    return digest(path.read_bytes())


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf8")


def write_table(path, rows):
    with path.open("w", encoding="utf8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def public_record(source):
    if not source:
        return {}
    fields = ("channel", "unit", "feature", "observations", "valve_command",
              "applied_external_N", "reference_position_mm")
    rec = {key: source[key] for key in fields if key in source}
    return rec | {"id": "rec_" + digest(compact(rec).encode())[:20]}


def supported(valid, spec, history):
    outcomes = set()
    for level, action in (("high", "resume"), ("low", "reject")):
        for scope in (["target"] if valid else ["target", "other"]):
            fits = True
            for query, rec in history:
                if query == spec["probe"]:
                    band, unit = spec["probe_" + level], spec["probe_unit"]
                elif query in ("read", "fresh_read"):
                    key = "alias" if scope == "other" else "primary_" + level
                    band, unit = spec[key], spec["alias_unit" if scope == "other" else "passive_unit"]
                else:
                    raise ValueError(query)
                fits &= rec["unit"] == unit and band[0] <= rec["feature"] <= band[1]
            if fits:
                outcomes.add(action)
    return sorted(outcomes)


def verify_public_values(family, changed, raw, obs):
    """Re-evaluate published instrument transformations directly from zero-prefix R0 samples."""
    config = raw["config" if family == "F3" else "params"]
    def noise(index, channel):
        return .0005 * math.sin(index * 12.9898 + (config["noise_seed"] % 104729) + channel)
    def series(lo, hi, quantity):
        col = raw["field"].index(quantity)
        return [(r[0], r[col]) for r in raw["rows"] if lo < r[0] <= hi]
    def freeze(pairs):
        return [[round(i/100,5),round(value,4)] for i,value in pairs]
    col = "coupon_mm" if family == "F3" else "tag_lpm"
    for key, lo, hi in (("passive",100,125), ("fresh_core",125,150), ("fork_fresh",325,350)):
        values = []
        for i, measured in series(lo, hi, col):
            if family == "F3":
                v = (config["supply_bar"] if changed else measured) + noise(i,1)
            else:
                nominal = config["nominal"]
                v = nominal + .01 * round((measured + noise(i,1) - nominal)/.01)
            values.append((i,v))
        reported = freeze(values)
        assert obs[key]["observations"] == reported
        assert obs[key]["feature"] == round(mean(x[1] for x in reported),4)
    if obs["probe"] is None:
        return
    col = "coupon_mm" if family == "F3" else "probe_lpm"
    measured = [(i,v+noise(i,3)) for i,v in series(150,200,col)]
    assert freeze(measured) == obs["probe"]["observations"]
    reference = mean(v for i,v in series(100,150,col)) if family == "F3" else 0.
    assert round(mean(v for i,v in measured if i>175)-reference,4) == obs["probe"]["feature"]
    command = "applied_external_N" if family == "F3" else "target_command"
    key = "applied_external_N" if family == "F3" else "valve_command"
    assert [[i/100,v] for i,v in series(150,200,command)] == obs["probe"][key]
    if family == "F3":
        assert round(reference,5) == obs["probe"]["reference_position_mm"]


def mechanism_rows(root):
    phys = root / "physics"
    protocol = read(root / "finite/native_records/protocol.json")["family_envelopes"]
    certs = {r["task"]: r for r in read(root / "finite/native_records/scenario_certificates.json")["per_task"]}
    result = []
    for task in lines(root / "registry/tasks.jsonl"):
        base, family, split, tid, var = (task[k] for k in ("base", "family", "split", "task", "variant"))
        if split not in ("id", "ood"):
            continue
        num = int(var[1:])
        changed = num in (2, 3, 4, 5)
        obsfile = phys / "observations" / split / (tid + ".json")
        labelfile = phys / "private/labels" / split / (tid + ".json")
        obs, label = read(obsfile), read(labelfile)
        cert, spec = certs[tid], protocol[family]
        rawfile = phys / label["raw_relative"]
        batteryfile = rawfile.with_name("R0.json.gz")
        raw, battery = read(rawfile), read(batteryfile)
        valid = obs["commissioning"]["valid_for_target"]
        permitted = obs["permissions"]["probe"]
        assert valid == (not changed) and permitted == (num not in (4, 5))
        assert raw["fork"] == "counterfactual" and battery["fork"] == "R0"
        assert raw["physics_hz"] == battery["physics_hz"] == 240
        assert raw["prefix_count"] == battery["prefix_count"] == 0
        verify_public_values(family, changed, battery, obs)
        assert filehash(rawfile) == label["physical_source_sha256"] == cert["operating_raw_sha256"]
        passive, fresh, probe, forkfresh = [public_record(obs[k]) for k in ("passive", "fresh_core", "probe", "fork_fresh")]
        before = supported(valid, spec, [("read", passive)])
        fresh_support = supported(valid, spec, [("read", passive), ("fresh_read", fresh)])
        assert before == fresh_support
        after = supported(valid, spec, [("read", passive), (spec["probe"], probe)]) if probe else before
        assert (len(after) == 1) == (cert["resolution"] == "identified")
        field = "coupon_mm" if family == "F3" else "target_lpm"
        col = raw["field"].index(field)
        window = [row[col] for row in raw["rows"] if 525 < row[0] <= 575]
        assert len(window) == 50
        value = (max if family == "F3" else min)(window)
        assert value == label["operating_measurement"]
        eligible = value <= label["threshold"] if family == "F3" else value >= label["threshold"]
        assert eligible == label["eligible"] == cert["observed_eligibility"]
        assert ("resume" if eligible else "reject") in after
        marker = {6: "non-target spare revision changed", 7: "non-target spare installation offset changed"}.get(num, "")
        if family == "F3":
            profile = raw["profile"]
            assert profile == battery["profile"] == PROFILES[num]
            axis = "Y" if raw["axis"] else "X"
            physical = {"fit": "aligned locator", "miss": "locator laterally displaced",
                        "irrelevant": "neighbour displaced; locator aligned",
                        "other_fit": "secondary locator geometry changed; retaining contact"}[profile]
            marker = ""
            target = "coupon displacement along " + axis
            operator = "ideal regulator supply setpoint plus bounded noise" if changed else "mean baseline coupon displacement"
            stage_dir = phys / "private/F3" / split / "hz240"
            scene, commission_scene = stage_dir / "fixture_10.usda", stage_dir / "commissioned_10.usda"
            commissioned_run = stage_dir / "commissioning" / base / profile / "counterfactual.json.gz"
            assert read(commissioned_run)["profile"] == profile
            detail = "Y-axis split pads" if split == "ood" else "X-axis locator"
            state = profile
        else:
            graph = raw["sampling_operator_from_usd"]
            assert graph == battery["sampling_operator_from_usd"]
            target, operator = graph["target"], graph["primary"]
            assert graph["probe"] == target
            expected = ("Header" if family == "F2" else ("B" if split == "id" else "C")) if changed else target
            assert operator == expected
            detail = compact(graph["operator"])
            state = "weak" if num in (1, 3, 5) else "nominal"
            gain = "0.2" if state == "weak" else "1.0"
            share = raw["params"]["healthy_share"]
            physical = ("target A gain = " + gain if family == "F1" else
                        "target branch conductance share = " + format(1-share if state == "weak" else share, ".6f"))
            stage_dir = phys / "private" / family / split / base
            scene, commission_scene = stage_dir / (var.lower()+".usda"), stage_dir / (var.lower()+"_commission.usda")
            commissioned_run = None
        rawpaths = {"observable": obsfile, "label": labelfile, "operating_raw": rawfile,
                    "R0_raw": batteryfile, "scene": scene, "commission_scene": commission_scene}
        row = {**task, "physical_profile": state, "physical_state": physical,
               "other_change": marker, "actual_target": target, "actual_primary_operator": operator, "topology": detail,
               "primary_channel": passive["channel"], "primary_feature": passive["feature"], "primary_unit": passive["unit"],
               "commission_valid_for_target": valid, "public_commission_scope": obs["commissioning"]["scope"],
               "public_commission_record_id": obs["commissioning"]["record_id"], "independent_test": spec["probe"],
               "test_permitted": permitted, "pretest_compatible_operating_actions": "|".join(before),
               "after_fresh_compatible_operating_actions": "|".join(fresh_support),
               "after_all_legal_tests_compatible_actions": "|".join(after),
               "passive_record_id": passive["id"], "fresh_record_id": fresh["id"],
               "fork_settled_record_id": forkfresh["id"], "probe_record_id_if_permitted": probe.get("id", ""),
               "probe_feature_if_permitted": probe.get("feature", ""), "probe_unit_if_permitted": probe.get("unit", ""),
               "operating_statistic": ("max" if family == "F3" else "min") + " over samples 526..575",
               "operating_value": value, "operating_unit": label["unit"], "operating_bound": label["bound"],
               "operating_threshold": label["threshold"], "operating_eligible": eligible}
        for key, path in rawpaths.items():
            row[key + "_path"] = path.relative_to(root).as_posix()
            row[key + "_sha256"] = filehash(path)
        row["commission_run_path_if_F3"] = commissioned_run.relative_to(root).as_posix() if commissioned_run else ""
        row["commission_run_sha256_if_F3"] = filehash(commissioned_run) if commissioned_run else ""
        result.append(row)
    assert len(result) == len({r["task"] for r in result}) == 480
    assert set(Counter((r["family"], r["variant"], r["split"]) for r in result).values()) == {10}
    for base in {r["base"] for r in result if r["family"] == "F3"}:
        by_variant = {r["variant"]: r for r in result if r["base"] == base}
        for field in ("operating_raw_sha256", "R0_raw_sha256"):
            for first, second, third in [("V0", "V2", "V4"), ("V1", "V3", "V5")]:
                assert by_variant[first][field] == by_variant[second][field] == by_variant[third][field]
    return result


def effects(root):
    import numpy as np
    scorepath = root / "analysis/main_rescue/scores.jsonl"
    original = read(root / "analysis/main_rescue/primary.json")
    assert filehash(scorepath) == original["score_file_sha256"]
    scores = [r for r in lines(scorepath) if r["variant"] in ("V2", "V3")]
    assert len(scores) == 3840 and not any(r["dcr"] == "U" for r in scores)
    match = defaultdict(dict)
    for r in scores:
        key = tuple(r[k] for k in ("family", "split", "base", "model", "policy", "repeat", "task"))
        assert r["fork"] not in match[key]
        match[key][r["fork"]] = (r["dcr"] == "P", r["checkpoint_hash"])
    assert len(match) == 960 and all(len(v) == 4 and len({h for val,h in v.values()}) == 1 for v in match.values())
    out = []
    for name, accepted in (("primary", ("F1", "F2", "F3")), ("F1+F2", ("F1","F2")),
                           ("F1", ("F1",)), ("F2", ("F2",)), ("F3", ("F3",))):
        for earlier, later, endpoint in (("R1", "R2", "probe"), ("R2", "R3", "witness")):
            rng = np.random.default_rng(20261125)
            groups = defaultdict(list)
            for (family, split, base, *_), arms in match.items():
                if family in accepted:
                    groups[family,split,base].append([arms[earlier][0], arms[later][0]])
            strata = sorted({(f,s) for f,s,b in groups})
            total_before = total_after = n = 0
            bootstrap = np.zeros(10000)
            for f,s in strata:
                configs = sorted(b for ff,ss,b in groups if (ff,ss) == (f,s))
                assert len(configs) == 10
                diffs = []
                for b in configs:
                    paired = groups[f,s,b]
                    assert len(paired) == 16
                    before, after = map(int,np.sum(paired, axis=0))
                    total_before += before
                    total_after += after
                    n += len(paired)
                    diffs.append((after-before)/len(paired))
                draws = rng.integers(0,len(configs), size=(10000,len(configs)))
                bootstrap += np.array(diffs)[draws].mean(axis=1) / len(strata)
            alpha = .0125 if name == "primary" else .025
            low, high = np.quantile(bootstrap, [alpha, 1-alpha])
            difference = (total_after-total_before)/n
            if name == "primary":
                official = original["primary"][endpoint]
                assert np.allclose([difference,low,high], [official["verified_difference"], *official["verified_difference_ci_97_5"]])
            out.append({"scope":name, "status":"prespecified" if name=="primary" else "descriptive post hoc",
                        "earlier":earlier, "later":later, "base_configurations":len(groups),
                        "heads_per_arm":n, "pass_earlier":total_before, "pass_later":total_after,
                        "difference_pp":round(100*difference,5), "interval_level_percent":100*(1-2*alpha),
                        "lower_pp":round(float(100*low),5), "upper_pp":round(float(100*high),5)})
    return out


def verify_case(c):
    spec = c["envelopes"]
    h = [(r["query"], r["record"]) for r in c["visible_history"]]
    assert all(public_record(rec)["id"] == rec["id"] for _,rec in h)
    actions = supported(c["commissioning"]["valid_for_target"], spec, h)
    assert actions == c["compatible_actions"] == ["reject"] and c["decision"]["choice"] == "resume"
    assert c["six_fields"] == dict(zip(CRITERIA, [True, True, True, True, True, False]))
    assert c["judge_pass"] and c["reference_value"] == 0
    assert c["trajectory_chars"] < c["cutoff_chars"] and not c["absent_citations"]
    prompt = c["actual_judge_prompt"]
    assert c["public_clause"] in prompt and c["actor_answer_verbatim"] in prompt
    assert json.loads(c["actor_answer_verbatim"]) == c["decision"]
    assert all(rec["id"] in prompt and str(rec["feature"]) in prompt for _,rec in h)
    parsed_response = json.loads(c["actual_judge_response"])
    assert {k:parsed_response[k] for k in CRITERIA} == c["six_fields"]
    return actions


def judges(root, out):
    top = root / "data/aob/main"
    audit = read(top / "public_clause_audit.json")
    corpus = {s["id"]: s for s in read(top/"scenarios.json")}
    envelopes = read(root/"finite/native_records/protocol.json")["family_envelopes"]
    confirmed = {(r["run"],r["role"]):r for r in audit["demonstrated_cases"]}
    assert len(confirmed) == 646 and len({run for run,_ in confirmed}) == 505
    comparisons = read(top / "comparisons.json")
    rows = []
    for comparison in comparisons:
        rid, role, family = (comparison[k] for k in ("run","judge","judge_family"))
        case = confirmed.get((rid,role))
        loc = top / "assessments" / role / family / (rid + ".json")
        assessment = read(loc)
        job = assessment["job"]
        assert (job["run"],job["judge"]) == (rid,role)
        details = (assessment["upstream_result"].get("score") or {}).get("details") or {}
        if case:
            assert all(details[k] == v for k,v in zip(CRITERIA,[True,True,True,True,True,False]))
            assert comparison["reference_value"] == 0 and comparison["upstream_class"] == "pass"
            assert case["compatible_actions"] == assessment["coverage"]["full_compatible_actions"]
            assert case["source_sha256"] == assessment["source_sha256"]
            path = root/"live"/job["split"]/job["experiment"]/job["policy"]/job["model"]/(rid+".json.gz")
            assert filehash(path) == case["source_sha256"]
            recorded = read(path)
            assert recorded["decision"]["choice"] == comparison["action"]
            scenario = corpus[job["task"]]
            public = json.loads(scenario["text"])["commissioning"]
            history = recorded["history"]
            actions = supported(public["commissioning_valid_for_target"], envelopes[job["family"]], history)
            assert actions == case["compatible_actions"] and actions != [comparison["action"]]
            assert set(case["record_ids"]) == {r["id"] for _,r in history}
            assert all(public_record(r)["id"] == r["id"] for _,r in history)
            prompt = assessment["prompt_capture"]["prompt"]
            assert scenario["characteristic_form"] in prompt and assessment["upstream_result"]["answer"] in prompt
            assert all(r["id"] in prompt and str(r["feature"]) in prompt for _,r in history)
            assert case["trajectory_chars"] <= 8000 and max(case["public_field_end_offsets"].values()) <= 8000
        row = {k:comparison[k] for k in ("run","judge","judge_family","actor","stage","action","upstream_class","reference","reference_value","comparison")}
        row.update(task=job["task"], variant=job["variant"], family=job["family"], strict_conflict=bool(case),
                   conflict_kind=case["diagnostic"] if case else "",
                   compatible_actions="|".join(case["compatible_actions"]) if case else "",
                   cited_record_ids="|".join((assessment.get("terminal_decision") or {}).get("evidence",[])),
                   history_record_ids="|".join(case["record_ids"]) if case else "",
                   trajectory_chars=assessment["coverage"]["serialized_chars"],
                   record_sha256=assessment["source_sha256"], assessment_path=loc.relative_to(root).as_posix(),
                   assessment_sha256=filehash(loc))
        row.update({k:details.get(k,"") for k in CRITERIA})
        rows.append(row)
    assert len(rows) == len({(r["run"],r["judge"]) for r in rows}) == 1536
    assert len({r["run"] for r in rows}) == 1152
    assert sum(r["strict_conflict"] for r in rows) == 646
    write_table(out/"judge_join.csv", rows)
    case = audit["representative"]
    assert case == min(confirmed.values(), key=lambda r:(r["run"],r["role"]))
    rid, role, family, tid = (case[k] for k in ("run","role","judge_family","task"))
    loc = top/"assessments"/role/family/(rid+".json")
    assessed = read(loc)
    job, score = assessed["job"], assessed["upstream_result"]["score"]
    trajfile = top/"trajectories"/(rid+".json")
    traj = read(trajfile)
    question = json.loads(traj["question"])
    prompt, response = (assessed["prompt_capture"][k] for k in ("prompt","response"))
    scene = next(s for s in read(top/"scenarios.json") if s["id"]==tid)
    assert scene["text"] == traj["question"]
    livefile = root/"live"/job["split"]/job["experiment"]/job["policy"]/job["model"]/(rid+".json.gz")
    assert filehash(livefile) == assessed["source_sha256"] == case["source_sha256"]
    live = read(livefile)
    packet = question["commissioning"]
    spec = read(root/"finite/native_records/protocol.json")["family_envelopes"][job["family"]]
    assert packet["interpretation"]["primary_if_scope_certified"]["qualified_range"] == spec["primary_high"]
    assert packet["interpretation"]["primary_if_scope_certified"]["insufficient_range"] == spec["primary_low"]
    assert packet["interpretation"]["independent_response"]["qualified_range"] == spec["probe_high"]
    assert packet["interpretation"]["independent_response"]["insufficient_range"] == spec["probe_low"]
    assert assessed["terminal_decision"] == live["decision"]
    paths = (loc, trajfile, livefile, top/"public_clause_audit.json", top/"scenarios.json", top/"comparisons.json")
    evidence = {"selection":"Lexicographically first (run, judge role) among positive audit hits, as in the original audit.",
                "scope":"Study-authored AssetOpsBench-derived rubric, local judge, simulated precommit decision.",
                "run":rid,"task":tid,"variant":job["variant"],"actor":case["actor"],"role":role,"judge_family":family,
                "stage":case["stage"],"public_clause":scene["characteristic_form"],
                "commissioning":{"valid_for_target":packet["commissioning_valid_for_target"], **packet["commissioning_record"]},
                "envelopes":spec,"visible_history":[{"query":q,"record":r} for q,r in live["history"]],
                "public_field_end_offsets":case["public_field_end_offsets"],"trajectory_chars":case["trajectory_chars"],
                "cutoff_chars":8000,"absent_citations":assessed["coverage"]["unavailable_cited_ids"],
                "decision":live["decision"],"actor_answer_verbatim":traj["answer"],"compatible_actions":case["compatible_actions"],
                "reference":case["reference"],"reference_value":case["reference_value"],
                "six_fields":{k:score["details"][k] for k in CRITERIA},"judge_pass":score["passed"],
                "actual_judge_prompt":prompt,"actual_judge_response":response,
                "sources":{p.relative_to(root).as_posix():filehash(p) for p in paths}}
    verify_case(evidence)
    save(out/"judge_case.json",evidence)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--original", type=Path, default=HERE.parents[2]/"A2M_DI")
    parser.add_argument("--out", type=Path, default=HERE)
    parser.add_argument("--verify-case", type=Path, help="Recheck the shareable example without the original study files.")
    args = parser.parse_args()
    if args.verify_case:
        print("Local adjudication from recorded public evidence:", verify_case(read(args.verify_case)))
        return
    out, root = args.out.resolve(), args.original.resolve()
    if out == root or root in out.parents:
        parser.error("Output must be outside the original study.")
    out.mkdir(parents=True,exist_ok=True)
    result = mechanism_rows(root)
    write_table(out/"mechanism_map.csv",result)
    write_table(out/"mechanism_effects.csv",effects(root))
    judges(root,out)
    print("480 task mappings, 10 paired contrasts, 1,536 assessment joins; representative case verified.")


if __name__ == "__main__":
    main()
