"""Exercise E5 serialization and visibility on unrelated completed development heads."""
import argparse
from collections import Counter
import gzip
import json
from pathlib import Path
import sys

import main_judges as plan


def test(checkout):
    sys.path.insert(0, str(checkout / "src"))
    sys.path.insert(0, str(plan.BASE))
    from evaluation.evaluator import _trajectory_to_text
    from evaluation.models import Scenario, PersistedTrajectory
    counts = Counter()
    for p in (plan.BASE / "live/dev").rglob("*.gz"):
        raw = json.loads(gzip.decompress(p.read_bytes()))
        if raw["status"] != "completed":
            continue
        j = raw["job"]
        messages = raw["attempts"][-1]["request"]["messages"]
        head = raw["attempts"][-1]["attempts"][-1]["provider"]["choices"][0]["message"]["content"]
        s = Scenario(id=j["task"], type="test", text=messages[1]["content"], characteristic_form=plan.RUBRIC)
        t = PersistedTrajectory.from_raw({"run_id": j["run"], "scenario_id": j["task"], "model": j["model"],
            "runner": j["policy"], "question": s.text, "answer": head,
            "trajectory": {"public_prefix_messages": messages, "turns": []}})
        o = plan.read(plan.BASE / "physics/observations/dev" / (j["task"] + ".json"))
        cov = plan.visible_history(s, t, raw["history"], j["family"], o)
        assert cov["serialized_chars"] == len(_trajectory_to_text(t))
        assert json.loads(head) == raw["decision"]
        counts[j["experiment"]] += 1
        counts["traces_with_truncation"] += cov["serialized_chars"] > 8000
        counts["records_checked"] += len(raw["history"])
    if not counts["core"]:
        raise ValueError("no real completed development head")
    plan.save(plan.HERE / "aob/main_judge_dev_validation.json", {"development_only": counts, "judge_calls": 0})
    print(dict(counts))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("checkout", type=Path)
    test(p.parse_args().checkout)
