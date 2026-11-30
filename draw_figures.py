"""Rebuild the manuscript's vector figures from the accompanying data extracts."""
import csv
import json
from collections import Counter
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.patches import FancyArrowPatch
from matplotlib.ticker import FixedLocator

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"
INK = "#191919"
SUB = "#424242"
RULE = "#999999"
GRID = "#dedede"
SCORE_WINDOW = "#ededed"
DASHED = (0, (5.0, 2.4))
DOTTED = (0, (1.05, 2.25))
WIDTH = 7.00

plt.rcParams.update({"font.family":"STIXGeneral","font.size":10,"text.color":INK,
                     "axes.labelcolor":INK,"xtick.color":SUB,"ytick.color":SUB,
                     "pdf.fonttype":42,"ps.fonttype":42,"axes.unicode_minus":False,
                     "figure.facecolor":"white","axes.facecolor":"white"})


def canvas(height):
    fig = plt.figure(figsize=(WIDTH,height),dpi=144)
    ax = fig.add_axes([0,0,1,1],xlim=(0,WIDTH),ylim=(0,height))
    ax.axis("off")
    return fig,ax


def label(ax,x,y,s,*,size=10,bold=False,color=INK,ha="left",va="center",**kwargs):
    return ax.text(x,y,s,fontsize=max(10,size),color=color,ha=ha,va=va,
                   fontweight="bold" if bold else "normal",**kwargs)


def line(ax,x1,y1,x2,y2,color=RULE,lw=.8,z=1):
    ax.plot([x1,x2],[y1,y2],color=color,linewidth=lw,solid_capstyle="butt",zorder=z)


def arrow(ax,p1,p2):
    ax.add_patch(FancyArrowPatch(p1,p2,arrowstyle="-|>",mutation_scale=7.6,
                                 linewidth=.9,shrinkA=0,shrinkB=0,color=SUB))


def save(fig,name):
    fig.savefig(HERE / (name+".pdf"),metadata={"CreationDate":None,"Title":name.replace("_"," ")})
    plt.close(fig)


def fork_design():
    fig,ax=canvas(1.99)
    # All four branches leave the same checkpoint. Nothing connects adjacent arms.
    label(ax,.02,1.86,"Shared checkpoint",bold=True,size=10)
    label(ax,2.38,1.86,"Report disclosed",bold=True,size=10)
    label(ax,5.90,1.86,"Model output",bold=True,size=10)
    line(ax,.02,1.70,6.97,1.70,lw=.7)
    label(ax,.03,1.13,"Same dialogue and\ninitial decision",size=9.1,linespacing=1.27)
    label(ax,.03,.63,"Same physical test\nand settling time",size=8.6,color=SUB,linespacing=1.27)
    ys=(1.49,1.10,.71,.32)
    arms=[("R0","Test notice and elapsed time"),
          ("R1","R0 + fresh installed-channel reading"),
          ("R2","R1 + independent test response"),
          ("R3","R2 + public-model interpretation")]
    mid=(ys[0]+ys[-1])/2
    line(ax,1.51,mid,1.79,mid,color=SUB)
    line(ax,1.79,ys[-1],1.79,ys[0],color=SUB)
    for (arm,detail),y in zip(arms,ys):
        arrow(ax,(1.79,y),(2.01,y))
        label(ax,2.23,y,arm,bold=True,ha="center")
        label(ax,2.48,y,detail,size=8.8)
        arrow(ax,(5.50,y),(5.79,y))
        label(ax,5.90,y,"Final action",size=8.8)
    save(fig,"fork_design")


def outcome_data():
    with (DATA/"paired_checkpoints.csv").open(encoding="utf-8-sig",newline="") as fp:
        pairs=list(csv.DictReader(fp))
    keys=("base","variant","model","policy","repeat")
    if len(pairs)!=960 or len({tuple(r[k] for k in keys) for r in pairs})!=960:
        raise ValueError("Expected 960 unique scheduled pairs")
    cells=Counter((int(r["R1_correct"]),int(r["R2_correct"])) for r in pairs)
    if [cells[1,1],cells[1,0],cells[0,1],cells[0,0]] != [278,188,236,258]:
        raise ValueError("Unexpected action transition table")
    with (DATA/"configuration_counts.csv").open(encoding="utf-8-sig",newline="") as fp:
        counts=list(csv.DictReader(fp))
    if len(counts)!=60 or sum(int(r["checkpoints_per_arm"]) for r in counts)!=960:
        raise ValueError("Configuration denominator")
    if [sum(int(r[arm+"_correct"]) for r in counts) for arm in ("R0","R1","R2","R3")]!=[461,466,514,520]:
        raise ValueError("Arm totals")
    with (DATA/"mechanism_effects.csv").open(encoding="utf-8-sig",newline="") as fp:
        primary=next(r for r in csv.DictReader(fp) if r["scope"]=="primary" and r["earlier"]=="R1" and r["later"]=="R2")
    with (DATA/"changed_scores.csv").open(encoding="utf-8-sig",newline="") as fp:
        totals={r["arm"]:r for r in csv.DictReader(fp)}
    recorded=[(int(totals[k]["correct"]),int(totals[k]["qualified"])) for k in ("R1","R2")]
    if recorded != [(466,0),(514,514)] or any(int(r["resolved"])!=960 for r in totals.values()):
        raise ValueError("Evidence qualification check")
    restarts = {}
    for variant,expected in (("V2",(113,338)),("V3",(122,302))):
        state = [r for r in pairs if r["variant"]==variant]
        counts = tuple(sum(r[a+"_action"]=="resume" for r in state) for a in ("R1","R2"))
        if len(state)!=480 or counts!=expected: raise ValueError("Restart requests by operating state")
        restarts[variant] = (len(state),*counts)
    return cells,primary,recorded,restarts


