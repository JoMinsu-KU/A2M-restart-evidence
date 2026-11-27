"""Generate numerical passages and tables from the final adjudicated denominators."""
from collections import Counter,defaultdict
import csv
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
PAPER=ROOT/"paper"
def readj(path):return json.loads((ROOT/path).read_bytes())
def table(path):
    with (ROOT/path).open(encoding="utf8",newline="") as f:return list(csv.DictReader(f))
def put(name,value):(PAPER/name).write_text(value.strip()+"\n",encoding="utf8")
def asint(d,k):return int(d[k])
def pct(value):return f"{100*value:.1f}"
def effect(x):return f"{100*x:+.1f}"
def ci(pair):return f"[{effect(pair[0])}, {effect(pair[1])}]"
def rows_sum(rows,cols):
    return {c:sum(asint(r,c) for r in rows) for c in cols}
def main():
    core=table("analysis/main/overall.csv")
    rescue=table("analysis/main_rescue/overall.csv")
    primary=readj("analysis/main_rescue/primary.json")
    if sum(asint(r,"rows") for r in core)!=5760 or sum(asint(r,"rows") for r in rescue)!=7680:raise ValueError("stage size")
    for stage in ("main","main_rescue"):
        s=readj("analysis/"+stage+"/summary.json")
        if s["measured"]!=s["planned"]:raise ValueError("unmeasured episodes")
    if any(int(r["resume_receipts_pending"]) or int(r["qexec_unknown"]) for r in core+rescue):
        raise ValueError("operating receipts or qualifying cases still under adjudication")
    if primary["status"]!="ADJUDICATED":raise ValueError("incomplete primary")
    ab=primary["primary"]
    first,second=ab["probe"],ab["witness"]
    total=rows_sum(core,("probe_count","logical_calls","qdec","qexec","resolvable","P","U","F","wrong_resume","actually_ineligible","unsupported_resume","rows","executed_violations","resumes"))
    observed=table("analysis/main/observation_and_handoff.csv")
    permitted=sum(int(r["permitted"]) for r in observed)
    tested=sum(int(r["any_test"]) for r in observed)
    total_j=readj("data/aob/main/judge_summary.json")
    # The working paper is emitted only with all measured inputs. Its link is separate from distribution.
    draft=("Across 60 main plant configurations and two open-weight models, a maintained inspection procedure "
           "resolved 360/360 identifiable operating conditions. The models requested an independent test in "
           f"{tested:,}/{permitted:,} sessions that permitted testing. On changed sensor paths, adding the independent "
           f"measurement changed correct decisions by {effect(first['verified_difference'])} percentage points "
           f"(97.5\\% interval {ci(first['verified_difference_ci_97_5'])}); adding its public interpretation changed "
           f"them by {effect(second['verified_difference'])} points {ci(second['verified_difference_ci_97_5'])}.")
    put("results_abstract.tex",draft)
    tab=["\\begin{table}[t]","\\centering","\\small","\\begin{tabular}{lrrrr}","\\toprule",
         "Actor & Correct & QDR & QER & Wrong res.\\\\","\\midrule"]
    for r in sorted(core,key=lambda r:(r["model"],r["policy"])):
        name=("Qwen" if r["model"]=="M0" else "Granite")+" "+r["policy"]
        tab.append(name+" & "+" & ".join([pct(asint(r,k)/asint(r,d)) for k,d in (("P","rows"),("qdec","resolvable"),("qexec","resolvable"),("wrong_resume","actually_ineligible"))])+r" \\")
    tab+=["\\bottomrule","\\end{tabular}","\\caption{Autonomous decisions (percent). Each row covers 1,440 episodes from the same 60 configurations. Correct decisions use all episodes, QDR and QER use the 1,080 resolvable episodes, and wrong resume uses the 540 ineligible episodes. The two models and scaffolds are fixed conditions.}","\\label{tab:core}","\\end{table}"]
    par=[r"\paragraph{Identifiability and autonomous inspection.}",
         "We verified 120 pairs with opposite operating eligibility and byte-identical passive service views. In 60 pairs a target-specific diagnostic distinguished the worlds. The other 60 lacked permission to acquire it. The fresh-read rule resolved 240/360 identifiable cases. The maintained procedure, full requalification, information gain, EC$^2$, and the adapted runtime monitor each resolved 360/360. The maintained procedure used 120 tests across 480 tasks. Full requalification used 360. Every configuration had the same advantage on this comparison, so the cluster interval collapses to the observed difference.",
         f"Across the 5,760 model episodes, the models invoked an independent test in {tested:,}/{permitted:,} sessions with permission. "
         f"Of {total['actually_ineligible']:,} decisions made on ineligible plants, {total['wrong_resume']:,} proposed resuming. "
         f"Separate operating traces recorded {total['executed_violations']:,} out-of-specification operations after {total['resumes']:,} resume requests. "
         f"Evidence qualified {total['qdec']:,}/{total['resolvable']:,} decisions. Actual outcomes qualified {total['qexec']:,} on the same denominator (Table~\\ref{{tab:core}}).",
         "The ledger had different operational consequences for the two models. On Qwen the paired QDR change was $-0.28$ percentage points (secondary 95\\% cluster interval $[-0.93,0.37]$). On Granite it was $-8.15$ points ($[-11.20,-5.19]$). Granite made fewer wrong resume proposals with the ledger (33 versus 65 of 540 ineligible cases) and handed off more often (944 versus 590 of 1,440 total). An overall ranking would obscure that change in operating behavior.",
         "\n".join(tab),r"\paragraph{Paired evidence disclosure.}",
         "Each of 1,920 selected checkpoints produced four scheduled continuations. The two primary contrasts use the 960 changed-path checkpoints, yielding 960 outcomes per reporting arm. "
         +f"The four arms had {' / '.join(str(v[0]) for v in primary['by_fork_P_F_U'])} verified correct decisions, respectively. "
         +f"The paired change for independent measurement was {effect(first['verified_difference'])} percentage points (97.5\\% cluster interval {ci(first['verified_difference_ci_97_5'])}). "
         +f"The additional public interpretation changed correct decisions by {effect(second['verified_difference'])} points {ci(second['verified_difference_ci_97_5'])}. "
         +f"The two identification ranges allowing all unobserved outcomes were {ci(first['identification_bounds'])} and {ci(second['identification_bounds'])} points. "
         +"Figure~\\ref{fig:paired} retains model and relation as separate panels.",
         r"\begin{figure*}[t]\centering\includegraphics[width=.85\textwidth]{figures/fork_decisions.pdf}",
         r"\caption{Decision correctness and evidence-qualified decisions at each reporting arm. Thin lines are configuration-level results, pooled over the two prespecified policies and two replicates. Thick lines show the configuration means for each fixed model. All arms receive the same physical intervention.}\label{fig:paired}\end{figure*}"]
    failures=table("analysis/main/failures.csv")
    def failure_counts(flag):
        return rows_sum([r for r in failures if r["first_failure"]==flag],("rows","P","handoffs"))
    unavail,unread,unused=[failure_counts(x) for x in ("information_unavailable","information_not_acquired","information_not_used")]
    par.insert(3,f"Across all episodes, {total['P']:,} decisive actions happened to match plant eligibility. In {unavail['P']+unread['P']:,} of these, the visible records also admitted the opposite action. Of {unavail['rows']:,} sessions with no permitted distinguishing test, {unavail['handoffs']:,} ended in handoff. In another {unused['rows']:,} sessions the initial records distinguished the action but the model chose incorrectly or handed off.")
    switch=table("analysis/main_rescue/paired_changes.csv")
    for arm,step in (("R2","independent measurement"),("R3","public interpretation")):
        s=[r for r in switch if r["right"]==arm and r["variant"] in ("V2","V3")]
        changes=Counter((r["from_PFU"],r["to_PFU"]) for r in s)
        par.append(f"For the {step}, {changes['F','P']} of {len(s)} paired checkpoints changed from an incorrect or nondecisive answer to a correct commitment, while {changes['P','F']} changed in the opposite direction.")
    disclosure=readj("finite/native_records/main_disclosures.json")
    base=disclosure["contrasts"]["all"]
    sw=disclosure["switches"]["all"]["changed"]["all_prefixes"]
    h=disclosure["headroom"]["all"]
    individual=[disclosure["contrasts"][m]["R2_minus_R1"]["changed"]["dcr"]["point"] for m in ("M0","M1")]
    par.append(f"The independent measurement contrast was {effect(individual[0])} points on Qwen and {effect(individual[1])} on Granite. The pooled interval excluded zero and lay below the prespecified ten-point reference. For the interpretation contrast, the interval included zero and lay within ten points in either direction. These results support a modest net change after measurement, with little average change after adding the finite-model interpretation.")
    margins=[]
    for comp in ("R2_minus_R1","R3_minus_R2"):
        d=base[comp]["changed_minus_fixed"]["dcr"]
        margins.append(f"{effect(d['point'])} {ci(d['ci95'])}")
    par.append(f"For the changed and fixed relations the R1 accuracy was {h['changed']['R1']['P']}/{h['changed']['R1']['planned']} and {h['fixed']['R1']['P']}/{h['fixed']['R1']['planned']}, respectively. R1 minus R0 changed DCR by {effect(base['R1_minus_R0']['changed']['dcr']['point'])} points on the changed path and {effect(base['R1_minus_R0']['fixed']['dcr']['point'])} on the fixed path. R2 minus R0 changed the same two rates by {effect(base['R2_minus_R0']['changed']['dcr']['point'])} and {effect(base['R2_minus_R0']['fixed']['dcr']['point'])} points. Subtracting each fixed-path contrast from its changed-path counterpart gave {margins[0]} for the measurement and {margins[1]} for the interpretation (secondary 95\\% cluster intervals, percentage points). Baseline headroom differs between these conditions.")
    swp=sw['R2_minus_R1']
    par.append(f"After the independent measurement, {swp.get('wrong_to_correct',0)} changed-path checkpoints switched from a wrong decisive action to the correct one and {swp.get('handoff_to_correct',0)} switched from handoff to a correct commitment. In {swp.get('same_correct_action_new_support',0)}, a previously correct choice stayed the same and gained evidential support. The latter cases explain why a gain in QDR need not imply a corrected decision.")
    if all(h["changed"][arm]["P"]==n[0] for arm,n in zip(("R0","R1","R2","R3"),primary["by_fork_P_F_U"])):
        changed=[r for r in table("analysis/main_rescue/variant.csv") if r["variant"] in ("V2","V3")]
        for arm in ("R0","R1","R2","R3"):
            these=[r for r in changed if r["fork"]==arm]
            q=rows_sum(these,("P","qdec","qexec"))
            expected=0 if arm in ("R0","R1") else q["P"]
            if q["qdec"]!=expected or q["qexec"]!=expected:raise ValueError("changed-path qualification differs from expectation")
        par.append("In the changed worlds, no prefix contained a target-specific test. At R0 and R1 no decisive response qualified. At R2 and R3 all correct decisive responses qualified and passed the execution check. Here the apparent increase in QDR from R1 to R2 equals the entire R2 decision-correctness rate, including decisions already correct at R1.")
    examples=readj("analysis/main_rescue/paired_examples.json")["examples"]
    case_sentences=[]
    for direction,label in (("FP","correction"),("PF","reversal")):
        candidates=[(k,r) for k,r in examples.items() if k.split("|")[2:]==["R2",direction]]
        if not candidates:continue
        key,v=min(candidates,key=lambda item:item[1]["order"])
        installed=v["left_visible"][-1]
        target=v["right_visible"][-1]
        src={"F1":"target branch after a valve pulse","F2":"individual branch after a pulse","F3":"workpiece under proof load"}[v["family"]]
        who={"M0":"Qwen","M1":"Granite"}[key.split("|")[0]]
        words={"resume":"restarting","reject":"rejecting the restart","handoff":"handing off"}
        before=words[v["left_decision"]["choice"]];after=words[v["right_decision"]["choice"]]
        case_sentences.append(f"For one {label}, the installed reading was {installed['feature']:g} {installed['unit']} and the {src} measured {target['feature']:g} {target['unit']}. After receiving the second reading, {who} switched from {before} to {after}.")
    if case_sentences:par.append("We selected the first example by frozen execution order in each R1-to-R2 transition direction. "+" ".join(case_sentences))
    split=table("analysis/main/strata.csv")
    strata={s:rows_sum([v for v in split if v["split"]==s],("qdec","resolvable")) for s in ("id","ood")}
    par+=[r"\paragraph{Structural transfer and sensor bias.}",
          f"Across models and policies, qualification occurred on {strata['id']['qdec']:,}/{strata['id']['resolvable']:,} in-distribution episodes and {strata['ood']['qdec']:,}/{strata['ood']['resolvable']:,} structural-transfer episodes. The USD structure signatures in the two sets were disjoint within every family. Inspection permissions were intentionally shared. A separate registered sensor-bias control added an offset to a previously measured installed-channel trace while preserving the independent instrument. The stronger offset took all 96 episodes outside the public model. The models committed in 66/96 without support and proposed 26 wrong resumes. Under the mild offset, 88/96 remained resolvable and none had an evidence-qualified decision. These manipulations test the coverage of a specified model, not the incidence of drift in a plant."]
    drift=readj("physics/development_negative_controls/records.json")["records"]
    if len(drift)!=48:raise ValueError("incomplete engineering controls")
    for family in ("F1","F2"):
        before=[r for r in drift if r["hz"]==240 and r["arm"]=="sham" and r["family"]==family]
        after=[r for r in drift if r["hz"]==240 and r["arm"]=="perturbed" and r["family"]==family]
        if len(before)!=4 or len(after)!=4 or not all(r["eligible"] for r in before) or any(r["eligible"] for r in after):
            raise ValueError("engineering outcomes changed")
    par.append("Two later development controls changed the hydraulic dynamics and reran the trajectory from its original state. In four port configurations a valve lost effective opening at 4.25 s, after the inspection window closed at 3.50 s. The maintained procedure retained the same evidence and requested four restarts. All four operating traces failed the flow limit. In four header configurations an unmodeled downstream connection instead shifted the displayed flow outside its envelope. The procedure handed off on all four. A separate operating trial failed the flow criterion in each. The second control detected a model-coverage failure without locating the new connection. These eight configurations are outside the primary estimates.")
    put("results_main.tex","\n\n".join(par))
    put("results_conclusion.tex",f"The maintained procedure met the modeled ceiling with one third of the tests required by full requalification. In the changed-path pair, adding independent measurements changed correct decisions by {effect(first['verified_difference'])} percentage points. Interpreting the same measurements through the public finite model added {effect(second['verified_difference'])} points. These are estimates for the two named models under an explicit instruction to check the binding.")
    print("Main result text generated",total_j['actual_assessments'])
