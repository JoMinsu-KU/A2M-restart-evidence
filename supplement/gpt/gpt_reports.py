"""Rebuild the GPT matched-report inputs, run outstanding calls, or replay the saved answers."""
import argparse
import concurrent.futures
import csv
import datetime as dt
import gzip
import hashlib
import json
import os
from collections import Counter
from pathlib import Path
import time

from jsonschema import validate, ValidationError
import requests

HERE = Path(__file__).resolve().parent
ORIGINAL_MODEL = 'gpt-5-mini-2025-08-07'
MODEL = 'gpt-5.4-mini-2026-03-17'
PROMPTS = HERE / 'report_inputs.jsonl.gz'
PROTOCOL = HERE / 'protocol.json'
OUTPUT = HERE / 'report_answers.jsonl'
API = 'https://api.openai.com/v1/chat/completions'


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'))


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_compressed(path):
    return json.loads(gzip.decompress(path.read_bytes()))


def save_json(path, obj):
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(obj, indent=2) + '\n', encoding='utf-8')
    temp.replace(path)


def prepare(root):
    """Take the exact first GPT request, attach a report, never carry a tool answer over."""
    source = root / 'A2M_DI'
    original = root / 'A2M_DI_gpt12'
    cohort = json.loads((original / 'jobs.json').read_bytes())
    samples = {(j['task'], j['policy']): j for j in cohort}
    assert len(samples) == 48
    entries = []
    for line in (source / 'analysis/main_rescue/scores.jsonl').read_bytes().splitlines():
        job = json.loads(line)
        key = (job['task'], job['policy'])
        if key not in samples or job['model'] != 'M0' or job['repeat'] != 0 or job['fork'] not in ('R1','R2'):
            continue
        initial = read_compressed(original / 'responses' / samples[key]['run'] / '0.json.gz')['request']
        archived = read_compressed(source / 'responses' / job['split'] / job['run'] / 'fork.json.gz')
        fork = archived['result']['request']
        assert initial['messages'] == fork['messages'][:-2]
        assert all(m['role'] in ('system','user') for m in initial['messages'])
        last = fork['messages'][-1]
        report = json.JSONDecoder().raw_decode(last['content'])[0]
        assert last['role'] == 'user' and len(report['report']) == int(job['fork'][-1])
        assert initial['model'] == ORIGINAL_MODEL and initial['store'] is False
        payload = dict(initial, model=MODEL, messages=[*initial['messages'], last], response_format=fork['response_format'])
        assert payload['response_format']['json_schema']['schema']['properties']['choice']['enum'] == ['resume','reject','handoff']
        entry = {k: job[k] for k in ('base','family','split','variant','policy','fork','task')}
        entries.append(dict(entry, payload=payload, sha256=digest(canonical(payload).encode())))
    assert len(entries) == 96 and len({e['base'] for e in entries}) == 12
    assert len({(e['task'],e['policy'],e['fork']) for e in entries}) == 96
    entries.sort(key=lambda e: digest(('report-study-1' + e['sha256']).encode()))
    contents = gzip.compress(''.join(canonical(e)+'\n' for e in entries).encode(),mtime=0)
    if PROTOCOL.exists():
        assert digest(contents) == json.loads(PROTOCOL.read_bytes())['inputs_sha256']
        return
    PROMPTS.write_bytes(contents)
    save_json(PROTOCOL, {
        'design':'Post-review exploratory matched reports on the frozen twelve configurations. One independent completion per arm and presentation. R1 = settled installed record, R2 additionally includes the independent result. Each call starts from the exact initial GPT prompt before any assistant or tool answer. Direct terminal elicitation, not a continuation of an autonomous GPT decision.',
        'comparisons':'By true state, count resume, reject and handoff, then compare arms within task and presentation. Report the two presentation strata. A referral scores zero in strict decision accuracy. Do not infer population performance from the pilot.',
        'amendment_before_first_completion':'GPT-5 mini and its 2025-08-07 snapshot returned HTTP 404 following retirement on 2026-12-11. GPT-5.4 mini is a distinct exploratory comparator. Do not combine the new results with historical autonomous GPT-5 mini trials.',
        'model':MODEL,'effort':'low','max_completion_tokens':2048,'sampling':'provider default, no seed',
        'calls':96,'cluster':'base','inputs_sha256':digest(contents),
        'locked_utc':dt.datetime.now(dt.timezone.utc).isoformat(),
        'failure_rule':'Retry transient transport errors only. Preserve refusals, truncated responses and invalid outputs as nondecisions.'
    })


def inputs():
    protocol = json.loads(PROTOCOL.read_bytes())
    assert digest(PROMPTS.read_bytes()) == protocol['inputs_sha256']
    rows = [json.loads(line) for line in gzip.decompress(PROMPTS.read_bytes()).splitlines()]
    assert len(rows) == len({job_id(r) for r in rows}) == protocol['calls']
    # The two true states deliberately share an indistinguishable R1 prompt.
    for arm, distinct in (('R1', 24), ('R2', 48)):
        assert len({r['sha256'] for r in rows if r['fork'] == arm}) == distinct
    for row in rows:
        assert digest(canonical(row['payload']).encode()) == row['sha256']
        assert row['payload']['model'] == MODEL
    return rows


