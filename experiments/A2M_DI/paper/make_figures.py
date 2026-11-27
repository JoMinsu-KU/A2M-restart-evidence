"""Export figures from audited machine-readable tables as vector PDF and 360 dpi PNG."""
import csv
import hashlib
import json
from pathlib import Path
import argparse
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch
from matplotlib.lines import Line2D
import numpy as np

ROOT=Path(__file__).resolve().parents[1]
DEST=ROOT/"paper/figures"
DEST.mkdir(parents=True,exist_ok=True)
BLUE="#25577E"
OCHRE="#A65323"
GRAY="#52616C"
TEAL="#187168"
plt.rcParams.update({"font.family":"DejaVu Sans","font.size":9,"axes.spines.top":False,"axes.spines.right":False,
                     "axes.titlelocation":"left","axes.labelcolor":"#233A48","pdf.fonttype":42})
def read(path):
    with path.open(encoding="utf8",newline="") as stream:return list(csv.DictReader(stream))
def export(fig,name,inputs):
    fig.savefig(DEST/(name+".pdf"),bbox_inches="tight",pad_inches=.07)
    fig.savefig(DEST/(name+".png"),dpi=360,bbox_inches="tight",pad_inches=.07)
    plt.close(fig)
    src=[Path(__file__),*inputs]
    (DEST/(name+".sources.json")).write_text(json.dumps({str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in src},indent=2),encoding="utf8")
def architecture():
    fig,ax=plt.subplots(figsize=(7,3.35))
    ax.set(xlim=(0,10),ylim=(0,5));ax.axis("off")
    def node(x,y,w,h,title,body,color):
        ax.add_patch(FancyBboxPatch((x,y),w,h,boxstyle="round,pad=0.05,rounding_size=0.08",ec=color,fc="white",lw=1.3))
        ax.text(x+.13,y+h-.2,title,ha="left",va="top",fontsize=9,fontweight="bold",color=color)
        ax.text(x+.13,y+h-.55,body,ha="left",va="top",fontsize=8,linespacing=1.4)
    def arrow(a,b):
        ax.annotate("",xy=b,xytext=a,arrowprops={"arrowstyle":"->","lw":1.1,"color":GRAY})
    node(.10,3.49,2.54,1.20,"Configured plant","USD flow network\nor PhysX fixture",BLUE)
    node(3.20,3.49,2.74,1.20,"Public inspection","AAS / MCP catalog\nand permitted tests",BLUE)
    node(6.55,3.49,3.22,1.20,"Autonomous decision","Direct LLM or A2M ledger\nResume / reject / hand off",BLUE)
    arrow((2.72,4.1),(3.14,4.1));arrow((6.0,4.1),(6.48,4.1))
    node(.10,1.67,2.55,1.12,"Same checkpoint","Restore state and\napply common test.",TEAL)
    arrow((7.97,3.40),(1.42,2.89))
    for i,(key,txt) in enumerate([("R0","Test notice"),("R1","+ installed\n   sensor"),("R2","+ target\n   sensor"),("R3","+ feasible\n   modes")]):
        node(3.15+i*1.68,1.67,1.49,1.12,key,txt,TEAL)
        if i<3:arrow((4.67+i*1.68,2.22),(4.79+i*1.68,2.22))
    arrow((2.71,2.22),(3.09,2.22))
    ax.text(.10,.82,"Independent evaluation",fontweight="bold",color=OCHRE,fontsize=10)
    ax.text(.10,.41,"Operating-load qualification     |     Support from visible records     |     Outcome after command",fontsize=8)
    arrow((8.2,1.57),(8.2,.83))
    export(fig,"study_design",[ROOT/"tools/plan.py",ROOT/"tools/model_run.py",ROOT/"tools/score_live.py"])
def rates(path):
    records=read(path)
    d={}
    for r in records:
        key=(r["base"],r["relation"],r["model"],r["fork"])
        if key not in d:d[key]=np.zeros(4)
        d[key]+=np.array([float(r["P"]),float(r["rows"]),float(r["qdec"]),float(r["resolvable"])])
    return {k:(v[0]/v[1],v[2]/v[3]) for k,v in d.items() if v[1] and v[3]}
def forks():
    path=ROOT/"analysis/main_rescue/configuration.csv"
    vals=rates(path)
    fig,axs=plt.subplots(2,2,figsize=(7,4.65),sharex=True,sharey=True,layout="constrained")
    arms=["R0","R1","R2","R3"]
    for i,model in enumerate(("M0","M1")):
        for j,relation in enumerate(("fixed","changed")):
            ax=axs[i,j]
            bases=sorted({b for b,r,m,_ in vals if m==model and r==relation})
            d=np.array([[vals[b,relation,model,a] for a in arms] for b in bases])
            for k,col in [(0,BLUE),(1,OCHRE)]:
                for line in d[:,:,k]:ax.plot(range(4),line,c=col,lw=.45,alpha=.06,zorder=1)
                ax.plot(range(4),d[:,:,k].mean(axis=0),marker=("o","s")[k],c=col,lw=2.3,label=("Correct decision (DCR)","Evidence-qualified (QDR)")[k])
            ax.set(xlim=(-.13,3.13),ylim=(-.05,1.05),xticks=range(4),xticklabels=arms,yticks=[0,.25,.5,.75,1])
            ax.set_title(("Qwen2.5-3B","Granite-3.3-2B")[i]+"  /  "+relation+" sensor relation",fontsize=10)
            if j==0:ax.set_ylabel("Fraction")
            ax.grid(axis="y",alpha=.14)
    handles,labels=axs[0,0].get_legend_handles_labels()
    fig.legend(handles,labels,ncol=2,loc="outside lower center",frameon=False)
    export(fig,"fork_decisions",[path,ROOT/"analysis/main_rescue/primary.json"])
