"""Validate the published cohort or launch a new run of its frozen GPT driver."""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path

HERE = Path(__file__).resolve().parent
STUDY = HERE.parent / "A2M_DI"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check_release():
    spec = json.loads((HERE / "reference_protocol.json").read_bytes())
    jobs = json.loads((HERE / "jobs.json").read_bytes())
    canonical = json.dumps(jobs, ensure_ascii=False, sort_keys=True,
                           separators=(",", ":"), allow_nan=False).encode()
    require(hashlib.sha256(canonical).hexdigest() == spec["jobs_sha256"],
            "The job schedule differs from the study lock.")
    for path, expected in [(HERE / "run_gpt12.py", spec["driver_sha256"]),
                           *((STUDY / k, v) for k, v in spec["inputs"].items())]:
        require(hashlib.sha256(path.read_bytes()).hexdigest() == expected,
                f"Locked input differs: {path.name}")
    with (HERE / "published/analysis/episodes.csv").open(encoding="utf-8-sig", newline="") as f:
        episodes = list(csv.DictReader(f))
    expected_ids = {j["run"] for j in jobs}
    require(len(episodes) == len(expected_ids) == len(jobs) == 48 and
            {e["run"] for e in episodes} == expected_ids, "Incomplete episode extract.")
    selected = sum(e["probe"] in e["agent_tools"].split("|") for e in episodes)
    correct = sum(e["action"] == e["expected"] for e in episodes)
    require((selected, correct) == (47, 43), "Recorded episode totals differ.")
    print(f"Verified the frozen driver, five inputs and {len(jobs)} sessions. "
          f"Published episodes: {selected} selected the independent test; "
          f"{correct} proposed the correct action.")


def load_key():
    settings = {}
    env_file = HERE / ".env"
    if env_file.is_file():
        for line in env_file.read_text(encoding="utf-8-sig").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                name, value = line.split("=", 1)
                settings[name.strip()] = value.strip().strip('"').strip("'")
    key = os.environ.get("OPENAI_API_KEY") or settings.get("OPENAI_API_KEY")
    require(key, "Set OPENAI_API_KEY in your environment or in the local .env file.")
    return key


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("check", "prepare", "run"))
    parser.add_argument("--workers", type=int, choices=range(1, 9), default=4)
    args = parser.parse_args()
    check_release()
    if args.command == "check":
        return
    # The frozen driver derives a legacy Windows config path at import time.
    # Its transport obtains the user's key from the portable adapter below.
    os.environ.setdefault("LOCALAPPDATA", str(Path.home() / ".cache"))
    import run_gpt12 as driver
    driver.config = load_key
    if args.command == "prepare":
        driver.prepare()
        print("Run protocol saved to protocol.json.")
    else:
        driver.run_all(args.workers)


if __name__ == "__main__":
    main()
