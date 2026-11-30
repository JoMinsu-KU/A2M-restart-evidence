"""Draw the independent Isaac Sim proof-cell and branch-channel readings used in the report."""
from pathlib import Path
import json
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager

ROOT = Path(__file__).resolve().parents[1]
PHYSICS = ROOT/"evidence/reconfiguration/physics"


def draw():
    font = Path("C:/Windows/Fonts/malgun.ttf")
    if font.is_file():
        font_manager.fontManager.addfont(str(font))
        plt.rcParams["font.family"] = font_manager.FontProperties(fname=str(font)).get_name()
    plt.rcParams.update({"axes.spines.top":False,"axes.spines.right":False,"axes.unicode_minus":False,
                        "axes.edgecolor":"#64748b","font.size":11,"legend.frameon":False})
    fig, axes = plt.subplots(1,2,figsize=(12.6,4.4),layout="constrained")
    def series(name):
        return json.loads((PHYSICS/(name+".json")).read_bytes())["samples"]
    def line(ax,name,channel,label,color,style,xmin,xmax):
        rows = [r for r in series(name) if xmin <= r["t_s"] <= xmax]
        ax.plot([r["t_s"] for r in rows],[r[channel] for r in rows],style,label=label,
                color=color,linewidth=2.2)
    ax = axes[0]
    for name,label,color,style in (("normal_original","정상","#176368","-"),("stuck","밸브 고착","#ba4a28","-"),
                                  ("overlap","부하 중첩","#423789","--")):
        line(ax,name,"loadcell_n",label,color,style,4.8,6.2)
    ax.axhline(100.,c="#555",lw=1,ls=":",label="가상 셀 기준 100 N")
    ax.set(title="같은 파지력 저하",xlabel="시뮬레이션 시간 (s)",ylabel="독립 로드셀 파지력 (N)",ylim=(88,126))
    ax.legend(ncol=2,fontsize=9,loc="upper right")
    ax = axes[1]
    for name,label,color,style in (("overlap_challenge_active","중첩 · 실제 밸브 시험","#176368","-"),
                                  ("overlap_challenge_spare","중첩 · 예비 밸브 시험","#6e7781","--"),
                                  ("stuck_challenge_active","고착 · 실제 밸브 시험","#ba4a28",":")):
        line(ax,name,"aux_nl_min",label,color,style,4.7,6.8)
    for x in (4.75,5.25,5.75,6.25,6.75):
        ax.axvline(x,c="#96a4ab",lw=.6,zorder=0)
    for x,bit in zip((5.,5.5,6.,6.5),"0101"):
        ax.text(x,68,bit,ha="center",fontsize=10,color="#555")
    ax.set(title="같은 시험 명령에 대한 분기 유량 응답",xlabel="시뮬레이션 시간 (s)",ylabel="독립 유량계 (NL/min)",ylim=(-4,74))
    ax.legend(fontsize=8,loc="center right",frameon=True,facecolor="white",framealpha=.94)
    for ax in axes:
        ax.grid(axis="y",color="#e3e6e9",lw=.75)
        ax.set_axisbelow(True)
    fig.savefig(PHYSICS.parent/"physical-proof.png",dpi=180,facecolor="white")
    plt.close(fig)


if __name__=="__main__":
    draw()
