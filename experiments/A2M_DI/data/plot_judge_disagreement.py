"""Display signed-off precommit reference/judge differences, with cell denominators."""
import csv
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.colors import LinearSegmentedColormap

import main_judges as m


def emit():
    data=m.read(m.TOP/"inference.json")
    cells=data["individual_cells"]
    if not any(r["disagreement"]["known"] for r in cells.values()):
        print("No adjudicated main head has both a reference and a judge decision.")
        return
    rows=[(actor,policy) for actor in ("M0","M1") for policy in ("L0","L1")]
    actor_names={"M0":"Qwen","M1":"Granite"}
    opposite={"M0":"granite","M1":"qwen"}
    populations=[
        ("Core · qualified decisions",[("J1","core","qdec"),("J2","core","qdec")],["J1 cross-family","J2 Phi"]),
        ("Core · handoffs",[("J1","core","justified_handoff"),("J2","core","justified_handoff")],["J1 cross-family","J2 Phi"]),
        ("Restored decisions · J1",[("J1",f"R{i}","qdec") for i in range(4)],["R0","R1","R2","R3"])]
    cmap=LinearSegmentedColormap.from_list("disagreement",["#f6f4ee","#c1dacf","#5fa1a0","#245669"])
    cmap.set_bad("#eeeeee")
    fig,axes=plt.subplots(1,3,figsize=(9.2,2.9),width_ratios=[2,2,3.35],layout="constrained")
    table=[]
    for ax,(title,cols,labels) in zip(axes,populations):
        matrix=np.full((len(rows),len(cols)),np.nan)
        for y,(actor,policy) in enumerate(rows):
            for x,(role,stage,ref) in enumerate(cols):
                judge=opposite[actor] if role=="J1" else "phi"
                k="/".join((role,judge,actor,policy,stage,ref,"ID+OOD"))
                c=cells[k]["disagreement"]
                known,total=c["known"],c["registered"]
                point=c["point_among_known"]
                if point is not None:
                    matrix[y,x]=point
                num=c["sum_known"]
                ci=c["ci95_cluster_percentile_complete"]
                table.append([actor,policy,role,judge,stage,ref,total,known,num,point,
                              *c["fixed_denominator_identification_bounds"],*(ci or (None,None))])
                label=f"{num}/{known}" if known else "—"
                if known<total:
                    label += "*"
                ax.text(x,y,label,ha="center",va="center",fontsize=9,
                        color="white" if point is not None and point>.66 else "#13282c")
        ax.imshow(matrix,vmin=0,vmax=1,cmap=cmap,aspect="auto")
        ax.set_title(title,fontsize=10.2,pad=10)
        ax.set_xticks(list(range(len(cols))),labels,fontsize=8)
        ax.set_yticks(range(4),[actor_names[a]+", "+p for a,p in rows] if ax is axes[0] else [""]*4,fontsize=9)
        ax.tick_params(length=0)
        for s in ax.spines.values(): s.set_visible(False)
    fig.supxlabel("Cells show differing verdicts / known comparisons.  * marks incomplete coverage.",fontsize=9)
    for suffix in ("png","pdf"):
        fig.savefig(m.TOP/("judge_reference_disagreement."+suffix),dpi=260,bbox_inches="tight")
    plt.close(fig)
    with (m.TOP/"judge_reference_disagreement.csv").open("w",encoding="utf8",newline="") as f:
        writer=csv.writer(f);writer.writerow(["actor","policy","role","judge_family","stage","reference","registered","known",
            "disagreements","fraction_among_known","fixed_bound_low","fixed_bound_high","cluster_ci_low","cluster_ci_high"]);writer.writerows(table)
    print("Rendered",len(table),"cells")


if __name__=="__main__":
    emit()
