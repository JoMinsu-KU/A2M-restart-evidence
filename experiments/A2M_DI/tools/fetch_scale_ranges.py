"""Resume the three verified GGUF shards in bounded public HTTP range requests."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import file_digest
import os
import time
import requests
from scale_control import SHARDS,CACHE,freeze
SIZES=(3991999872,3989373504,1006737120)
BLOCK=32*1024**2
def fetch(pair):
    (repo,rev,name,expected),size=pair
    dest=CACHE/name;partial=dest.with_suffix(".gguf.part")
    def checksum(p):
        with p.open("rb") as f:return file_digest(f,"sha256").hexdigest()
    if dest.is_file():
        if checksum(dest)!=expected:raise ValueError("existing final shard checksum mismatch")
        return name
    url=f"https://huggingface.co/{repo}/resolve/{rev}/{name}"
    with requests.Session() as session:
        while (offset:=partial.stat().st_size if partial.exists() else 0)<size:
            end=min(size,offset+BLOCK)-1
            for attempt in range(5):
                try:
                    with session.get(url,params={"download":"true","range_start":offset,"range_end":end},
                                     headers={"Range":f"bytes={offset}-{end}","Accept-Encoding":"identity"},stream=True,timeout=(12,36)) as r:
                        if r.status_code!=206 or r.headers.get("Content-Range")!=f"bytes {offset}-{end}/{size}":
                            raise RuntimeError("public endpoint did not honour requested range, status "+str(r.status_code))
                        with partial.open("ab") as f:
                            if f.tell()!=offset:raise ValueError("a concurrent writer modified shard")
                            for block in r.iter_content(1024**2):f.write(block)
                    if partial.stat().st_size!=end+1:raise OSError("incomplete shard range")
                    break
                except (requests.RequestException,RuntimeError,OSError):
                    if partial.exists() and partial.stat().st_size>offset:break
                    if attempt==4:raise
                    time.sleep(min(8,2**attempt))
            if partial.stat().st_size//(512*1024**2)>offset//(512*1024**2):
                print(name,partial.stat().st_size,"/",size,flush=True)
    if partial.stat().st_size!=size or checksum(partial)!=expected:raise ValueError("downloaded shard failed SHA-256")
    partial.replace(dest);print("verified",name,size,flush=True);return name
if __name__=="__main__":
    freeze()
    with ThreadPoolExecutor(3) as pool:list(pool.map(fetch,zip(SHARDS,SIZES)))
