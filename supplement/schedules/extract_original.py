from pathlib import Path
import collections,datetime,csv,json,sys,gzip,hashlib
D=Path(__file__).parent;root=Path.cwd()/'A2M_DI'
def records(f):return [json.loads(l) for l in f.read_text(encoding='utf8').splitlines()]
def save(key,v): (D/key).write_text(json.dumps(v,indent=2)+'\n')
def csvout(key,rows):
 with (D/key).open('w',newline='',encoding='utf8') as f:
  a=csv.DictWriter(f,fieldnames=list(rows[0]));a.writeheader();a.writerows(rows)
S=records(root/'analysis/main/scores.jsonl');B=records(root/'analysis/main_rescue/scores.jsonl');T=records(root/'analysis/scale_control/scores.jsonl')
select=lambda t:t['variant'] in ['V2','V3'] and int(t['repeat'])<2
key=lambda t:(t['base'],t['variant'],t['model'],t['policy'],t['repeat'])
initial={key(t):t for t in S if select(t)};bs={(key(t),t['fork']):t for t in B if select(t)}
assert len(initial)==960 and len(bs)==3840
tab=[]
for k,r in sorted(initial.items()):
 assert all(r['checkpoint_hash']==bs[(k,arm)]['checkpoint_hash'] for arm in ['R0','R1','R2','R3'])
 tab.append({col:r[col] for col in ['base','variant','model','policy','repeat','checkpoint_hash','run','action']})
csvout('initial_actions.csv',tab)
actions={}
for mod in ['ALL','M0','M1']:
 for arm in ['initial','R0','R1','R2','R3']:
  actions[mod,arm]=collections.Counter((r if arm=='initial' else bs[(k,arm)])['action'] for k,r in initial.items() if mod=='ALL' or r['model']==mod)
print('action totals',actions)
print('initial separate arms transitions, order resume/reject/handoff')
tr=[]
for model in ['ALL','M0','M1']:
 for a,b in [('initial','R0'),('R0','R1'),('R1','R2'),('R2','R3'),('initial','R1'),('initial','R2'),('initial','R3')]:
  t=collections.Counter()
  for k,r in initial.items():
   if model in ['ALL',r['model']]:t[((r if a=='initial' else bs[(k,a)])['action'],bs[(k,b)]['action'])]+=1
  tr.extend([dict(model=model,from_arm=a,to_arm=b,from_action=x,to_action=y,n=t[x,y]) for x in ['resume','reject','handoff'] for y in ['resume','reject','handoff']])
  if model=='ALL' and (a,b) in [('initial','R0'),('R0','R1'),('R1','R2')]:print(a,b,[[t[x,y] for y in ['resume','reject','handoff']] for x in ['resume','reject','handoff']])
csvout('transition_counts.csv',tr)
print('HANDOFF')
policy=[]
for mod in ['M0','M1']:
 for pol in ['L0','L1']:
  r=[t for t in S if t['model']==mod and t['policy']==pol]
  d={'model':mod,'presentation':pol,'n':len(r),'correct':sum(t['dcr']=='P' for t in r),'qualified':sum(t['qdec']==1 for t in r),'wrong_restart':sum(t['wrong_resume'] is True for t in r),'handoff':sum(t['action']=='handoff' for t in r),'handoff_resolvable':sum(t['action']=='handoff' and t['resolvable'] for t in r),'handoff_unresolvable':sum(t['action']=='handoff' and not t['resolvable'] for t in r)}
  print(d);policy.append(d)
csvout('autonomous_counts.csv',policy)
print('SCALE')
scale=[]
for m in ['Qwen-14B','Qwen-3B-matched']:
 for arm in [None,'R0','R1','R2','R3']:
  by=[]
  for v in [True,False]:
   c=collections.Counter(t['action'] for t in T if t['comparison_model']==m and t['fork']==arm and t['eligible']==v);by.append(c)
   scale.append(dict(model=m,arm=arm or 'initial',eligible=int(v),n=sum(c.values()),resume=c['resume'],reject=c['reject'],handoff=c['handoff']))
  if m=='Qwen-14B':print(arm,by)
csvout('scale_counts.csv',scale)
a=records(root/'logs/main-attempts.jsonl');bad=[r for r in a if r['status']!='completed'];done={r['run'] for r in a if r['status']=='completed'}
print('attempts',len(a),collections.Counter(r['status'] for r in a),len(set(r['run'] for r in bad)),set(r['run'] for r in bad)-done,collections.Counter(r.get('detail','')[:75] for r in bad).most_common(10),collections.Counter(r.get('error') for r in bad))
print('protocol dates',datetime.datetime.fromtimestamp(min(r['started'] for r in a),datetime.timezone.utc),datetime.datetime.fromtimestamp(min(r['started'] for r in records(root/'logs/main_rescue-attempts.jsonl')),datetime.timezone.utc))
print('variants',[(v,collections.Counter((r['eligible'],r['resolvable']) for r in S if r['variant']==v)) for v in sorted(set(r['variant'] for r in S))])
r=next(r for r in initial.values() if r['family']=='F2' and r['variant']=='V3' and r['model']=='M1' and r['policy']=='L0')
packets={}
for arm in ['R0','R1','R2','R3']:
 rr=bs[key(r),arm];x=json.loads(gzip.decompress((root/'live'/rr['split']/'rescue'/rr['policy']/rr['model']/(rr['run']+'.json.gz')).read_bytes()))
 payload=x['attempts'][0]['request'];packets[arm]={'run':rr['run'],'last_user_message':payload['messages'][-1]['content'],'report':x['packet'],'visibility_hash':x['visibility_hash'],'seed':payload['seed'],'schema_evidence':payload['response_format']['json_schema']['schema']['properties']['evidence']['items']['enum']}
save('worked_reports.json',{'checkpoint_hash':r['checkpoint_hash'],'scheduled_initial':tab[next(i for i,q in enumerate(tab) if q['run']==r['run'])],'reports':packets})
for a in ['R0','R1','R2','R3']:print(a,packets[a]['last_user_message'][:2000])

