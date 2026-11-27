"""Fetch primary sources, record exact bytes and evidence-access depth. No credentials needed."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import hashlib
import json
import os
import re
import requests
from bs4 import BeautifulSoup
import fitz
from provider import ROOT, atomic

SOURCES={
"bridge":("Bridge call for participation","https://bench-to-evidence.github.io/","submission|non.archival|december"),
"aob":("Patel et al. AssetOpsBench","https://arxiv.org/pdf/2506.03828v4","evaluation|trajectory|judge"),
"aced":("Chen et al. ACED-Bench","https://arxiv.org/pdf/2610.14381v2","repair|intervention|lever"),
"industrial":("Shyalika et al. IndustryAssetEQA","https://aclanthology.org/2026.acl-industry.49.pdf","provenance|evidence|risk"),
"evidence":("O’Donncha et al. Evidence-Driven Reasoning","https://aclanthology.org/2026.acl-industry.50.pdf","packet|verification|maintenance"),
"ec2":("Golovin, Krause and Ray. Near-Optimal Bayesian Active Learning with Noisy Observations","https://papers.neurips.cc/paper_files/paper/2010/file/1e6e0a04d20f50967c64dac2d639a577-Paper.pdf","equivalence|edge.cut"),
"decision_regions":("Javdani et al. Near Optimal Bayesian Active Learning for Decision Making","https://proceedings.mlr.press/v33/javdani14.pdf","decision region|decision.regions"),
"eced":("Chen et al. Near-optimal Bayesian Active Learning with Correlated and Noisy Tests","https://proceedings.mlr.press/v54/chen17b/chen17b.pdf","correlated|test"),
"agent_spec":("Wang et al. AgentSpec","https://arxiv.org/pdf/2503.18666","runtime|enforcement"),
"scorebounds":("Can Agent Benchmarks Support Their Scores?","https://arxiv.org/pdf/2605.10448","unknown|evidence"),
"tool_sandbox":("ToolSandbox","https://aclanthology.org/2025.findings-naacl.65.pdf","milestone|minefield"),
"eol":("EOL pneumatic pressure and current, version 2","https://data.mendeley.com/datasets/ypzswhhzh9/2","license|licence|pressure"),
"a2m":("JoMinsu-KU A2M, pinned README","https://raw.githubusercontent.com/JoMinsu-KU/A2M/404955f404bd7239c29052325751093d6f5e4eb7/README.md","model context|manufacturing"),
"phmforge":("PHMForge","https://arxiv.org/pdf/2604.01532v3","agent|MCP"),
"diagiq":("DiagnosticIQ","https://arxiv.org/pdf/2605.08614v2","rule|temporal"),
}
def fetch(entry):
    name,(title,url,pattern)=entry
    row={"key":name,"source":url,"title":title}
    try:
        res=requests.get(url,timeout=(15,50)); res.raise_for_status()
        blob=res.content
        row["sha256"]=hashlib.sha256(blob).hexdigest()
        if blob.startswith(b"%PDF"):
            with fitz.open(stream=blob,filetype="pdf") as doc:
                pages=[p.get_text() for p in doc]
                row["pages"]=len(pages)
                row["term_pages"]=[i+1 for i,p in enumerate(pages) if re.search(pattern,p,re.I)][:16]
                row["access"]="full_pdf_retrieved_searchable" if row["term_pages"] else "full_pdf_retrieved_terms_unconfirmed"
                cache=Path(os.getenv("LOCALAPPDATA",Path.home()))/"A2M"/"di-literature"
                cache.mkdir(parents=True,exist_ok=True)
                (cache/(name+".txt")).write_text("\n\n".join(pages),encoding="utf8")
        else:
            text=BeautifulSoup(blob,"html.parser").get_text(" ",strip=True)
            row["access"]="landing_or_project_text"
            row["contains_terms"]=bool(re.search(pattern,text,re.I))
            if name=="bridge":
                row["dec_1_2026"]=bool(re.search(r"December 1,\s*2026",text))
                row["nonarchival"]="non-archival" in text.lower()
                row["lengths"]=[v for v in ("2–4","6–8") if v in text]
    except Exception as exc:
        row["access"]="unavailable";row["error"]=type(exc).__name__+": "+str(exc)[:180]
    return row
if __name__=="__main__":
    with ThreadPoolExecutor(7) as pool:
        data=list(pool.map(fetch,SOURCES.items()))
    atomic(ROOT/"paper"/"sources.json",data)
    print([(r["key"],r["access"]) for r in data])
