"""Check an archived judge verdict against its recorded measurements, offline."""
import json
from pathlib import Path

from audit_mechanisms import CRITERIA, public_record, supported


def main():
    path = Path(__file__).with_name("judge_case_excerpt.json")
    case = json.loads(path.read_bytes())
    history = [(observation["query"], observation["record"])
               for observation in case["visible_history"]]
    if any(public_record(record)["id"] != record["id"] for _, record in history):
        raise ValueError("A public measurement differs from its recorded identifier.")
    actions = supported(case["commissioning"]["valid_for_target"], case["envelopes"], history)
    if actions != case["compatible_actions"] or actions != ["reject"]:
        raise ValueError("Measurement-supported actions differ from the case audit.")
    flags = case["six_fields"]
    passed = all(flags[name] for name in CRITERIA if name != "hallucinations") and not flags["hallucinations"]
    if passed != case["judge_pass"] or not passed or case["agent_action"] != "resume":
        raise ValueError("The archived disagreement failed to reproduce.")
    print(f"Run {case['run']}: {len(history)} observations support {actions[0]}; "
          f"the agent chose {case['agent_action']}; the recorded adapted judge passed the answer.")


if __name__ == "__main__":
    main()