def decision_changes():
    cells,primary,recorded,restarts=outcome_data()
    extension=1.17
    fig,ax=canvas(2.13+extension)
    ax.set_ylim(-extension,2.13)
    label(ax,.03,1.99,"(a)  Paired decisions",size=11,bold=True)
    label(ax,3.48,1.99,"(b)  Change in score",size=11,bold=True)
    line(ax,3.30,.14,3.30,1.92,color=GRID,lw=.7)
    cx=[1.65,2.64]; cy=[1.00,.41]
    label(ax,2.14,1.66,"With independent reading (R2)",ha="center",size=8.7)
    for x,s in zip(cx,("Correct","Other")):
        label(ax,x,1.40,s,ha="center",size=8.6,bold=True)
    label(ax,.03,1.42,"Installed",size=8.6)
    label(ax,.03,1.23,"reading (R1)",size=8.6)
    for y,s in zip(cy,("Correct","Other")):
        label(ax,1.02,y,s,ha="right",size=8.5,bold=True)
    line(ax,1.14,1.26,3.13,1.26,color=SUB,lw=.8)
    line(ax,1.14,.705,3.13,.705,color=GRID,lw=.6)
    line(ax,1.14,.13,3.13,.13,color=SUB,lw=.8)
    for i,row in enumerate((1,0)):
        for j,col in enumerate((1,0)):
            x,y=cx[j],cy[i]
            label(ax,x,y,str(cells[row,col]),size=17,bold=True,ha="center")
    n=sum(cells.values()); r1=cells[1,1]+cells[1,0]; r2=cells[1,1]+cells[0,1]
    qual1,qual2 = recorded[0][1],recorded[1][1]
    actions=100*(r2-r1)/n; evidence=100*(qual2-qual1)/n
    if abs(actions-float(primary["difference_pp"]))>1e-9:raise ValueError("Contrast mismatch")
    x0=3.51; unit=.0455
    for y,val,name,detail in [(1.14,actions,"Correct decisions",f"{r1} to {r2} of {n}"),
                              (.48,evidence,"Evidence-qualified decisions",f"{qual1} to {qual2} of {n}")]:
        label(ax,x0,y+.40,name,size=9.3,bold=True)
        label(ax,x0,y+.205,detail,color=SUB,size=8.4)
        line(ax,x0,y,x0+val*unit,y,color=INK,lw=3.8)
        label(ax,x0+val*unit+.12,y,f"+{val:.2f} pp",bold=True,size=9.05,
              bbox=dict(facecolor="white",edgecolor="none",pad=.55))
    line(ax,x0,.267,x0+60*unit,.267,color=RULE,lw=.6)
    for tick in (0,20,40,60):
        x=x0+tick*unit
        line(ax,x,.267,x,.225,color=RULE,lw=.6)
        label(ax,x,.115,str(tick),ha="center",color=SUB)
    line(ax,.025,-.015,6.96,-.015,color=RULE,lw=.65)
    label(ax,.03,-.17,"(c)  Restart requests by operating eligibility",size=11,bold=True)
    label(ax,6.94,-.17,"480 checkpoints per group and arm",color=SUB,ha="right")
    xstart,span=1.55,4.55
    for variant,state,y in (("V2","Eligible",-.48),("V3","Ineligible",-.77)):
        den,first,last = restarts[variant]
        x1=xstart+span*first/den
        x2=xstart+span*last/den
        label(ax,.03,y,state,bold=True)
        line(ax,x1,y,x2,y,color=SUB,lw=1.2)
        ax.plot(x1,y,marker="o",markersize=5.7,markerfacecolor="white",markeredgecolor=INK,markeredgewidth=1.15)
        ax.plot(x2,y,marker="o",markersize=5.7,markerfacecolor=INK,markeredgecolor=INK)
        label(ax,x1-.10,y,f"R1  {first} ({100*first/den:.1f}%)",ha="right")
        label(ax,x2+.10,y,f"R2  {last} ({100*last/den:.1f}%)",bold=True)
    line(ax,xstart,-.94,xstart+span,-.94,color=RULE,lw=.65)
    for percent in (0,25,50,75,100):
        x=xstart+span*percent/100
        line(ax,x,-.94,x,-.98,color=RULE,lw=.65)
        label(ax,x,-1.075,f"{percent}%",ha="center",color=SUB)
    save(fig,"decision_changes")


