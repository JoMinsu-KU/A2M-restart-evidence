"""Build or verify a path/size/SHA-256 manifest for the completed local research archive."""
from collections import Counter
import argparse
import csv
from hashlib import sha256,file_digest
import json
from pathlib import Path
import sys
from concurrent.futures import ThreadPoolExecutor
from zipfile import ZipFile, ZIP_STORED, ZIP_DEFLATED, ZipInfo
ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/"analysis"/"release"
IGNORED={".git","__pycache__",".pytest_cache"}
def include(p):
    rel=p.relative_to(ROOT)
    if rel.parts[:2]==("analysis","release") or any(v in IGNORED for v in rel.parts):return False
    if p.suffix.lower() in (".pyc",".tmp",".partial",".aux",".bbl",".blg",".out",".synctex",".lock"):return False
    return p.is_file()
def record(p):
    with p.open("rb") as f: d=file_digest(f,"sha256").hexdigest()
    return (p.relative_to(ROOT).as_posix(),p.stat().st_size,d)
def write():
    OUT.mkdir(exist_ok=True,parents=True)
    files=sorted((p for p in ROOT.rglob("*") if include(p)),key=lambda p:p.as_posix())
    temp=OUT/"files.partial";counter=Counter();size=Counter()
    with temp.open("w",encoding="utf8",newline="") as o,ThreadPoolExecutor(4) as pool:
        w=csv.writer(o);w.writerow(["relative_path","bytes","sha256"])
        for name,n,d in pool.map(record,files):
            w.writerow([name,n,d]);base=name.split("/")[0];counter[base]+=1;size[base]+=n
    path=OUT/"files.csv";temp.replace(path)
    with path.open("rb") as f: signature=file_digest(f,"sha256").hexdigest()
    out=dict(files=len(files),bytes=sum(size.values()),manifest_sha256=signature,
             groups={group:{"files":counter[group],"bytes":size[group]} for group in sorted(counter)},
             exclusions="manifest folder, Python caches, temporary lock/output files and LaTeX intermediates")
    (OUT/"summary.json").write_text(json.dumps(out,indent=2)+"\n",encoding="utf8")
    print(len(files),signature)
def verify():
    path=OUT/"files.csv"
    summary=json.loads((OUT/"summary.json").read_bytes())
    with path.open("rb") as f: assert file_digest(f,"sha256").hexdigest()==summary["manifest_sha256"]
    with path.open(encoding="utf8",newline="") as f:rows=list(csv.DictReader(f))
    assert len(rows)==summary["files"] and len(set(r["relative_path"] for r in rows))==len(rows)
    def check(r):
        p=ROOT/r["relative_path"]
        name,n,h=record(p)
        if (name,n,h)!=(r["relative_path"],int(r["bytes"]),r["sha256"]):return name
    with ThreadPoolExecutor(4) as pool:bad=[v for v in pool.map(check,rows) if v]
    if bad:raise ValueError(f"digest mismatch for {len(bad)} paths, first: {bad[:4]}")
    print("Verified",len(rows),"files")
def bundle():
    index=OUT/"files.csv"
    final=OUT/"A2M_DI_reproduction.zip"
    tmp=final.with_suffix(".zip.partial")
    with index.open(encoding="utf8",newline="") as stream:rows=list(csv.DictReader(stream))
    with ZipFile(tmp,"w",allowZip64=True) as z:
        for r in rows:
            path=ROOT/r["relative_path"]
            data=path.read_bytes()
            if len(data)!=int(r["bytes"]) or sha256(data).hexdigest()!=r["sha256"]:
                raise ValueError("changed since manifest: "+r["relative_path"])
            member=ZipInfo("A2M_DI/"+r["relative_path"],(2026,11,25,0,0,0))
            member.compress_type=ZIP_STORED if path.suffix.lower() in (".zip",".gz",".png",".mp4",".pdf") else ZIP_DEFLATED
            z.writestr(member,data,compresslevel=3)
        for name in ("files.csv","summary.json"):
            z.write(OUT/name,"A2M_DI/analysis/release/"+name,compress_type=ZIP_DEFLATED,compresslevel=3)
    with ZipFile(tmp) as z:
        if len(z.infolist())!=len(rows)+2 or z.testzip() is not None:raise ValueError("invalid archive member")
    tmp.replace(final)
    with final.open("rb") as f:sig=file_digest(f,"sha256").hexdigest()
    (OUT/"A2M_DI_reproduction.sha256").write_text(sig+"  "+final.name+"\n",encoding="ascii")
    print("Verified local handover ZIP",len(rows)+2,"members",final.stat().st_size,"bytes",sig)
if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("mode",choices=("write","verify","bundle"))
    {"write":write,"verify":verify,"bundle":bundle}[p.parse_args().mode]()
