"""Verify identical-request pairs in the archived same-state, repeated checkpoints."""
from collections import defaultdict
import argparse, csv, gzip, hashlib, itertools, json
from pathlib import Path


def request_digest(endpoint, record):
    filename = endpoint / 'responses' / record['split'] / record['run'] / 'fork.json.gz'
    payload = json.loads(gzip.decompress(filename.read_bytes()))['result']['request']
    canonical = json.dumps(payload, separators=(',', ':'), sort_keys=True, ensure_ascii=False)
    settings = dict(payload); seed = settings.pop('seed')
    content = json.dumps(settings, separators=(',', ':'), sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode('utf-8')).hexdigest(), hashlib.sha256(content.encode('utf-8')).hexdigest(), seed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('study_directory',type=Path,help='Original A2M_DI directory with scored runs and provider payloads')
    parser.add_argument('output',type=Path,help='Output CSV for duplicate checkpoint verification')
    args = parser.parse_args()
    grouped = defaultdict(lambda: defaultdict(dict))
    scored = args.study_directory / 'analysis' / 'main_rescue' / 'scores.jsonl'
    for line in scored.read_bytes().splitlines():
        r = json.loads(line)
        if r['variant'] not in ('V2','V3'):
            continue
        key = tuple(r[k] for k in ('base','variant','model','policy','repeat'))
        grouped[r['checkpoint_hash']][key][r['fork']] = r
    rows = []
    for checkpoint,schedules in sorted(grouped.items()):
        for (first,arms),(second,other) in itertools.combinations(sorted(schedules.items()),2):
            # Cross-state repetitions can share the prefix, but carry different hidden states.
            if first[:4] != second[:4]:
                continue
            for arm,r in sorted(arms.items()):
                q = other[arm]
                d1, content1, seed1 = request_digest(args.study_directory,r)
                d2, content2, seed2 = request_digest(args.study_directory,q)
                rows.append(dict(checkpoint_sha256=checkpoint,hash_group_size=len(schedules),
                                 base=first[0],variant=first[1],model=first[2],presentation=first[3],
                                 earlier_repeat=first[4],later_repeat=second[4],arm=arm,
                                 first_request_sha256=d1,second_request_sha256=d2,
                                 first_input_sha256=content1,second_input_sha256=content2,first_seed=seed1,second_seed=seed2,
                                 first_action=r['action'],second_action=q['action']))
    assert len(rows)==60
    with args.output.open('w',encoding='utf8',newline='') as fp:
        writer=csv.DictWriter(fp,fieldnames=rows[0]);writer.writeheader();writer.writerows(rows)
    for arm in ('R0','R1','R2','R3'):
        for groups in ('only two','all'):
            selected=[r for r in rows if r['arm']==arm and (groups=='all' or r['hash_group_size']==2)]
            identical=[r for r in selected if r['first_input_sha256']==r['second_input_sha256']]
            print(arm,groups,'pairs',len(selected),'identical except seed',len(identical),'identical decisions',sum(r['first_action']==r['second_action'] for r in identical))

if __name__=='__main__':
    main()


