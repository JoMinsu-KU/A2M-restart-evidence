"""Plot preselected development index 0 directly from the unbroken solver logs."""
import gzip
import json
from pathlib import Path
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

HERE=Path(__file__).resolve().parent


def main():
    f,axes=plt.subplots(2,2,figsize=(8.0,5.0),sharex=True,layout="constrained")
    for column,family in enumerate(("F1","F2")):
        for arm,color,style in (("sham","#246a83","-"),("perturbed","#a8442c","--")):
            raw=json.loads(gzip.decompress((HERE/"raw"/f"{family}_0_240_{arm}.json.gz").read_bytes()))
            rows=raw["rows"];steps=raw["steps"]
            label="Unchanged" if arm=="sham" else "Physical challenge"
            axes[0,column].plot([r[1] for r in rows],[r[4] for r in rows],style,c=color,lw=1.8,label=label)
            if family=="F1":
                axes[1,column].plot([r[1] for r in steps],[r[3] for r in steps],style,c=color,lw=1.8)
            else:
                axes[1,column].plot([r[1] for r in rows],[r[5] for r in rows],style,c=color,lw=1.8)
        for ax in axes[:,column]:
            ax.axvspan(1.5,2,color="#467a80",alpha=.10)
            ax.axvline(3.5,color=".55",lw=.8,ls=":")
            ax.axvspan(5.25,5.75,color="black",alpha=.055)
            ax.spines[["top","right"]].set_visible(False)
            ax.grid(axis="y",color=".9",lw=.6)
            ax.tick_params(labelsize=8)
            ax.set_xlim(0,5.75)
        axes[0,column].axhline(1.5 if family=="F1" else 1.1,color=".2",lw=.9,ls=":")
        axes[0,column].set_ylabel("Target flow (L/min)",fontsize=9)
        axes[1,column].set_xlabel("Simulated time (s)",fontsize=9)
    for ax in axes[:,0]:ax.axvline(4.25,color="#a8442c",lw=.85,ls="-.")
    axes[1,1].axhspan(1.9,2.1,color="#246a83",alpha=.12)
    axes[1,0].set_ylabel("Effective valve opening",fontsize=9)
    axes[1,1].set_ylabel("Header flow (L/min)",fontsize=9)
    axes[0,0].set_title("Valve change after inspection",fontsize=11)
    axes[0,1].set_title("Unmodeled downstream connection",fontsize=11)
    handles,labels=axes[0,0].get_legend_handles_labels()
    f.legend(handles,labels,loc="outside lower center",ncol=2,frameon=False,fontsize=9)
    for suffix in ("pdf","png"):f.savefig(HERE/("continuous_controls."+suffix),dpi=320)
    plt.close(f)


if __name__=="__main__":main()
