"""Run the same verified IBM scorer and answer against two pinned reference files."""
from pathlib import Path
import hashlib
import json

import audit_ibm_intervals as audit

HERE = Path(__file__).resolve().parent
PR_SHA = "95c0c3f82d12e778eea4fd39e4898e265f00cf79"


def rescore():
    hashes = {
        "models.py": "760ffeb74d9f2932bb9d41ad0c9684b08a651c073ca1c08f84a5ae715cd44874",
        "scorers/static_json.py": "0e985c09942e8c04bd7d6b5715791829c143e67fbd14eeef4857bab82e3bd45e",
        "proposed_reference.txt": "3cb87962e2c1dc8907e5b7558bacc1b24690a111dd1e16649b150b8e1ac70142",
    }
    for filename, expected in hashes.items():
        data = (HERE / "pinned_ibm" / filename).read_bytes()
        assert hashlib.sha256(data).hexdigest() == expected
    from pinned_ibm.models import Scenario
    from pinned_ibm.scorers.static_json import StaticJsonScorer

    _, files = audit.read_evidence(None)
    case = f"{audit.ROOT}/scenario_3"
    question = files[f"{case}/question.txt"].decode()
    old = files[f"{case}/groundtruth.txt"].decode()
    new = (HERE / "pinned_ibm/proposed_reference.txt").read_bytes().decode()
    trace = json.loads((HERE / "recorded_native_score.json").read_bytes())
    measured = audit.audit(None)["intervals"][0]
    assert {**json.loads(old), "end": measured["computed"]["end"]} == json.loads(new)
    scorer = StaticJsonScorer()
    results = {}
    for revision, gold in [(audit.PIN, old), (PR_SHA, new)]:
        scenario = Scenario(id="3", text=question, expected_answer=gold)
        score = scorer(scenario, trace["answer"], "")
        results[revision] = dict(end=json.loads(gold)["end"], passed=score.passed,
                                 score=score.score, accepted=score.details["accepted_value_matches"],
                                 total=score.details["total_gold_keys"])
    assert results[audit.PIN]["accepted"] == 6 and not results[audit.PIN]["passed"]
    assert results[PR_SHA]["accepted"] == 7 and results[PR_SHA]["passed"]
    return {"scorer_commit": audit.PIN, "answer_sha256": hashlib.sha256(trace["answer"].encode()).hexdigest(),
            "only_changed_field": "end", "results": results}


if __name__ == "__main__":
    print(json.dumps(rescore(), indent=2))
