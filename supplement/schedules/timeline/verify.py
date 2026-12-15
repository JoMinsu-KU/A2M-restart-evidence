"""Check protocol digests, the pilot summaries and the study's internal chronology."""
import argparse
from collections import Counter
import datetime as dt
import gzip
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
STAGES = ('pilot', 'pilot_rescue', 'main', 'main_rescue')


def iso(seconds):
    return dt.datetime.fromtimestamp(seconds, dt.timezone.utc).isoformat()


def export(original):
    """Optional. Only run on a separate copy with access to the original study."""
    manifest_times = {}
    for stage in STAGES:
        f = original / 'protocols' / (stage + '.json')
        (HERE/f.name).write_bytes(f.read_bytes())
        manifest_times[stage] = iso(f.stat().st_mtime)
        logs = (original/'logs'/(stage+'-attempts.jsonl')).read_bytes()
        assert all(set(json.loads(row)) <= {'run','started','finished','protocol','status','error','detail'}
                   for row in logs.splitlines())
        (HERE/(stage+'.jsonl.gz')).write_bytes(gzip.compress(logs,mtime=0))
        if stage.startswith('pilot'):
            rows = [json.loads(row) for row in (original/'analysis'/stage/'scores.jsonl').read_bytes().splitlines()]
            keys = ['run','model','base','variant','policy','repeat','fork','dcr','probe_count']
            (HERE/(stage+'_scores.json')).write_text(
                json.dumps([{k: r[k] for k in keys} for r in rows],indent=1)+'\n',encoding='utf-8')
    (HERE/'local_file_times.json').write_text(json.dumps(manifest_times, indent=2)+'\n',encoding='utf-8')
    (HERE/'primary.py.txt').write_bytes((original/'tools'/'primary.py').read_bytes())


def verify():
    mtimes = json.loads((HERE/'local_file_times.json').read_bytes())
    analysis = hashlib.sha256((HERE/'primary.py.txt').read_bytes()).hexdigest()
    excerpt = json.loads((HERE.parent/'design_freeze_excerpt.json').read_bytes())
    assert analysis == excerpt['analysis_freeze']['algorithm_sha256_at_freeze']
    times = {}
    for stage in STAGES:
        blob = (HERE/(stage+'.json')).read_bytes()
        protocol = json.loads(blob)
        digest = hashlib.sha256(blob.strip()).hexdigest()
        assert protocol['code_sha256']['tools/primary.py'] == analysis
        rows = [json.loads(row) for row in gzip.decompress((HERE/(stage+'.jsonl.gz')).read_bytes()).splitlines()]
        assert all(r['protocol']==digest for r in rows)
        done = [r['run'] for r in rows if r['status']=='completed']
        assert len(done) == len(set(done)) == protocol['jobs']
        assert {r['run'] for r in rows} == set(done)
        start = iso(min(r['started'] for r in rows))
        end = iso(max(r['finished'] for r in rows))
        assert mtimes[stage] < start < end
        times[stage] = start, end
        print(stage, 'manifest', mtimes[stage], 'attempts', start, end, 'completed',len(done))
        if stage.startswith('pilot'):
            scores = json.loads((HERE/(stage+'_scores.json')).read_bytes())
            assert set(done) == {s['run'] for s in scores} and len(scores) == len(done)
            assert all(s['model']=='M0' for s in scores)
            if stage == 'pilot':
                assert len(scores)==384 and not any(s['probe_count'] for s in scores)
            else:
                assert Counter(s['fork'] for s in scores)=={'R0':12,'R1':12,'R2':12,'R3':12}
                assert len({(s['base'],s['variant'],s['policy'],s['repeat']) for s in scores})==12
                assert Counter(s['fork'] for s in scores if s['dcr']=='P')=={'R0':8,'R1':6,'R2':7,'R3':8}
        if stage == 'main':
            assert len(rows)-len(done)==297
        if stage == 'main_rescue':
            assert digest == excerpt['analysis_freeze']['canonical_protocol_sha256']
            assert start == excerpt['analysis_freeze']['first_fork_attempt_utc']
    assert mtimes['pilot_rescue'] < times['pilot'][0]
    assert times['pilot'][1] < times['pilot_rescue'][0]
    assert times['pilot_rescue'][1] < mtimes['main_rescue'] < times['main'][0]
    assert times['main'][0] < times['main_rescue'][0] < times['main'][1]
    print('Shared analysis SHA-256',analysis)
    print('Internal records only. No independently timestamped preregistration.')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--export-from',type=Path)
    args=parser.parse_args()
    if args.export_from:
        export(args.export_from)
    verify()
