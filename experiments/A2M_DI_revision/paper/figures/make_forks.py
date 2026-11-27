"""Render the four continuation arms, with horizontal position denoting an arm."""
from pathlib import Path

import matplotlib.pyplot as plt
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch


def render():
    fig, ax = plt.subplots(figsize=(8.0, 2.72))
    fig.subplots_adjust(left=0.012, right=0.988, top=0.98, bottom=0.02)
    ax.set(xlim=(0, 8), ylim=(0, 3.3))
    ax.axis("off")
    ink, blue = "#203346", "#326084"
    centers = [1.04, 3.02, 4.98, 6.96]

    def box(x, y, w, h, fill):
        ax.add_patch(FancyBboxPatch((x-w/2, y-h/2), w, h,
                     boxstyle="round,pad=0.014,rounding_size=0.055",
                     facecolor=fill, edgecolor=blue, linewidth=.9))

    def arrow(x, y, end):
        ax.add_patch(FancyArrowPatch((x, y), (x, end), arrowstyle="-|>",
                     mutation_scale=9, color=blue, linewidth=1))

    def label(x, y, msg, size, **kwargs):
        ax.text(x, y, msg, ha="center", va="center", fontsize=size, color=ink, **kwargs)

    box(4, 2.94, 5.1, .54, "#e1edf4")
    label(4, 2.94, "One checkpoint: same dialogue, first decision and plant state", 9.2)
    ax.plot([4, 4], [2.67, 2.45], color=blue, lw=1)
    ax.plot([centers[0], centers[-1]], [2.45, 2.45], color=blue, lw=1)
    arms = [("R0", "Test notice\nand elapsed time"),
            ("R1", "Notice and fresh\ninstalled-channel value"),
            ("R2", "R1 evidence and\nindependent response"),
            ("R3", "R2 evidence and\npublic interpretation")]
    for x, (arm, detail) in zip(centers, arms):
        arrow(x, 2.45, 2.15)
        box(x, 1.65, 1.83, .97, "#f1f5f8")
        label(x, 1.91, arm, 10.5, fontweight="bold")
        label(x, 1.51, detail, 8.5, linespacing=1.15)
        arrow(x, 1.14, .78)
        box(x, .49, 1.82, .54, "white")
        label(x, .49, "Decide and score", 8.5)
    out = Path(__file__).resolve().parent
    fig.savefig(out / "fork_design.pdf", metadata={"CreationDate": None})
    plt.close(fig)


if __name__ == "__main__":
    render()
