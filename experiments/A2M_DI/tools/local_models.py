"""Install content-verified local inference files into the user cache; no paid endpoint."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import hashlib
import os
import requests
import zipfile

CACHE=Path(os.getenv("LOCALAPPDATA",Path.home()))/"A2M"/"di-local-v1"
MODELS={
    "qwen":("Qwen/Qwen2.5-3B-Instruct-GGUF","7dabda4d13d513e3e842b20f0d435c732f172cbe","qwen2.5-3b-instruct-q4_k_m.gguf","626b4a6678b86442240e33df819e00132d3ba7dddfe1cdc4fbb18e0a9615c62d"),
    "granite":("ibm-granite/granite-3.3-2b-instruct-GGUF","7cdf86ccd1f1bb3491c9b7017b033f2e51367397","granite-3.3-2b-instruct-Q4_K_M.gguf","ac71e9e32c0bea919b409c5918f69ca74339854b0319c5065e4e9fb6d95c4852")
}
SERVER="llama-b12722-bin-win-vulkan-x64.zip"
def fetch(url, name, expected):
    CACHE.mkdir(exist_ok=True,parents=True)
    dst=CACHE/name
    if dst.exists():
        with dst.open("rb") as f:
            if hashlib.file_digest(f,"sha256").hexdigest()==expected:
                return dst
        raise RuntimeError("unexpected local file "+str(dst))
    temp=dst.with_suffix(dst.suffix+".part")
    for attempt in range(3):
        offset=temp.stat().st_size if temp.exists() else 0
        try:
            with requests.get(url,headers={"Range":f"bytes={offset}-"} if offset else {},stream=True,timeout=(20,90)) as r:
                r.raise_for_status()
                append=offset>0 and r.status_code==206 and r.headers.get("Content-Range","").startswith(f"bytes {offset}-")
                with temp.open("ab" if append else "wb") as f:
                    for chunk in r.iter_content(2**20): f.write(chunk)
            with temp.open("rb") as f: actual=hashlib.file_digest(f,"sha256").hexdigest()
            if actual!=expected: raise ValueError("download checksum mismatch "+name)
            temp.replace(dst)
            print("verified",name, dst.stat().st_size,flush=True)
            return dst
        except requests.RequestException:
            if attempt==2: raise

def install_model(row):
    repo,ref,name,expected=row
    return fetch(f"https://huggingface.co/{repo}/resolve/{ref}/{name}?download=true",name,expected)
def install_runtime():
    archive=fetch(f"https://github.com/ggml-org/llama.cpp/releases/download/b12722/{SERVER}",SERVER,"1241fdbe50964b74bad10b873688fb95aad3504fd7b159f80a59f59fbddb31f8")
    with zipfile.ZipFile(archive) as z: z.extractall(CACHE/"runtime")
if __name__=="__main__":
    with ThreadPoolExecutor(max_workers=3) as pool:
        fs=[pool.submit(install_runtime)]+[pool.submit(install_model,row) for row in MODELS.values()]
        for f in fs: f.result()
