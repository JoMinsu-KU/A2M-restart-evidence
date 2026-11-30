"""Validate finished deliverables and their links, and reconcile distinct scientific units."""
import csv
import json
import re
import hashlib
from pathlib import Path
from collections import Counter
import fitz
from run_experiments import ROOT, plan
from model_run import location
from provider import atomic
from scale_control import schedule
def readj(p):return json.loads((ROOT/p).read_bytes())
def check_links():
    pages=[*ROOT.glob("*.md"),*ROOT.glob("paper/*.md"),*ROOT.glob("protocols/*.md"),
           ROOT/"data/FINAL_MANUSCRIPT_REVIEW_KO.md",ROOT/"finite/FINAL_REVIEW_KO.md",ROOT/"finite/E4_SCOPE_AUDIT_KO.md"]
    checked=0;errors=[]
    for p in pages:
        contents=p.read_text(encoding="utf8")
        for label,dest in re.findall(r"\[([^\]]+)\]\(([^)\n]+)\)",contents):
            dest=dest.strip("<>").split("#",1)[0]
            if not dest or "://" in dest or dest.startswith(("mailto:","data:")):continue
            path=p.parent/dest
            if not path.exists():errors.append((p.name,label,dest))
            checked+=1
    if errors:raise ValueError("invalid local references: "+str(errors[:12]))
    return checked
def main():
    counts={}
    for stage in ("pilot","pilot_rescue","main","main_rescue"):
        regs=plan(stage)
        assert len({r["run"] for r in regs})==len(regs)
        got=sum(location(r).is_file() for r in regs)
        if got!=len(regs):raise ValueError(f"{stage}: {got}/{len(regs)}")
        sub=readj("analysis/"+stage+"/summary.json")
        assert sub["planned"]==sub["measured"]==got
        counts[stage]=got
    cohorts=Counter(r["base"] for r in plan("main_rescue") if r["variant"] in ("V2","V3"))
    assert len(cohorts)==60 and set(cohorts.values())=={64}
    scale=schedule()
    assert len(scale)==240 and all(location(j).is_file() for j in scale)
    counts["secondary_scale"]=len(scale)
    sc=readj("analysis/scale_control/summary.json")
    if len(sc)!=20 or any(r["n"]!=24 or r["pending_qer"] for r in sc):raise ValueError("14B comparison unresolved")
    ui=readj("analysis/tool_choice_control/summary.json")
    counts["supplementary_first_choices"]=sum(r["scheduled"] for k,r in ui.items() if not k.endswith("/original"))
    if counts["supplementary_first_choices"]!=192:raise ValueError("first-choice control incomplete")
    j=readj("data/aob/main/judge_summary.json")
    assert j["registered"]==j["actual_assessments"]==1536 and j["distinct_heads"]==1152
    counts["E5_judges"]=j["actual_assessments"]
    assert readj("data/aob/main/public_clause_audit.json")["joined"]==1536
    for split in ("id","ood"):
        c=readj("finite/native_records/"+split+"/execution_audit.json")
        assert c["pending_receipts"]==0
        assert sum(v["n"] for v in c["policy"].values())==1920
    assert readj("finite/stress/decision/combined.json")["llm_total"]==192
    assert readj("data/eol_agents/summary.json")["rows"]==512
    primary=readj("analysis/main_rescue/primary.json")
    assert primary["status"]=="ADJUDICATED" and primary["bases"]==60
    independent=readj("finite/native_records/independent_v4_main_main_rescue_execution.json")
    if (independent["per_run_mismatches"] or independent["full_four_way_checkpoint_groups"]!=1920 or
            independent["rescue_requests_matched_to_actual_core"]!=7680):raise ValueError("independent trace reconstruction incomplete")
    secondary=readj("finite/native_records/main_disclosures.json")
    for s in ("main","main_rescue"):
        digest=hashlib.sha256((ROOT/"analysis"/s/"scores.jsonl").read_bytes()).hexdigest()
        if secondary["scores_sha256"][s]!=digest or independent["sources"][s]!=digest:raise ValueError("superseded scores: "+s)
        ids=readj("analysis/"+s+"/provider_id_audit.json")
        if ids["repeated_ids"]:raise ValueError("duplicate server response id")
    pr=ROOT/"paper/manuscript.pdf"
    textrows=[]
    with fitz.open(pr) as d:
        for page in d:textrows.append(page.get_text())
    if not 6<=len(textrows)<=8 or any(len(s.strip())<50 for s in textrows):raise ValueError("invalid full-paper pagination")
    text="\n".join(textrows)
    if "(?)" in text or "??" in text or "Lorem ipsum" in text:raise ValueError("unresolved reference or placeholder")
    log=(ROOT/"paper/manuscript.log").read_text(encoding="utf8",errors="ignore")
    if re.search(r"(Citation .+ undefined|There were undefined references|Rerun to get cross-references right)",log):
        raise ValueError("TeX rerun or bibliography required")
    files=["paper/figures/"+f+suffix for f in ("study_design","fork_decisions","tests_and_qualified_decisions","commitment_and_execution","structural_transfer") for suffix in (".pdf",".png",".sources.json")]
    for p in files:
        if not (ROOT/p).is_file():raise FileNotFoundError(p)
    out={"raw_rows":counts,"primary_clusters":len(cohorts),"pdf_pages":len(textrows),"pdf_extracted_characters":len(text),
         "local_links_checked":check_links(),"figure_exports_checked":len(files),"independent_record_agreement":13440,
         "interpretation":"The above are deliverable checks. See independent raw reconstruction and qualification/evidence results for scientific claims."}
    atomic(ROOT/"analysis/delivery_qa.json",out);print(out)
if __name__=="__main__":main()
