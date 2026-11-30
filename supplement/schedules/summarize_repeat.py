from collections import defaultdict
from pathlib import Path
import json, hashlib, gzip, sys
d=Path(__file__).parent
hin=(d/'repeat_inputs.jsonl.gz').read_bytes()
inputs={i['run']:i for i in map(json.loads,gzip.decompress(hin).splitlines())}
raw=(d/'repeat_completions.jsonl').read_bytes()
rows=list(map(json.loads,raw.splitlines()))
assert len(rows)==96 and len({(r['run'],r['draw']) for r in rows})==96
pairs={}
for r in rows:
 i=inputs[r['run']]
 assert i['seeds'][r['draw']]==r['seed'] and i['input_sha256']==r['input_sha256']
 key=(r['base'],r['variant'],r['model'],r['policy'])
 pairs.setdefault(key,{})[r['fork'],r['draw']]=r['decision']['choice']
assert len(pairs)==24 and all(len(v)==4 for v in pairs.values())
data={}
for who in ['ALL','M0','M1']:
 cases=[(key[1],v) for key,v in pairs.items() if who in ('ALL',key[2])]
 result={}
 for label,pairfun in [('same_R1',lambda v:[(v['R1',0],v['R1',1])]),('same_R2',lambda v:[(v['R2',0],v['R2',1])]),('different_R1_R2_shared_seed',lambda v:[(v['R1',i],v['R2',i]) for i in (0,1)])]:
  action_diff=0; corr_diff=0;n=0
  for var,vals in cases:
   truth='resume' if var=='V2' else 'reject'
   for l,r in pairfun(vals):
    n+=1;action_diff+=int(l!=r);corr_diff+=int((l==truth)!=(r==truth))
  result[label]={'comparisons':n,'different_actions':action_diff,'different_correctness':corr_diff}
 data[who]=result
out={'scheduled_completions':96,'valid':len(rows),'unique_response_ids':len({r['provider_id'] for r in rows}),'archive_input_sha256':hashlib.sha256(hin).hexdigest(),'completion_file_sha256':hashlib.sha256(raw).hexdigest(),'comparisons':data}
(d/'repeat_results.json').write_text(json.dumps(out,indent=2)+'\n',encoding='utf8')
print(json.dumps(out,indent=2))

