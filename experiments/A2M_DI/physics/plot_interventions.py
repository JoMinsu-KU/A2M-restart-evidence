"""Publication figure from the first preassigned ID base in each family."""
from pathlib import Path
import json
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.ticker import MaxNLocator

from config import ROOT,load,parameters,task_id


def main():
    figure,axs=plt.subplots(3,3,figsize=(8.2,6.3),layout="constrained")
    colors=("#216487","#b44a2d")
    names=("F1 · Port reassignment","F2 · Header aggregation","F3 · Fixture contact")
    source={}
    for i,f in enumerate(("F1","F2","F3")):
        base=parameters("id",f,0)["base"]
        source[f]=[]
        for v,color,style in zip((2,3),colors,("-","--")):
            uid=task_id(base,v)
            p=load(ROOT/"observations/id"/(uid+".json"))
            truth=load(ROOT/"private/labels/id"/(uid+".json"))
            source[f].append({"task":uid,"variant":v,"detached_sha256":truth["physical_source_sha256"]})
            q=p["passive"]["observations"]+p["fresh_core"]["observations"]
            axs[i,0].plot([r[0] for r in q],[r[1] for r in q],style,color=color,lw=1.7)
            raw=p["probe"]; ref=raw.get("reference_position_mm",0.)
            axs[i,1].plot([r[0] for r in raw["observations"]],[r[1]-ref for r in raw["observations"]],
                          style,color=color,lw=1.7)
            detached=load(ROOT/truth["raw_relative"])
            field=detached["field"].index("coupon_mm" if f=="F3" else "target_lpm")
            op=[r for r in detached["rows"] if 500<=r[0]<=575]
            axs[i,2].plot([r[1] for r in op],[r[field] for r in op],style,color=color,lw=1.7)
        for ax in axs[i]:
            ax.grid(axis="y",color=".9",linewidth=.6)
            ax.spines[["right","top"]].set_visible(False)
            ax.tick_params(labelsize=8)
            ax.yaxis.set_major_locator(MaxNLocator(4))
            ax.xaxis.set_major_locator(MaxNLocator(4))
        axs[i,2].axhline(truth["threshold"],color=".3",ls=":",lw=1.)
        axs[i,2].axvspan(5.25,5.75,color=".5",alpha=.08)
        axs[i,0].set_ylabel(names[i]+"\n"+("Commanded pressure (bar)" if f=="F3" else "Flow (L/min)"),fontsize=9)
        axs[i,1].set_ylabel("Displacement change (mm)" if f=="F3" else "Port flow (L/min)",fontsize=8)
        axs[i,2].set_ylabel("Displacement (mm)" if f=="F3" else "Target flow (L/min)",fontsize=8)
        center=q[-1][1]
        axs[i,0].set_ylim(center-.25,center+.25)
    for ax,title in zip(axs[0],("Passive observations","Independent physical test","Separate operating trial")):
        ax.set_title(title,fontsize=11)
    for ax in axs[-1]:ax.set_xlabel("Simulated time (s)",fontsize=9)
    legend=[Line2D([0],[0],color=colors[0],lw=2,label="Eligible"),
            Line2D([0],[0],color=colors[1],lw=2,ls="--",label="Ineligible"),
            Line2D([0],[0],color=".3",lw=1,ls=":",label="Operating threshold")]
    figure.legend(handles=legend,loc="outside lower center",ncol=3,frameon=False,fontsize=9)
    dest=ROOT/"figures";dest.mkdir(exist_ok=True)
    for ext in ("pdf","png"):figure.savefig(dest/("paired_interventions."+ext),dpi=360)
    plt.close(figure)
    (dest/"paired_interventions.sources.json").write_text(json.dumps(source,indent=2),encoding="utf8")


if __name__=="__main__":main()