def costs():
    src=[ROOT/"analysis/main/overall.csv"]+[ROOT/"finite/native_records"/s/"audit.json" for s in ("id","ood")]
    methods={}
    for path in src[1:]:
        d=json.loads(path.read_bytes())["results"]
        for method,r in d.items():
            vec=methods.setdefault(method,np.zeros(4))
            vec+=np.array([r["physical_probes"],r["tasks"],r["qdec"],r["resolvable"]])
    for r in read(src[0]):
        methods[r["model"]+" "+r["policy"]]=np.array([float(r["probe_count"]),float(r["rows"]),float(r["qdec"]),float(r["resolvable"])])
    fig,ax=plt.subplots(figsize=(6.7,3.25),layout="constrained")
    groups={}
    for key,v in methods.items():
        xy=(round(v[0]/v[1],4),round(v[2]/v[3],4))
        groups.setdefault(xy,[]).append(key)
    model_names={"M0 L0":"Qwen direct","M0 L1":"Qwen ledger","M1 L0":"Granite direct","M1 L1":"Granite ledger"}
    for (x,y),names in sorted(groups.items()):
        color=TEAL if names[0].startswith(("B","C")) else BLUE
        ax.scatter([x],[y],c=color,s=34)
        label=", ".join(model_names.get(name,name) for name in names)
        if names[0].startswith("M0"):
            delta=10 if names[0]=="M0 L0" else -10
            ax.annotate(label,(x,y),xytext=(24,delta),textcoords="offset points",va="center",fontsize=8,
                        arrowprops={"arrowstyle":"-","lw":.7,"color":BLUE})
        else:
            offset=(-3,-12) if y>.95 else (8,0)
            ax.annotate(label,(x,y),xytext=offset,textcoords="offset points",va="center",fontsize=8,
                        ha="right" if x>.7 else "left")
    ax.set(xlabel="Independent tests per scheduled task",ylabel="QDR on resolvable tasks",ylim=(-.08,1.14),xlim=(-.06,max(g[0] for g in groups)+.13))
    ax.grid(alpha=.15)
    export(fig,"tests_and_qualified_decisions",src)
def failures():
    src=ROOT/"analysis/main/overall.csv";rows=sorted(read(src),key=lambda r:(r["model"],r["policy"]))
    fig,axs=plt.subplots(1,2,figsize=(7,2.85),layout="constrained")
    y=np.arange(len(rows))
    axs[0].barh(y+.15,[int(r["qdec"])/int(r["resolvable"]) for r in rows],.28,color=BLUE,label="Qualified decision")
    axs[0].barh(y-.15,[int(r["qexec"])/int(r["resolvable"]) for r in rows],.28,color=TEAL,label="Qualified execution")
    axs[1].barh(y+.15,[int(r["unsupported_resume"])/int(r["rows"]) for r in rows],.28,color=GRAY,label="Unsupported / all episodes")
    axs[1].barh(y-.15,[int(r["wrong_resume"])/int(r["actually_ineligible"]) for r in rows],.28,color=OCHRE,label="Wrong resume / ineligible")
    for j,ax in enumerate(axs):
        ax.set(yticks=y,yticklabels=[("Qwen" if r["model"]=="M0" else "Granite")+" "+r["policy"] for r in rows] if j==0 else [],
               xlim=(0,1),xlabel="Fraction")
        ax.legend(frameon=False,fontsize=7,loc="upper center",bbox_to_anchor=(.5,-.28));ax.grid(axis="x",alpha=.12)
    export(fig,"commitment_and_execution",[src])
def transport():
    path=ROOT/"analysis/main/strata.csv";data=read(path)
    fig,axs=plt.subplots(1,2,figsize=(6.6,2.7),sharey=True,layout="constrained")
    for ax,model in zip(axs,("M0","M1")):
        for i,s in enumerate(("id","ood")):
            vals=[]
            for f in ("F1","F2","F3"):
                rows=[r for r in data if r["model"]==model and r["split"]==s and r["family"]==f]
                vals.append(sum(int(r["qdec"]) for r in rows)/sum(int(r["resolvable"]) for r in rows))
            ax.bar(np.arange(3)+(-.17,.17)[i],vals,.31,color=(BLUE,TEAL)[i],label=("ID","Structural OOD")[i])
        ax.set(xticks=range(3),xticklabels=["Ports","Header","Fixture"],ylim=(0,1))
        ax.set_title("Qwen2.5-3B" if model=="M0" else "Granite-3.3-2B");ax.grid(axis="y",alpha=.13)
    axs[0].set_ylabel("Qualified decisions");axs[1].legend(frameon=False,fontsize=8)
    export(fig,"structural_transfer",[path])
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--design-only",action="store_true")
    a=p.parse_args();architecture()
    if not a.design_only:forks();costs();failures();transport()
