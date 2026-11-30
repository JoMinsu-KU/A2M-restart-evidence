"""Package the exact sibling files needed by the earlier-study and new-study replay paths."""
import argparse
import ast
import hashlib
import json
from pathlib import Path, PurePosixPath
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

ROOT=Path(__file__).resolve().parents[1]
OLD=ROOT.parent/"diecast_twin"
BUNDLE=ROOT/"inputs"/"previous_study_inputs.zip"
INDEX=ROOT/"inputs"/"previous_study_inputs.json"
RUN=Path("evidence/bridge/runs/df457f727db494")

def checksum(data):
    return hashlib.sha256(data).hexdigest()

def local_imports(path):
    modules=set()
    for node in ast.walk(ast.parse((OLD/path).read_text(encoding="utf-8-sig"))):
        if isinstance(node,ast.Import):
            modules.update(alias.name for alias in node.names)
        if isinstance(node,ast.ImportFrom):
            parent=list(path.parent.parts)
            prefix=parent[:len(parent)-node.level+1] if node.level else []
            if node.module:prefix.extend(node.module.split("."))
            base=".".join(prefix)
            modules.add(base)
            modules.update(base+"."+alias.name for alias in node.names)
    result=set()
    for module in modules:
        parts=module.split(".")
        if parts[0] not in ("control","tools"):continue
        for candidate in (Path(*parts).with_suffix(".py"),Path(*parts)/"__init__.py",Path(parts[0])/"__init__.py"):
            if (OLD/candidate).is_file():result.add(candidate)
    return result

def build():
    protocol=json.loads((OLD/RUN/"protocol.json").read_bytes())
    inputs={Path(v) for v in protocol["input_file_hashes"]}
    scripts={Path(v) for v in protocol["source_file_hashes"]}
    front=list(scripts)
    while front:
        new=local_imports(front.pop())-scripts
        scripts.update(new);front.extend(new)
    inputs.update(p.relative_to(OLD) for p in (OLD/RUN).rglob("*") if p.is_file() and p.suffix in (".py",".json"))
    inputs.update(Path("evidence/reconfiguration/aas")/name for name in ("validation.json","idta-aas-schema.json"))
    inputs.add(Path("실험_종합보고서.md"))
    hashes={}
    temp=BUNDLE.with_suffix(".zip.partial")
    with ZipFile(temp,"w",compression=ZIP_DEFLATED,compresslevel=6) as z:
        for path in sorted(inputs|scripts,key=lambda p:p.as_posix()):
            raw=(OLD/path).read_bytes()
            label=path.as_posix()
            expected=protocol["input_file_hashes"].get(label) or protocol["source_file_hashes"].get(label)
            if expected is not None and checksum(raw)!=expected:raise ValueError("upstream frozen file changed: "+label)
            info=ZipInfo(label,(2026,11,25,0,0,0));info.compress_type=ZIP_DEFLATED
            z.writestr(info,raw)
            hashes[label]=checksum(raw)
    temp.replace(BUNDLE)
    INDEX.write_text(json.dumps({"source":"sibling directory diecast_twin","archive_sha256":checksum(BUNDLE.read_bytes()),
                    "contents":hashes},ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    print("Packed",len(hashes),"verified paths")

def verify(destination=None):
    idx=json.loads(INDEX.read_bytes())
    if idx["archive_sha256"]!=checksum(BUNDLE.read_bytes()):raise ValueError("archive checksum mismatch")
    with ZipFile(BUNDLE) as z:
        if set(z.namelist())!=set(idx["contents"]) or len(z.infolist())!=len(idx["contents"]):raise ValueError("archive index mismatch")
        for name,h in idx["contents"].items():
            rel=PurePosixPath(name)
            if rel.is_absolute() or ".." in rel.parts or "\\" in name or ":" in name:raise ValueError("invalid relative path")
            data=z.read(name)
            if checksum(data)!=h:raise ValueError("invalid input: "+name)
            if destination is not None:
                path=(destination/rel).resolve()
                if not path.is_relative_to(destination.resolve()):raise ValueError("target outside destination")
                if path.exists():
                    if checksum(path.read_bytes())!=h:raise FileExistsError(path)
                else:
                    path.parent.mkdir(parents=True,exist_ok=True)
                    with path.open("xb") as output:output.write(data)
    print("Verified",len(idx["contents"]),"files"+(" and restored to "+str(destination) if destination else ""))

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("action",choices=("build","verify","restore"))
    p.add_argument("--destination",type=Path);a=p.parse_args()
    if a.action=="build":build()
    elif a.action=="restore":
        if a.destination is None:p.error("supply the directory for the earlier study files")
        verify(a.destination)
    else:verify()
