"""Restore the released simulator packets and optionally fetch the pinned IBM scenarios."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import tempfile
from urllib.request import urlopen
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parent
OBSERVATION_SHA256 = "dda1d4cc96a8327be4f52d21dfc91bd6b28bdd74b9fa9941d7490b33512b94b8"
PACKET_NAME = re.compile(r"(?:prefix[1-8]/)?(?:dev|pilot|id|ood)/[0-9a-f]{20}\.json")


def restore_observations():
    bundle = ROOT / "inputs/public_observations.zip"
    if hashlib.sha256(bundle.read_bytes()).hexdigest() != OBSERVATION_SHA256:
        raise ValueError("Observation archive checksum mismatch")
    dest = ROOT / "physics/observations"
    count = 0
    with ZipFile(bundle) as archive:
        for name in archive.namelist():
            if not PACKET_NAME.fullmatch(name):
                raise ValueError(f"Unexpected observation archive path: {name}")
            target = dest / name
            data = archive.read(name)
            if target.exists():
                if target.read_bytes() != data:
                    raise FileExistsError(f"Observation file differs from the release: {name}")
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as pending:
                temporary = Path(pending.name)
                try:
                    pending.write(data)
                except BaseException:
                    pending.close()
                    temporary.unlink(missing_ok=True)
                    raise
            try:
                temporary.replace(target)
            finally:
                temporary.unlink(missing_ok=True)
            count += 1
    print(f"Verified 4,464 observation packets. Restored {count} files.")


def fetch_ibm_scenarios():
    sources = ROOT / "data/sources"
    spec = json.loads((sources / "aob_hf_source.json").read_bytes())
    target = sources / spec["file"]
    if target.exists():
        if hashlib.sha256(target.read_bytes()).hexdigest() != spec["sha256"]:
            raise FileExistsError("Existing IBM scenario file differs from the pinned release")
    else:
        with tempfile.TemporaryDirectory(dir=sources) as temporary:
            download = Path(temporary) / "download"
            with urlopen(spec["source"], timeout=60) as response, download.open("wb") as sink:
                shutil.copyfileobj(response, sink)
            if hashlib.sha256(download.read_bytes()).hexdigest() != spec["sha256"]:
                raise ValueError("Downloaded IBM scenario file failed checksum verification")
            download.replace(target)
    print(f"Verified {spec['rows']} IBM scenarios, revision {spec['commit']}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ibm-scenarios", action="store_true",
                        help="also download IBM's recorded scenario index from the pinned upstream release")
    args = parser.parse_args()
    restore_observations()
    if args.ibm_scenarios:
        fetch_ibm_scenarios()