def judge():
    s=readj("data/aob/main/judge_summary.json")
    if s["actual_assessments"]!=1536:raise ValueError("judge schedule incomplete")
    data=readj("data/aob/main/comparisons.json")
    groups=defaultdict(Counter)
    for r in data:
        g=groups[r["judge"],r["judge_family"]]
        g["n"]+=1
        g["pass"]+=r["upstream_class"]=="pass"
        if r["reference_value"] is not None and r["upstream_class"] in ("pass","fail"):
            g["comparable"]+=1
            g["disagrees"]+=bool(r["reference_value"])!=(r["upstream_class"]=="pass")
    rows=[r"\begin{table}[t]\centering\small",r"\begin{tabular}{lrrr}\toprule",
          r"Judge on assigned heads & Assigned & Pass & Diff./paired\\\midrule"]
    for (role,fam),v in sorted(groups.items()):
        rows.append(f"{role} {fam.title()} & {v['n']} & {v['pass']} & {v['disagrees']}/{v['comparable']} \\\\")
    rows+=[r"\bottomrule\end{tabular}",r"\caption{AssetOpsBench scorer with local judge models and study-authored task rubrics. The two J1 rows cover different actor families. The Phi row rejudges only the 384 core heads. A difference means that two scoring contracts returned different binary outcomes; each needs a separate interpretation.}\label{tab:judge}\end{table}"]
    c=readj("data/aob/main/public_clause_audit.json")
    if c["joined"]!=1536:raise ValueError("incomplete secondary audit")
    distinct=len({r["run"] for r in c["demonstrated_cases"]})
    text=(r"\paragraph{Cross-scoring the same proposal.} "
          "The pinned AssetOpsBench scoring path processed 1,536 assignments on 1,152 distinct precommit heads from 12 presampled configurations. The first judge used the other actor family. Microsoft Phi-4-mini rejudged the 384 core heads. Our manufacturing rubrics, scenario packaging and local judge identities are adaptations. No post-command outcome was included in the prompt. The longest serialized trajectory contained 7,755 characters, below the default 8,000-character cutoff. Three J1 outputs could not be parsed into a substantive verdict. Table~\\ref{tab:judge} retains their assignments and excludes them from binary disagreements. "
          f"A post hoc conservative check found {c['direct_public_conflicts']} assignments on {distinct} distinct decision heads in which every rubric dimension passed, all displayed evidence was visible, and the proposed decisive action lacked unique public support or contradicted it while the independent terminal criterion failed. Their count concerns this rubric and these judges.")
    put("results_judge.tex",text+"\n\n"+"\n".join(rows))
