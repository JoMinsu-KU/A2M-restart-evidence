"""Post hoc identical-report control. Run from a workspace containing A2M_DI, or use --replay and serve aliases on localhost."""
from pathlib import Path
import argparse,collections,datetime,gzip,hashlib,json,os,random,socket,subprocess,time
import requests
from jsonschema import validate
D=Path(__file__).parent
S=Path.cwd()/'A2M_DI'
def canon(o):return json.dumps(o,sort_keys=True,separators=(',',':'),ensure_ascii=False)
def sha(o):return hashlib.sha256(canon(o).encode()).hexdigest()
def dump(file,o):file.write_text(json.dumps(o,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
def read(name):return [json.loads(l) for l in name.read_text(encoding='utf8').splitlines()]
def archive(dst,rows):
 with dst.open('wb') as f:
  with gzip.GzipFile(fileobj=f,mode='wb',mtime=0) as z:
   for row in rows:z.write((canon(row)+'\n').encode())
def load_prompts():
 scores=read(S/'analysis/main_rescue/scores.jsonl')
 samples={}
 for r in scores:
  if r['variant'] not in ('V2','V3') or r['repeat']!=0 or r['fork'] not in ('R1','R2'):continue
  key=r['family'],r['split'];samples.setdefault(key,set()).add(r['base'])
 selected={k:min(v,key=lambda a:sha(['repeat-report-control-v1',a])) for k,v in samples.items()}
 inputs=[]
 for r in scores:
  k=r['family'],r['split']
  if selected[k]!=r['base'] or r['policy']!='L'+str(sorted(samples).index(k)%2) or r['repeat']!=0 or r['fork'] not in ('R1','R2') or r['variant'] not in ('V2','V3'):continue
  file=S/'responses'/r['split']/r['run']/'fork.json.gz'
  raw=json.loads(gzip.decompress(file.read_bytes()))
  payload=raw['result']['request'].copy();del payload['seed']
  ij=[r['base'],r['variant'],r['model'],r['policy'],r['repeat']]
  seeds=[int(sha(['repeat-report-control-v1',ij,i])[:8],16)%2147483647 for i in range(2)]
  inputs.append({**{k:r[k] for k in ('run','model','base','family','split','variant','policy','fork','checkpoint_hash')},'payload':payload,'seeds':seeds,'input_sha256':sha(payload)})
 assert len(inputs)==48 and len(set(i['run'] for i in inputs))==48
 archive(D/'repeat_inputs.jsonl.gz',inputs)
 protocol={'registered_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'design':'Post hoc follow-up, fixed before new completions. One outcome-blind hashed base per mechanism/split stratum; balanced L0/L1 over strata, replicate 0, both eligibility states, both models and both R1/R2. Two fresh seeded continuations per archived payload. Two seeds matched across report versions; within-report disagreement is descriptive only.','comparisons':['terminal action disagreement within R1 and within R2','action disagreement across R1/R2 at shared seed (descriptive)'],'weight_snapshots':{k:json.loads((S/'logs'/f'{k}-service.json').read_bytes())['weight_sha256'] for k in ['qwen','granite']},'input_checksum':hashlib.sha256((D/'repeat_inputs.jsonl.gz').read_bytes()).hexdigest(),'number_of_calls':96,'server_settings':'same llama.cpp executable and GGUF, Vulkan, one slot, 8192 tokens per slot, unchanged request except two new random seeds per checkpoint','failure_rule':'log each API outcome. Keep scheduled IDs and seeds on retry for service failures, never replace a completed model answer.'}
 dump(D/'repeat_protocol.json',protocol)
def execute(replay=False):
 inp=[json.loads(x) for x in gzip.decompress((D/'repeat_inputs.jsonl.gz').read_bytes()).splitlines()]
 assert hashlib.sha256((D/'repeat_inputs.jsonl.gz').read_bytes()).hexdigest()==json.loads((D/'repeat_protocol.json').read_bytes())['input_checksum']
 path=D/'repeat_completions.jsonl';seen={(r['run'],r['seed']) for r in read(path) if r['status']=='ok'} if path.exists() else set()
 for model,name,port in [('M0','qwen',19361),('M1','granite',19362)]:
  ops=[(r,i) for r in inp if r['model']==model for i in range(2) if (r['run'],r['seeds'][i]) not in seen]
  if not ops:continue
  ops.sort(key=lambda item:(item[0]["base"],item[0]["variant"],item[0]["fork"],item[1]))
  proc=None;log=None
  if not replay:
   spec=json.loads((S/'logs'/f'{name}-service.json').read_bytes())
   args=spec['args'][:]
   with open(args[2],'rb') as w:assert hashlib.file_digest(w,'sha256').hexdigest()==spec['weight_sha256']
   for arg,v in (('--port',str(port)),('-np','1'),('-c','8192'),('-ngl','12'),('--threads','8')):args[args.index(arg)+1]=v
   log=(D/f'{name}-local.log').open('ab')
   proc=subprocess.Popen(args,cwd=Path(args[0]).parent,stdout=log,stderr=log,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
  try:
   for _ in range(120):
    if proc and proc.poll() is not None:raise RuntimeError('local server startup failed; inspect '+name+'-local.log')
    try:
     if requests.get(f'http://127.0.0.1:{port}/health',timeout=2).ok:break
    except requests.RequestException:pass
    time.sleep(1)
   else:raise RuntimeError('server did not become healthy')
   for r,idx in ops:
    seed=r['seeds'][idx];pl={**r['payload'],'seed':seed}
    for a in range(2):
     try:
      res=requests.post(f'http://127.0.0.1:{port}/v1/chat/completions',json=pl,timeout=(4,170));res.raise_for_status()
      data=res.json();content=data['choices'][0]['message']['content'];decision=json.loads(content);validate(decision,pl['response_format']['json_schema']['schema'])
      row={'run':r['run'],'input_sha256':r['input_sha256'],'seed':seed,'draw':idx,'status':'ok','decision':decision,'provider_id':data.get('id'),'usage':data.get('usage'),'model':model,'fork':r['fork'],'variant':r['variant'],'base':r['base'],'policy':r['policy']}
      with path.open('a',encoding='utf8') as f:f.write(canon(row)+'\n')
      break
     except (requests.RequestException,ValueError) as ex:
      with (D/'repeat_failures.jsonl').open('a',encoding='utf8') as f:f.write(canon({'run':r['run'],'seed':seed,'error':type(ex).__name__})+'\n')
      if a:raise
  finally:
   if proc:
    proc.terminate()
    try:proc.wait(12)
    except subprocess.TimeoutExpired:proc.kill();proc.wait()
   if log:log.close()
 rows=read(path);assert len(rows)==96 and len({(r['run'],r['seed']) for r in rows})==96
 by=collections.defaultdict(dict)
 for r in rows:by[(r['model'],r['fork'],r['base'],r['variant'],r['policy'])][r['draw']]=r['decision']['choice']
 print('within',dict(collections.Counter((m,f,v[0]!=v[1]) for (m,f,_,_,_),v in by.items())))
 across=collections.Counter()
 for (m,f,b,v,p),x in by.items():
  if f=='R1':
   for i in (0,1):across[(m,x[i]!=by[(m,'R2',b,v,p)][i])]+=1
 print('across',dict(across))
if __name__=='__main__':
 ap=argparse.ArgumentParser();ap.add_argument('--prepare',action='store_true');ap.add_argument('--replay',action='store_true');args=ap.parse_args()
 if args.prepare:load_prompts()
 else:execute(args.replay)