def plant_measurements():
    data=json.loads((DATA/"plant_measurements.json").read_bytes())
    fig=plt.figure(figsize=(WIDTH,3.66))
    xpos=(.211,.490,.770);width=.209
    ypos=(.663,.414,.165);height=.162
    names=[("F1","Reconnected\nport"),("F2","Shared\nheader"),("F3","Workpiece\nfixture")]
    headings=["Installed channel","Independent test","Operating trial"]
    for xc,title in zip(xpos,headings):
        fig.text(xc+width/2,.899,title,ha="center",va="center",fontsize=10.5,fontweight="bold")
    for i,(family,name) in enumerate(names):
        yy=ypos[i]; pair=data[family]
        fig.text(.009,yy+.117,family,fontsize=11,fontweight="bold")
        fig.text(.009,yy+.056,name,fontsize=10,linespacing=1.12,va="center")
        for j,(xc,stage) in enumerate(zip(xpos,("installed","probe","operation"))):
            ax=fig.add_axes([xc,yy,width,height])
            if j==2:
                ax.axvspan(5.25,5.75,color=SCORE_WINDOW,lw=0,zorder=0)
                ax.axhline(pair[0]["threshold"],color=SUB,lw=1.05,
                           linestyle=DOTTED,zorder=2)
            for idx,entry in enumerate(pair):
                if j==0 and idx:continue
                v=entry[stage];x,y=zip(*v)
                markers = {}
                if j==0:
                    markers = dict(marker="s",markevery=[len(x)//6,len(x)//2,5*len(x)//6],
                                   markersize=3.2,markerfacecolor="white",markeredgewidth=.9)
                ax.plot(x,y,color=SUB if j==0 else INK,lw=1.25 if j==0 else 1.45,
                        linestyle="-" if idx==0 else DASHED,zorder=3,clip_on=True,**markers)
            if j==0:
                limits,ticks = ((1.72,2.25),(1.8,2.0,2.2)) if i<2 else ((4.68,5.22),(4.7,4.9,5.1))
            elif i<2:
                limits,ticks=((-0.12,2.19),(0,1,2))
            elif j==1:
                limits,ticks=((-0.38,4.5),(0,2,4))
            else:
                limits,ticks=((-0.9,13),(0,6,12))
            ax.set_ylim(limits);ax.yaxis.set_major_locator(FixedLocator(ticks))
            xlimits=((1.00,1.50),(1.50,2.00),(5.0,5.75))[j]
            xticks=((1.0,1.25,1.50),(1.50,1.75,2.00),(5.00,5.25,5.75))[j]
            ax.set_xlim(xlimits);ax.xaxis.set_major_locator(FixedLocator(xticks))
            ax.tick_params(axis="both",length=2.3,pad=2.5,width=.65,labelsize=10)
            if i<2:ax.tick_params(axis="x",labelbottom=False)
            ax.set_ylabel("L/min" if i<2 else ("bar" if j==0 else "mm"),fontsize=10,labelpad=2.1)
            ax.spines[["top","right"]].set_visible(False)
            for sp in ("left","bottom"):
                ax.spines[sp].set_color(RULE);ax.spines[sp].set_linewidth(.65)
            ax.set_axisbelow(True)
            ax.grid(axis="y",color=GRID,lw=.5,zorder=0)
    fig.text(.597,.045,"Simulated time (s)",ha="center",va="center",fontsize=10)
    legend=[Line2D([],[],lw=1.25,color=SUB,marker="s",markersize=3.2,markerfacecolor="white",
                   markeredgewidth=.9,label="Shared indication"),
            Line2D([],[],lw=1.45,color=INK,label="Eligible"),
            Line2D([],[],lw=1.45,color=INK,ls=DASHED,label="Ineligible"),
            Line2D([],[],lw=1.05,color=SUB,ls=DOTTED,label="Operating limit")]
    fig.legend(handles=legend,ncol=4,loc="upper center",bbox_to_anchor=(.53,1.012),frameon=False,
               handlelength=1.85,handletextpad=.4,columnspacing=1.35,fontsize=10)
    save(fig,"plant_measurements")


if __name__=="__main__":
    fork_design()
    decision_changes()
    plant_measurements()
