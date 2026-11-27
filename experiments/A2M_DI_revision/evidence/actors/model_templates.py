"""Fingerprint embedded GGUF template bytes and compare model files against recorded launch receipts."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import struct
import zipfile

HERE = Path(__file__).resolve().parent
WIDTH = {0:1, 1:1, 2:2, 3:2, 4:4, 5:4, 6:4, 7:1, 10:8, 11:8, 12:8}


def u32(f):
    return struct.unpack("<I", f.read(4))[0]


def u64(f):
    return struct.unpack("<Q", f.read(8))[0]


def skip(f, kind, count=1):
    if kind in WIDTH:
        f.seek(count * WIDTH[kind], 1)
    elif kind == 8:
        for _ in range(count):
            f.seek(u64(f), 1)
    elif kind == 9:
        for _ in range(count):
            element_kind, number = u32(f), u64(f)
            skip(f, element_kind, number)
    else:
        raise ValueError(f"Unknown GGUF metadata type {kind}")


def embedded(path):
    templates = {}
    with path.open("rb") as f:
        assert f.read(4) == b"GGUF" and u32(f) == 3
        tensor_count, pairs = u64(f), u64(f)
        for _ in range(pairs):
            key = f.read(u64(f)).decode("utf-8")
            kind = u32(f)
            if key.startswith("tokenizer.chat_template"):
                assert kind == 8
                value = f.read(u64(f))
                value.decode("utf-8")
                templates[key] = {"utf8_bytes":len(value), "sha256":sha256(value).hexdigest()}
            else:
                skip(f,kind)
    assert "tokenizer.chat_template" in templates
    weight_sha = sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(2**20), b""):
            weight_sha.update(block)
    return weight_sha.hexdigest(), templates


def model_record(name, archive, weights):
    receipt = "logs/" + name + "-service.json"
    if archive.is_file():
        with zipfile.ZipFile(archive) as bundle:
            raw = bundle.read("A2M_DI/" + receipt)
    else:
        raw = (archive/receipt).read_bytes()
    rec = json.loads(raw)
    args = rec["args"]
    filename = args[args.index("-m")+1].replace("\\", "/").split("/")[-1]
    assert "--jinja" in args
    overrides = [v for v in args if v.startswith(("--chat-template","--chat-template-file","--chat-template-kwargs"))]
    assert not overrides
    weight_sha, tmpls = embedded(weights/filename)
    assert weight_sha == rec["weight_sha256"]
    return {"actor":name,"launch_receipt":receipt,"launch_receipt_sha256":sha256(raw).hexdigest(),"snapshot":rec["snapshot"],
            "weights_file":filename,"weights_sha256":weight_sha,"jinja_flag":True,"template_overrides_on_recorded_command":overrides,
            "gguf_template_metadata":tmpls}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive",required=True,type=Path,help="Expanded reproduction release's A2M_DI folder or complete reproduction ZIP")
    parser.add_argument("--weights",required=True,type=Path,help="Directory holding the two original pinned GGUF files")
    parser.add_argument("--out",type=Path)
    args = parser.parse_args()
    result = [model_record(m,args.archive,args.weights) for m in ["qwen","granite"]]
    text = json.dumps(result, indent=2)+"\n"
    if args.out:
        args.out.write_text(text, encoding="utf-8")
    print(text)