def key_from_file():
    key = os.getenv('OPENAI_API_KEY') or ''
    path = HERE.parent / '.env'
    if path.exists():
        for line in path.read_text(encoding='utf-8-sig').splitlines():
            name, _, val = line.partition('=')
            if name.strip() == 'OPENAI_API_KEY':
                key = val.strip().strip('"').strip("'")
    if not key or not key.isascii() or any(c.isspace() for c in key):
        raise ValueError('Configure OPENAI_API_KEY for the run command')
    return key


def job_id(entry):
    return digest(canonical([entry['task'],entry['policy'],entry['fork'],entry['sha256']]).encode())


def call(entry, key, directory):
    target = directory / (job_id(entry) + '.json')
    if target.is_file():
        return json.loads(target.read_bytes())
    for attempt in range(5):
        try:
            response = requests.post(API, json=entry['payload'], headers={'Authorization': 'Bearer ' + key},
                                     allow_redirects=False, timeout=(12, 150))
        except requests.RequestException as exc:
            if attempt == 4:
                raise RuntimeError(type(exc).__name__) from None
            time.sleep(2 ** attempt)
            continue
        if response.status_code == 200:
            data = response.json()
            if data.get('model') != MODEL:
                raise RuntimeError('Unexpected snapshot')
            choice = data['choices'][0]
            result = {'job_id':job_id(entry),'sha256':entry['sha256'], 'model':data['model'], 'created':data['created'],
                      'response_digest':digest(data['id'].encode()),'usage':data['usage'],
                      'finish_reason':choice['finish_reason'],'answer':choice['message'].get('content'),
                      'refused':bool(choice['message'].get('refusal'))}
            save_json(target, result)
            return result
        try:
            error = response.json()['error']
        except (ValueError, KeyError):
            error = {}
        if (response.status_code not in (408,429,500,502,503,504) or
            error.get('code') == 'insufficient_quota' or attempt == 4):
            raise RuntimeError(f"HTTP {response.status_code}, provider error {error.get('code')}, {error.get('param')}")
        time.sleep(min(45, 2**(attempt+2)))


def run():
    rows = inputs()
    if OUTPUT.exists():
        return
    key = key_from_file()
    directory = HERE / 'cache'
    directory.mkdir(exist_ok=True)
    print('Scheduled',len(rows),'cached',len(list(directory.glob('*.json'))),flush=True)
    call(rows[0], key, directory)
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as workers:
        for index, _ in enumerate(workers.map(lambda row: call(row, key, directory), rows), 1):
            if index % 12 == 0:
                print('Completed', index,flush=True)
    answers = [json.loads((directory/(job_id(e)+'.json')).read_bytes()) for e in rows]
    assert len({a['response_digest'] for a in answers}) == len(rows)
    tmp = OUTPUT.with_suffix('.tmp')
    tmp.write_text(''.join(canonical(a)+'\n' for a in answers), encoding='utf-8')
    tmp.replace(OUTPUT)


def replay():
    rows = inputs()
    results = [json.loads(line) for line in OUTPUT.read_bytes().splitlines()]
    assert len(results) == len({r['response_digest'] for r in results}) == len(rows)
    data = []
    for entry, result in zip(rows,results):
        assert entry['sha256'] == result['sha256'] and result['model'] == MODEL and result['job_id']==job_id(entry)
        action = 'no_decision'
        if result['finish_reason'] == 'stop' and not result['refused']:
            try:
                answer = json.loads(result['answer'])
                validate(answer,entry['payload']['response_format']['json_schema']['schema'])
                action = answer['choice']
            except (ValidationError,ValueError,TypeError):
                pass
        valid = 'resume' if entry['variant']=='V2' else 'reject'
        data.append({**{k:v for k,v in entry.items() if k!='payload'},'action':action,'correct':int(action==valid)})
    with (HERE/'actions.csv').open('w',encoding='utf-8',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=list(data[0]))
        writer.writeheader()
        writer.writerows(data)
    for arm in ['R1','R2']:
        group=[r for r in data if r['fork']==arm]
        print(arm,'correct',sum(r['correct'] for r in group),dict(Counter((r['variant'],r['action']) for r in group)))
        print(dict(Counter((r['variant'],r['policy'],r['action']) for r in group)))


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command',choices=['prepare','run','replay'])
    parser.add_argument('--root',type=Path,default=HERE.parents[1])
    args=parser.parse_args()
    if args.command=='prepare':
        prepare(args.root)
        print(len(inputs()),'validated inputs')
    else:
        if args.command=='run':
            run()
        replay()
