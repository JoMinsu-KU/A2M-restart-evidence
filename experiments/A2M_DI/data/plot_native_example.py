"""Time bounds for the public AOB demo, read from individual channel rows."""
import csv
from datetime import datetime
import matplotlib
matplotlib.use("Agg")
import matplotlib.dates as md
import matplotlib.pyplot as plt

from aob_preflight import OUT, read


def plot():
    source=OUT/"native_examples"
    audit=read(source/"time_reference_audit.json")
    with (source/"condenser_flow.csv").open(encoding="utf8",newline="") as f:
        rows=list(csv.DictReader(f))
    t=[datetime.fromisoformat(r["timestamp"]) for r in rows]
    f=[float(r[audit["public_channel"]]) for r in rows]
    ref=datetime.fromisoformat(audit["published_reference_end"])
    last=datetime.fromisoformat(audit["maximum_named_channel_sample"]["timestamp"])
    assert max(t)==last and sum(v>ref for v in t)==audit["channel_records_after_reference_end"]
    fig,(top,ax)=plt.subplots(2,1,sharex=True,figsize=(7.15,3.6),gridspec_kw={"height_ratios":[1.65,1]},layout="constrained")
    top.plot(t,f,color="#1d5b74",linewidth=.55,rasterized=True)
    top.set_ylabel("Condenser flow\n(source units)")
    ax.step(t,list(range(1,len(t)+1)),color="#1d5b74",where="post",linewidth=1.4)
    ax.set_ylabel("Cumulative\nobservations")
    ax.set_xlabel("Measurement time in June 2020")
    ticks=[datetime(2020,6,i) for i in (1,6,11,16,21,26,30)]
    ax.set_xticks(ticks)
    ax.xaxis.set_major_formatter(md.DateFormatter("%b %d"))
    for a in (top,ax):
        a.axvspan(ref,last,alpha=.11,color="#b64c2c")
        a.axvline(ref,color="#a84227",lw=1.1,ls="--")
        a.grid(axis="y",alpha=.17)
        a.spines[["top","right"]].set_visible(False)
        a.margins(x=.012)
    top.text(.005,1.05,"Chiller 6  ·  2,876 observations of the requested flow channel",transform=top.transAxes,fontsize=10.5,weight="bold")
    ax.annotate("435 flow observations after\nthe published end time",xy=(ref,2441),xytext=(datetime(2020,6,11),1600),
                arrowprops={"arrowstyle":"->","color":"#943a24","lw":.9},color="#943a24",fontsize=9,ha="left")
    for suffix in ("png","pdf"):
        fig.savefig(source/("named_channel_timeline."+suffix),dpi=250,bbox_inches="tight")
    plt.close(fig)


if __name__=="__main__":
    plot()
