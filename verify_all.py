"""Verify the recorded results in a temporary workspace, with no inference calls."""
from pathlib import Path
import csv
import json
import os
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent


def read(f):
    if f.suffix=='.json':
        return json.loads(f.read_bytes())
    with f.open(encoding='utf-8-sig',newline='') as stream:
        return list(csv.reader(stream))


def verify(work):
    env = dict(os.environ, PYTHONUTF8='1')
    for key in ('OPENAI_API_KEY','PYTHONOPTIMIZE'):
        env.pop(key,None)
    # The standalone source puts the figure data under figures/. GitHub keeps
    # the original layout with data/ and paired_audit.py in the project root.
    paper_layout=(HERE/'figures'/'data'/'paired_checkpoints.csv').is_file()
    if not paper_layout:
        shutil.copyfile(HERE/'paired_audit.py',work/'paired_audit.py')
    for directory in ('figures' if paper_layout else 'data','supplement'):
        shutil.copytree(HERE/directory,work/directory,
                        ignore=shutil.ignore_patterns('*.pyc','__pycache__','.env*','private','cache'))
    checks = [
        ('Planned contrasts', 'figures/paired_audit.py', []),
        ('Design timeline', 'supplement/schedules/timeline/verify.py', []),
        ('Schedule and pilot', 'supplement/schedules/replay_review.py figures/data/paired_checkpoints.csv', []),
        ('Original outcomes', 'supplement/outcomes/replay_outcomes.py', []),
        ('Reanalysis', 'supplement/reanalysis/decision_audit.py',
         ['estimates.json','autonomous_actions.csv','state_actions.csv','cost_sensitivity.csv']),
        ('IBM records','supplement/ibm/audit_ibm_intervals.py', []),
        ('IBM scorer', 'supplement/ibm/rescore_reference.py', []),
        ('R2 citations', 'supplement/citations/audit_citations.py', []),
        ('Hosted calls', 'supplement/gpt/gpt_reports.py replay', ['actions.csv']),
        ('Hosted matching', 'supplement/gpt/check_pairs.py', []),
        ('14B extension','supplement/scale14/audit_scale14.py', []),
        ('Matched reports', 'supplement/local/analyze.py --write',
         ['actions.csv','rates.csv','effects.csv','by_configuration.csv']),
        ('Terminal wording','supplement/local/prompt/terminal_wording.py replay --write',['results.csv']),
        ('Wording interaction','supplement/local/prompt/interaction.py --write', ['interaction.csv']),
        ('Independent pooled check','supplement/local/prompt/check_pooled.py', []),
    ]
    for name, command, tables in checks:
        if not paper_layout:
            command=command.replace('figures/','')
        args = command.split()
        out = subprocess.run([sys.executable,'-B',*args],cwd=work,env=env,stdout=subprocess.PIPE)
        if out.returncode:
            print(out.stdout.decode('utf-8',errors='replace'))
            raise RuntimeError(name+' failed')
        if name=='IBM scorer':
            assert json.loads(out.stdout)==read(HERE/'supplement/ibm/rescore_results.json')
        for table in tables:
            relative = Path(args[0]).parent/table
            assert read(work/relative)==read(HERE/relative),str(relative)
        print('PASS',name,flush=True)
    print('Verified all',len(checks),'checks against the saved records.')


if __name__=='__main__':
    if not __debug__:
        raise RuntimeError('Disable Python optimization to enable data checks.')
    with TemporaryDirectory() as directory:
        verify(Path(directory))
