"""Aggregate logged on-device measurements and the separate exploratory acquisition control."""
from collections import Counter
from pathlib import Path
import random
from statistics import mean, median, quantiles
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

import run_eol_agents as b


def average_rate(rows, attr):
    return sum(int(r[attr]) for r in rows) / len(rows)


def cluster_ci(rows):
    clusters = sorted({r["base"] for r in rows})
    effect = {}
    for c in clusters:
        block = [r for r in rows if r["base"] == c]
        effect[c] = mean([int(v["outcome"]) - int(v["prior_qualified"]) for v in block])
    rng = random.Random(20261125)
    draws = list(effect.values())
    boots = sorted(mean(rng.choices(draws, k=len(draws))) for _ in range(5000))
    return {"clusters": effect, "mean_difference": mean(draws), "ci95_descriptive": [boots[124], boots[4874]]}


def collect():
    main = b.read(b.OUT / "scores.json")
    control = b.read(b.HERE / "eol_control/scores.json")
    cells, resources, variants = {}, {}, {}
    response_ids = set()
    for kind, rows in (("registered", main), ("control", control)):
        folder = b.OUT if kind == "registered" else b.HERE / "eol_control"
        for engine in b.PORT:
            for arm in b.RUNS:
                group = [r for r in rows if r["engine"] == engine and r["arm"] == arm]
                if kind == "control":
                    cells[engine + "/" + arm] = cluster_ci(group)
                counters, times = Counter(), []
                for r in group:
                    raw = b.read(folder / "runs" / engine / arm / (r["task"] + ".json"))
                    times.append(raw.get("elapsed_s", raw.get("seconds")))
                    steps = raw["steps"] if kind == "registered" else [raw["step"]]
                    for step in steps:
                        for a in step["attempts"]:
                            counters["transport_attempts"] += 1
                            if "response" not in a:
                                counters["transport_errors"] += 1
                                continue
                            resp = a["response"]
                            if resp["id"] in response_ids:
                                raise ValueError("duplicate provider response id")
                            response_ids.add(resp["id"])
                            u = resp["usage"]
                            counters["provider_responses"] += 1
                            counters["prompt_tokens"] += u["prompt_tokens"]
                            counters["completion_tokens"] += u["completion_tokens"]
                resources["/".join((kind, engine, arm))] = {
                    **counters, "episode_latency_p50_s": median(times),
                    "episode_latency_p95_s": quantiles(times, n=100, method="inclusive")[94],
                    "sum_episode_seconds": sum(times), "episodes": len(group)}
                for v in sorted({r["variant"] for r in group}):
                    vs = [r for r in group if r["variant"] == v]
                    variants["/".join((kind, engine, arm, v))] = {
                        "n": len(vs), "evidence_qualified": sum(r["qualified"] if kind == "registered" else r["outcome"] for r in vs)}
    assert len(response_ids) == 640
    judged = [b.read(p)["input_capture"] for p in (b.HERE / "aob/archived_local_judge/raw").glob("*.json")]
    judge_usage = {"provider_responses": sum(bool(r.get("raw")) for r in judged),
                   "prompt_tokens": sum(r["input_tokens"] for r in judged),
                   "completion_tokens": sum(r["output_tokens"] for r in judged),
                   "sum_episode_seconds": sum(r["duration_s"] for r in judged)}
    b.write(b.HERE / "eol_agents/resources.json", {"compute": resources, "distinct_eol_provider_ids": len(response_ids),
            "separate_archived_development_judge": judge_usage, "per_token_provider_charge_usd_local": 0,
            "energy_power_and_purchase_price_unmeasured": True, "sum_episode_seconds_includes_overlap_and_is_not_batch_wall_time": True})
    b.write(b.HERE / "eol_control/analysis.json", {"paired_effects": cells, "per_variant": variants,
            "control_selection": "eight base acquisitions fixed before the control and after the original null retrieval observation",
            "qualification": "main requests require all available records read; an empty inventory makes this condition vacuous; all eight no-record requests were correct in each control arm and original arm"})
    return control


def plot(rows):
    fig, ax = plt.subplots(figsize=(6.5, 2.65), constrained_layout=True)
    palette = ["#137681", "#aa4a2f"]
    for i, (engine, arm) in enumerate((("qwen", "L0"), ("qwen", "L1"), ("granite", "L0"), ("granite", "L1"))):
        group = [r for r in rows if r["engine"] == engine and r["arm"] == arm]
        p, c = (100 * average_rate(group, k) for k in ("prior_qualified", "outcome"))
        ax.hlines(3 - i, p, c, color="#bdc8cb", linewidth=2.4)
        for x, color in ((p, palette[0]), (c, palette[1])):
            ax.scatter(x, 3 - i, c=color, s=45, zorder=3)
        ax.text(c + 2.7, 3-i, f"{sum(r['outcome'] for r in group)}/32", va="center", fontsize=9, color=palette[1])
    ticks = ["Qwen, raw records", "Qwen, ledger", "Granite, raw records", "Granite, ledger"]
    ax.set_yticks([3,2,1,0], ticks)
    ax.set_xticks([0,25,50,75,100]); ax.set_xlim(0,109); ax.set_ylim(-.45,3.5)
    ax.set_xlabel("Evidence-qualified decisions (%)")
    ax.spines[["top","right","left"]].set_visible(False)
    ax.tick_params(axis="y", length=0)
    ax.grid(axis="x", alpha=.2, linestyle=":")
    for color, text in zip(palette, ["Autonomous (8/32 in every group)", "All available observations supplied"]):
        ax.scatter([],[],c=color,s=34,label=text)
    ax.legend(loc="upper left", bbox_to_anchor=(-.015,1.28), frameon=False, ncol=2, fontsize=8,
              handletextpad=.25, columnspacing=1)
    for ext in ("png","pdf"):
        fig.savefig(b.HERE / "eol_control" / ("paired_observations." + ext), dpi=250, bbox_inches="tight")
    plt.close(fig)


if __name__ == "__main__":
    plot(collect())
