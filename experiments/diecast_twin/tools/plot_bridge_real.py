"""Plot an archived positive pair from original, unmodified PLC-linked pressure samples."""
import json
from pathlib import Path

import matplotlib.pyplot as plt


ROOT = Path(__file__).resolve().parents[1] / "evidence" / "bridge" / "real"


def draw():
    episodes = json.loads((ROOT / "episodes.json").read_bytes())["episodes"]
    example = next(ep for ep in episodes if ep["mode"] == "valid")
    target = example["context"]
    colors = ("#126579", "#a4432b")
    fig, axes = plt.subplots(1, 2, figsize=(9, 3.75), sharey=True, layout="constrained")
    ordered = sorted(example["candidates"], key=lambda item: item["phase"] != target["phase"])
    for ax, record, color in zip(axes, ordered, colors):
        seconds = [at - record["start"] for at, _ in record["samples"]]
        pressure = [v for _, v in record["samples"]]
        ax.plot(seconds, pressure, marker=".", linewidth=1.7, color=color)
        ax.axhline(record["value"], color=color, linestyle="--", linewidth=1.0, alpha=.7)
        ax.set_title(f"PLC step {record['phase']} · mean {record['value']:.3f} bar",
                     loc="left", fontweight="bold")
        ax.set_xlabel("Seconds since window start")
        ax.set_xlim(0, 0.35)
        ax.spines[["top", "right"]].set_visible(False)
        ax.grid(axis="y", alpha=.18)
    axes[0].set_ylabel("Original line pressure (bar)")
    fig.suptitle("Two plausible readings from different steps on the same machine",
                 x=.025, ha="left", fontweight="bold", fontsize=13)
    fig.savefig(ROOT / "recorded-pressure.png", dpi=185)
    plt.close(fig)


if __name__ == "__main__":
    draw()
