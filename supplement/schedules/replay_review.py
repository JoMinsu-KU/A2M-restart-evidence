"""Replay the supplementary checks from the anonymized reviewer files; Python standard library only."""
from pathlib import Path
from collections import Counter
import argparse
import csv
import gzip
import hashlib
import json

HERE = Path(__file__).resolve().parent
ACTIONS = ('resume', 'reject', 'handoff')
def read_csv(path):
    with path.open(encoding='utf8', newline='') as f:
        return list(csv.DictReader(f))

def main(paired):
    # Keys are scheduled model checkpoints. A hash alone need not be unique.
    key = lambda r: (r['base'],r['variant'],r['model'],r.get('presentation',r.get('policy')),int(r['repeat']))
    core = read_csv(HERE / 'autonomous_action_rows.csv')
    initial = {key(r):r for r in core if r['variant'] in ('V2','V3') and int(r['repeat']) < 2}
    assert len(core)==5760 and len(initial)==960
    initial_sub = read_csv(HERE/'initial_actions.csv')
    assert {key(r):r['action'] for r in initial_sub} == {k:r['action'] for k,r in initial.items()}
    rows = read_csv(paired)
    assert set(initial)=={key(r) for r in rows}
    for r in rows:
        p=initial[key(r)]
        assert r['checkpoint_sha256']==p['checkpoint_hash']
        r['initial_action']=p['action']
    for arm in ['initial','R0','R1','R2','R3']:
        print(arm,dict(Counter(r[arm+'_action'] for r in rows)))
    transition_ledger = read_csv(HERE/'transition_counts.csv')
    for r in transition_ledger:
        count=sum(a[r['from_arm']+'_action']==r['from_action'] and a[r['to_arm']+'_action']==r['to_action']
                  for a in rows if r['model'] in ('ALL',a['model']))
        assert count==int(r['n']),r
    for r in read_csv(HERE/'autonomous_counts.csv'):
        subset=[a for a in core if a['model']==r['model'] and a['presentation']==r['presentation']]
        for field,value in {
          'n':len(subset),'correct':sum(a['decision_code']=='P' for a in subset),
          'qualified':sum(a['evidence_qualified']=='1' for a in subset),
          'wrong_restart':sum(a['wrong_restart']=='True' for a in subset),
          'handoff':sum(a['action']=='handoff' for a in subset),
          'handoff_resolvable':sum(a['action']=='handoff' and a['resolvable']=='True' for a in subset),
          'handoff_unresolvable':sum(a['action']=='handoff' and a['resolvable']=='False' for a in subset)
        }.items():assert value==int(r[field]),(field,r)
    s14=read_csv(HERE/'scale14_action_rows.csv')
    assert len(s14)==240
    for r in read_csv(HERE/'scale_counts.csv'):
        if r['model']!='Qwen-14B': continue
        subset=[s for s in s14 if (s['fork'] or 'initial')==r['arm'] and (s['eligible']=='True')==bool(int(r['eligible']))]
        for a in ACTIONS:assert sum(s['action']==a for s in subset)==int(r[a])
    events=read_csv(HERE/'autonomous_attempts.csv')
    successes=[e['run'] for e in events if e['status']=='completed']
    failures=[e['run'] for e in events if e['status']=='infrastructure_interruption']
    assert len(successes)==len(set(successes))==5760 and len(failures)==len(set(failures))==297
    assert set(failures)<=set(successes)=={e['run'] for e in core}
    sample=json.loads((HERE/'worked_reports.json').read_bytes())
    assert sample['checkpoint_hash']==initial[key(sample['scheduled_initial'])]['checkpoint_hash']
    for arm,item in sample['reports'].items():
        content=json.dumps(item['report'],sort_keys=True,separators=(',',':'),ensure_ascii=False)
        assert content+' Return one final decision now.'==item['last_user_message']
        assert hashlib.sha256(content.encode()).hexdigest()==item['visibility_hash']
    results=HERE/'repeat_completions.jsonl'
    if results.exists():
        raw=(HERE/'repeat_inputs.jsonl.gz').read_bytes()
        assert hashlib.sha256(raw).hexdigest()==json.loads((HERE/'repeat_protocol.json').read_bytes())['input_checksum']
        inputs={s['run']:s for s in map(json.loads,gzip.decompress(raw).splitlines())}
        pairs={}
        for row in map(json.loads,results.read_bytes().splitlines()):
            info=inputs[row['run']]
            assert info['input_sha256']==row['input_sha256'] and info['seeds'][row['draw']]==row['seed']
            k=(row['model'],row['base'],row['variant'],row['fork'])
            assert row['draw'] not in pairs.setdefault(k,{})
            pairs[k][row['draw']]=row['decision']['choice']
        assert len(pairs)==48 and all(len(x)==2 for x in pairs.values())
        for arm in ['R1','R2']:
            v=[p for k,p in pairs.items() if k[-1]==arm]
            print(arm,'identical-report disagreements',sum(p[0]!=p[1] for p in v),'/',len(v))
        changed=[pairs[k][i]!=pairs[(*k[:-1],'R2')][i] for k in pairs if k[-1]=='R1' for i in (0,1)]
        print('different-report disagreements at matched seed',sum(changed),'/',len(changed))
    print('Matched initial/fork actions, transitions, autonomous and 14B summaries, retry accounting and worked packets verified.')
if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('paired_csv',type=Path,help='path to data/paired_checkpoints.csv in the artifact (or source package)')
    main(p.parse_args().paired_csv)

