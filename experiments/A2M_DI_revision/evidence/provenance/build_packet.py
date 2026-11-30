"""Rebuild the transfer ZIP without changing the original benchmark ZIP."""
import argparse
import csv
import hashlib
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED, ZIP_STORED


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("raw_archive", type=Path)
    p.add_argument("output", type=Path)
    args = p.parse_args()
    root = Path(__file__).resolve().parents[2]
    if args.output.resolve() == args.raw_archive.resolve():
        p.error("Choose a distinct outer ZIP.")
    with args.raw_archive.open("rb") as inp:
        if hashlib.file_digest(inp,"sha256").hexdigest() != "fd7e94bfd071ef030acf20445579844fd232e452aabce9d41c18ba241b55a56a":
            p.error("Unexpected inner ZIP.")
    keep = {".md",".txt",".csv",".tsv",".py",".json",".jsonl",".tex",".bst",".sty",".pdf"}
    files = [f for f in root.rglob("*") if f.is_file() and "__pycache__" not in f.parts and
             ((f.relative_to(root).parts[0] in ("paper","evidence") and f.suffix in keep)
              or (f.parent == root and (f.suffix==".md" or f.name=="verify_review.py")))]
    manifest = root/"REVIEW_FILES.csv"
    with manifest.open("w", encoding="utf8", newline="") as out:
        w = csv.writer(out)
        w.writerow(("path","sha256"))
        for f in sorted(files):
            w.writerow((f.relative_to(root).as_posix(),hashlib.sha256(f.read_bytes()).hexdigest()))
    with ZipFile(args.output,"w",compression=ZIP_DEFLATED,compresslevel=6,allowZip64=True) as z:
        for f in sorted(files+[manifest]):
            z.write(f,root.name+"/"+f.relative_to(root).as_posix())
        z.write(args.raw_archive,"A2M_DI_benchmark.zip",compress_type=ZIP_STORED)
    print(f"{len(files)} reviewer files and original raw ZIP packaged, {args.output.stat().st_size:,} bytes.")


if __name__ == "__main__":
    main()
