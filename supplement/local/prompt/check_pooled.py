"""Post hoc change in the disclosure contrast after editing final-decision wording."""
from pathlib import Path
import json
import csv
from collections import defaultdict
import numpy as np


HERE = Path(__file__).resolve().parent
rows = [json.loads(r) for r in (HERE/'completions.jsonl').read_bytes().splitlines()]
with (HERE.parent/'actions.csv').open(encoding='utf8',newline='') as f:
    original = {(r['id'],r['arm']):r for r in csv.DictReader(f) if r['draw']=='0'}
by_history = defaultdict(dict)
for r in rows:
    match = original[r['id'],r['arm']]
    assert match['input_sha256']==r['source_sha256'] and int(match['seed'])==r['seed']
    assert r['valid'] and r['arm'] in ('R1','R2') and r['draw']==0
    key = r['family'], r['split'], r['base'], r['id']
    assert r['arm'] not in by_history[key]
    by_history[key][r['arm']]=np.array([int(match['action']=='resume'),int(r['decision']['choice']=='resume')])
assert len(by_history)==96 and len(rows)==192
groups = defaultdict(lambda:defaultdict(list))
for (family,split,base,_),arms in by_history.items():
    old,new = arms['R2'] - arms['R1']
    groups[family,split][base].append([old,new,new-old])
assert len(groups)==6
point=np.zeros(3)
dist=np.zeros((10000,3))
rng=np.random.default_rng(20261125)
for _,g in sorted(groups.items()):
    assert len(g)==2 and all(len(v)==8 for v in g.values())
    values=np.array([np.mean(v,axis=0) for _,v in sorted(g.items())])
    point+=values.mean(axis=0)/len(groups)
    sample=rng.integers(0,2,size=(len(dist),2))
    dist+=values[sample].mean(axis=1)/len(groups)
assert np.allclose(point,np.array([46,7,-39])/96)
ci=np.quantile(dist,[.025,.975],axis=0)
for i,label in enumerate(('Original R2 minus R1','Edited R2 minus R1','Edited minus original contrast')):
    print(label, 'percentage points and exploratory 95% interval',np.round(100*np.r_[point[i],ci[:,i]],5))
