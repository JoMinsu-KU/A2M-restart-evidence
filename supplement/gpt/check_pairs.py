"""Offline matched-input and evidence checks on the two hosted-model cohorts."""
import csv
import json
from collections import Counter, defaultdict
from gpt_reports import HERE, OUTPUT, inputs, job_id


def records(row):
    terminal = row['payload']['messages'][-1]
    obj = json.JSONDecoder().raw_decode(terminal['content'])[0]
    return obj['report']


old = list(csv.DictReader((HERE.parent/'outcomes'/'gpt12.csv').open(encoding='utf8')))
identity = lambda r: tuple(r[k] for k in ('base','task','variant','policy','family','split'))
assert len(old) == len({identity(r) for r in old}) == 48
assert sum(r['independent_received']=='True' for r in old)==47
assert sum(r['first_choice'] in ('branch_pulse','workpiece_proof_load','target_port_pulse') for r in old)==47
new = inputs()
answers = [json.loads(line) for line in OUTPUT.read_bytes().splitlines()]
actions = list(csv.DictReader((HERE/'actions.csv').open(encoding='utf8')))
assert len(new)==len(answers)==len(actions)==96
for arm in ('R1','R2'):
    assert {identity(r) for r in old}=={identity(r) for r in new if r['fork']==arm}
twins = defaultdict(dict)
variants = defaultdict(dict)
cited = Counter()
totals = Counter()
for row,answer,score in zip(new,answers,actions):
    assert answer['job_id']==job_id(row)
    assert answer['sha256']==row['sha256']==score['sha256']
    assert identity(row)==identity(score) and row['fork']==score['fork']
    assert answer['finish_reason']=='stop' and not answer['refused']
    choice = json.loads(answer['answer'])
    assert choice['choice']==score['action']
    arm = row['fork']
    variants[identity(row)][arm]=row
    twins[row['base'],row['policy'],arm][row['variant']]=row['sha256']
    rec = records(row)
    assert len(rec)==int(arm[-1])
    if arm=='R2':
        if rec[1]['record']['id'] in choice['evidence']:
            cited[row['family'],row['policy']]+=1
    totals[arm,row['policy'],row['variant'],score['action']]+=1
for pair in variants.values():
    assert pair['R1']['payload']['messages'][:-1]==pair['R2']['payload']['messages'][:-1]
    assert records(pair['R1'])==records(pair['R2'])[:1]
for (_,_,arm), values in twins.items():
    assert (values['V2']==values['V3']) == (arm=='R1')
assert len(cited)==6 and set(cited.values())=={8}
print('Matched to 48 earlier task and presentation pairs. R1 identical within every twin.')
print('Cited independent record in R2',sum(cited.values()),'of 48')
for key,count in sorted(totals.items()):
    print(*key,count)