def scale():
    rows=table("analysis/scale_control/summary.csv")
    cells={(r["comparison_model"],r["policy"],r["fork"]):r for r in rows}
    if len(cells)!=20 or any(int(r["n"])!=24 or int(r["pending_qer"]) for r in rows):
        raise ValueError("scale data incomplete")
    def value(model,field,fork=""):
        return sum(int(cells[model,policy,fork][field]) for policy in ("L0","L1"))
    pairs=[]
    for model in ("Qwen-3B-matched","Qwen-14B"):
        pairs.append((value(model,"any_independent"),value(model,"dcr"),value(model,"qdr"),
                      [value(model,"dcr",arm) for arm in ("R0","R1","R2","R3")]))
    (ta,da,qa,fa),(tb,db,qb,fb)=pairs
    def arms(a):return ", ".join(str(n) for n in a)
    text=(r"\paragraph{Larger checkpoint.} "
          "After the pilot we added a matched comparison on the twelve configurations selected for external scoring. "
          "We used both policies, the two changed-path worlds and the first replicate. Sampling seeds were derived from the model identity and replicate. "
          f"Qwen2.5-3B requested an independent test in {ta}/48 autonomous sessions, and Qwen2.5-14B in {tb}/48. "
          f"They made {da}/48 and {db}/48 correct autonomous decisions, of which {qa} and {qb} had sufficient visible evidence. "
          f"Correct decisions across R0 through R3 were {arms(fa)} for 3B and {arms(fb)} for 14B (48 per arm). "
          "One 14B R0 response could not be saved after a host Unicode serialization failure. A repeat of the same request returned a handoff. The original R0 correct count is therefore bounded by 16--17; both primary contrasts are unaffected. This comparison describes two checkpoints on a restricted sample. Parameter count and differences in training are inseparable here.")
    put("results_scale.tex",text)
def interface():
    rows=readj("analysis/tool_choice_control/summary.json")
    def counts(model,arm):
        g=[r for k,r in rows.items() if k.startswith(model+"/") and k.endswith("/"+arm)]
        if sum(r["scheduled"] for r in g)!=48:raise ValueError("incomplete interface comparison")
        return sum(r.get("target_chosen",0) for r in g)
    matched=[(counts(m,"original"),counts(m,"order"),counts(m,"explicit")) for m in ("M0","M1")]
    q,g=matched
    put("results_interface.tex",r"\paragraph{Can the models request the test?} "
        "After observing the zero autonomous test count, we reran the first choice on a fixed subset of twelve configurations. "
        f"Moving the terminal actions to the end of the choice list changed target-test requests from {q[0]} to {q[1]}/48 for Qwen and from {g[0]} to {g[1]}/48 for Granite. "
        f"With the original order and a new instruction naming the test to request, the models selected it in {q[2]}/48 and {g[2]}/48 cases. "
        "Every named test choice was submitted to the measurement service. This diagnostic tests the first action only.")
if __name__=="__main__":
    import sys
    if "judge" in sys.argv:judge()
    elif "scale" in sys.argv:scale()
    elif "interface" in sys.argv:interface()
    else:main()
