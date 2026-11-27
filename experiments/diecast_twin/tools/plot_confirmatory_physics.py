"""Plot the matched Isaac Sim test responses from the confirmatory manifest."""
import argparse
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D


DEFAULT_PLANT = Path(__file__).resolve().parents[1] / "evidence/confirmatory/plant"
PANELS = (
    ("aggregate_trial", "loadcell_n", "B gripper force", "Force (N)"),
    ("aggregate_trial", "common_nl_min", "Common header inlet", "Flow (NL/min)"),
    ("branch_trial", "aux_nl_min", "A auxiliary branch outlet", "Flow (NL/min)"),
)
CAUSES = {
    "stuck": ("Valve stuck open", "#9e3f28", "--", "s"),
    "overlap": ("Schedule overlap", "#116b78", "-", "o"),
}


def plot(manifest, output):
    records = json.loads(manifest.read_bytes())
    values = {
        (run["layout"], run["variant"], run["cause"], run["trial"]): run["mean_5_6_s"]
        for run in records["runs"]
    }
    variants = [point["variant"] for point in records["operating_points"]]
    style = {
        "font.family": "DejaVu Sans", "font.size": 10,
        "text.color": "#24344b", "axes.labelcolor": "#24344b", "axes.titlecolor": "#172539",
        "axes.spines.top": False, "axes.spines.right": False, "axes.spines.left": False,
        "axes.edgecolor": "#8393a7", "xtick.color": "#52647b", "ytick.color": "#52647b",
        "figure.facecolor": "#ffffff", "savefig.facecolor": "#ffffff",
    }
    with plt.rc_context(style):
        figure, axes = plt.subplots(1, len(PANELS), figsize=(12.2, 4.25), layout="none")
        figure.subplots_adjust(left=.065, right=.977, bottom=.232, top=.688, wspace=.31)
        figure.text(.065, .929, "Retiming the die air blow separates a stuck valve from schedule overlap",
                    weight="bold", size=17)
        figure.text(.065, .871, "Paired Isaac Sim measurements while holding B-line demand fixed",
                    color="#50647c", size=11)
        keys = [
            Line2D([0], [0], label=label, color=color, linestyle=dash, marker=marker, linewidth=2)
            for label, color, dash, marker in CAUSES.values()
        ]
        figure.legend(handles=keys, loc="center left", bbox_to_anchor=(.06, .796),
                      ncols=2, frameon=False)
        for axis, (layout, field, title, ylabel) in zip(axes, PANELS):
            axis.set_title(title, loc="left", weight="bold", pad=10)
            axis.set_ylabel(ylabel, labelpad=7)
            axis.set_axisbelow(True)
            axis.grid(axis="y", color="#e3e9ef", linewidth=.8)
            axis.tick_params(axis="both", length=0, pad=6)
            positions = []
            captions = []
            for index, variant in enumerate(variants):
                x = index * 3
                positions.extend((x, x+1))
                captions.extend(("Before", "After"))
                axis.text(x+.5, -.215, f"Condition {variant}", transform=axis.get_xaxis_transform(),
                          ha="center", color="#52647b", fontsize=9)
                if index:
                    axis.axvline(x-1, color="#e3e9ef", linewidth=.8)
                for cause, (_, color, dash, marker) in CAUSES.items():
                    paired = [values[layout, variant, cause, trial][field] for trial in ("baseline", "retime")]
                    axis.plot((x,x+1), paired, color=color, linestyle=dash, marker=marker,
                              markerfacecolor="white", markeredgewidth=1.6, linewidth=2, markersize=6)
            axis.set_xticks(positions, captions, fontsize=8)
            axis.set_xlim(positions[0]-.34, positions[-1]+.34)
            if field=="loadcell_n":
                axis.axhline(100, color="#8393a7", linestyle=":", linewidth=1.2, zorder=1)
                axis.set_ylim(84,124)
                axis.set_yticks((90,100,110,120))
            elif field=="common_nl_min":
                axis.set_ylim(65,135)
            else:
                axis.set_ylim(-4,70)
        figure.text(.065, .035,
                    "Points are means over 5–6 s (21 samples at 20 Hz). The B hold proof requires every force sample to reach 100 N.",
                    color="#50647c", size=9)
        figure.savefig(output, dpi=230)
        plt.close(figure)


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_PLANT / "manifest.json")
    parser.add_argument("--output", type=Path, default=DEFAULT_PLANT / "matched-retiming.png")
    arguments = parser.parse_args()
    plot(arguments.manifest, arguments.output)
