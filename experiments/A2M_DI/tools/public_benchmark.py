"""Build the research-data release candidate from audited files, without internal correspondence."""
import csv
import gzip
import hashlib
import io
import json
from pathlib import Path
import re
from zipfile import ZipFile, ZipInfo, ZIP_STORED, ZIP_DEFLATED
from package_manifest import ROOT, OUT

DATA={"eol","eol_agents","eol_control","sources","aob"}
ANALYSIS={"main","main_rescue","pilot","pilot_rescue","scale_control","tool_choice_control"}
ACTORS={"pilot","id","ood"}
TOKEN=re.compile(rb"(?:sk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{32,}|gh[pousr]_[A-Za-z0-9_]{30,}|-----BEGIN (?:RSA |OPENSSH )?PRIVATE KEY-----)")
LOCAL=re.compile(rb"(?i)[A-Z]:[\\/]+Users[\\/]+(?!Public(?:[\\/]|$)|<|%|\{)[^\\/\s\"']+[\\/]")
CONTACT=re.compile(rb"(?i)[a-z0-9._+-]+@(?:gmail|naver|daum)\.(?:com|net)")
TEXT={".py",".json",".jsonl",".csv",".usda",".txt",".gz"}

def selected(path):
    parts=Path(path).parts
    group=parts[0]
    if path=="requirements-analysis.txt":return True
    if len(parts)<2:return False
    ext=Path(path).suffix.lower()
    if ext in (".log",".stop",".bat",".md",".bbl",".aux",".blg"):return False
    if group in ("registry","finite","physics","protocols"):
        return ext in TEXT|{".pdf",".png",".mp4",".npz",".npy",".usd",".usdc"}
    if group in ("tools","a2m_reval"):return ext==".py"
    if group=="configs":return ext==".json"
    if group in ("live","responses"):return parts[1] in ACTORS
    if group=="analysis":return parts[1] in ANALYSIS
    if group=="data":
        if len(parts)==2:return ext==".py" or parts[1]=="holdout_protocol.json"
        if parts[1] not in DATA:return False
        if parts[1]=="aob" and len(parts)>3 and parts[2] not in ("main","native_examples","phi_inputs"):return False
        return ext in TEXT|{".pdf",".png",".zip"}
    if group=="paper":return (parts[1]=="figures" or parts[1] in ("manuscript.pdf","references.bib","sources.json"))
    return False

def content_safe(name,data):
    if Path(name).suffix.lower() not in TEXT:return True
    if name.endswith(".gz"):data=gzip.decompress(data)
    return not (TOKEN.search(data) or LOCAL.search(data) or CONTACT.search(data))

README="""# Sensor-scope restart benchmark

This research-data release candidate contains simulation-only actors, original raw response histories, measurement records, decision and postcondition labels, primary analysis and supplementary controls. It retains the reference labels needed for offline scoring. Limit access to the observation service when obtaining new actor responses.

Use Python 3.12. From A2M_DI install requirements-analysis.txt, then run the following with the existing stored outputs.

    python -B tools/score_live.py main
    python -B tools/score_live.py main_rescue
    python -B tools/arm_analysis.py main main_rescue
    python -B finite/check_live_primary.py main main_rescue --require-execution
    python -B finite/disclosures.py

The sibling diecast_twin tree supplies the unmodified MCP client, deployment-independent EOL parser dependencies, the old acquisition exclusion manifest and the traceable AAS schema. The full private working archive and prior unpublished documents are outside this release. The model weights and NVIDIA Isaac Sim 4.5 have separate distribution terms and are not bundled. The full-paper PDF describes the physics, fixed model identities, statistical units and evidence limits. The project maintained local freezes; no third-party preregistration is asserted.

The public EOL recordings are from Strzinar and colleagues, Mendeley Data v2, DOI 10.17632/ypzswhhzh9.2 (CC BY 4.0). The AAS JSON schema is credited to IDTA (CC BY 4.0). Upstream AssetOpsBench materials are identified by their version and retained source metadata. See data/aob/main_judge_protocol.json and data/sources. Study-authored sources and records require the authors' license decision before external publication. The bundled index contains the SHA-256 of each included file. Hashes identify distributed data, not an external timestamp.
"""
def main():
    master=OUT/"files.csv"
    with master.open(encoding="utf8",newline="") as fp:rows=list(csv.DictReader(fp))
    dest=OUT/"A2M_DI_benchmark.zip";temp=dest.with_suffix(".zip.partial")
    manifest={};withheld=[]
    def add(z,name,data):
        h=hashlib.sha256(data).hexdigest()
        info=ZipInfo(name,(2026,11,25,0,0,0))
        info.compress_type=ZIP_STORED if Path(name).suffix in (".zip",".gz",".png",".mp4",".pdf") else ZIP_DEFLATED
        z.writestr(info,data,compresslevel=3);manifest[name]=h
    with ZipFile(temp,"w",allowZip64=True) as z:
        for r in rows:
            name=r["relative_path"]
            if not selected(name):continue
            data=(ROOT/name).read_bytes()
            if hashlib.sha256(data).hexdigest()!=r["sha256"]:raise ValueError("master mismatch: "+name)
            if not content_safe(name,data):
                if name.startswith(("live/","responses/","physics/private/","physics/observations/")):
                    raise ValueError("source privacy review required for core data: "+name)
                withheld.append(name)
                continue
            add(z,"A2M_DI/"+name,data)
        with ZipFile(ROOT/"inputs"/"previous_study_inputs.zip") as legacy:
            for name in legacy.namelist():
                if not (name.startswith(("control/","tools/","evidence/reconfiguration/aas/")) or name=="evidence/bridge/real/manifest.json"):continue
                data=legacy.read(name)
                if not content_safe(name,data):raise ValueError("legacy dependency privacy review required: "+name)
                add(z,"diecast_twin/"+name,data)
        add(z,"README.md",README.encode("utf8"))
        for key,expected in (("core",5760),("rescue",7680)):
            count=sum(p.startswith(("A2M_DI/live/id/","A2M_DI/live/ood/")) and f"/{key}/" in p and
                      any(t in p for t in ("/M0/","/M1/")) for p in manifest)
            if count!=expected:raise ValueError("incomplete released primary traces: "+key)
        m=io.StringIO(newline="");w=csv.writer(m);w.writerow(["relative_path","sha256"]);w.writerows(manifest.items())
        add(z,"RELEASE_FILES.csv",m.getvalue().encode("utf8"))
    with ZipFile(temp) as z:
        if z.testzip() is not None:raise ValueError("ZIP integrity failure")
    temp.replace(dest)
    with dest.open("rb") as fp:signature=hashlib.file_digest(fp,"sha256").hexdigest()
    (OUT/"A2M_DI_benchmark.sha256").write_text(signature+"  "+dest.name+"\n",encoding="ascii")
    (OUT/"public_release.json").write_text(json.dumps({"members":len(manifest),"sha256":signature,"bytes":dest.stat().st_size,
        "withheld_machine_or_contact_metadata":withheld,"raw_scientific_main_counts":{"core":5760,"rescue":7680}},indent=2)+"\n",encoding="utf8")
    print("Validated release candidate",len(manifest),"members;",len(withheld),"files omitted for machine/contact metadata")

if __name__=="__main__":main()
